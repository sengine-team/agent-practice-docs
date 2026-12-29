"""Talk to explicitly supplied loopback model endpoints for retrieval trials.

The embedding and rerank clients validate the OpenAI-compatible response
contracts, refuse non-loopback URLs and redirects, and cache candidate vectors
only under an identity bound to the exact model, inputs and text bytes.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Protocol, override
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.benchmarks.models.endpoint_responses import (
    parse_embedding_response,
    parse_rerank_response,
    validate_loopback_url,
)
from scripts.benchmarks.retrieval.frozen_baseline import (
    HttpProtocolError,
    ProvenanceError,
    RankedPath,
    apply_lifecycle_order,
)
from scripts.benchmarks.retrieval.receipts import fingerprint

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


@dataclass(frozen=True)
class ModelIdentity:
    """All model facts that can change an embedding or reranking result."""

    model_id: str
    revision: str
    artifact_sha256: str
    artifact_format: str
    dimensions: int | None
    preprocessing: str

    def fingerprint(self) -> str:
        return fingerprint(asdict(self))


@dataclass(frozen=True)
class TimedVectors:
    """Validated vectors and whether this process measured their encoding time."""

    vectors: tuple[tuple[float, ...], ...]
    latency_ms: float | None
    cache_hit: bool


class JsonTransport(Protocol):
    """Small typed seam for loopback HTTP and deterministic test doubles."""

    def post(
        self, *, url: str, payload: Mapping[str, object], timeout_seconds: float
    ) -> object: ...


class LoopbackJsonTransport:
    """JSON transport that refuses non-loopback endpoints before making a request."""

    def post(self, *, url: str, payload: Mapping[str, object], timeout_seconds: float) -> object:
        validate_loopback_url(url)
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        body = json.dumps(dict(payload), separators=(",", ":")).encode("utf-8")
        request = Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with build_opener(_NoRedirectHandler()).open(
                request, timeout=timeout_seconds
            ) as response:
                raw = response.read()
        except (HTTPError, OSError, URLError) as exc:
            raise HttpProtocolError(f"candidate endpoint request failed: {exc}") from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpProtocolError("candidate endpoint returned invalid JSON") from exc


class _NoRedirectHandler(HTTPRedirectHandler):
    """Refuse redirects so a loopback request cannot be forwarded elsewhere."""

    @override
    def redirect_request(
        self,
        req: Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> Request | None:
        del req, fp, code, msg, headers, newurl
        return None


class OpenAiEmbeddingClient:
    """Validate the OpenAI-compatible ``/v1/embeddings`` response contract."""

    def __init__(
        self,
        *,
        endpoint: str,
        model: ModelIdentity,
        transport: JsonTransport,
        timeout_seconds: float,
    ) -> None:
        validate_loopback_url(endpoint)
        dimensions = model.dimensions
        if dimensions is None or dimensions < 1:
            raise ValueError("embedding model dimensions must be a positive integer")
        self._endpoint = endpoint
        self._model = model
        self._dimensions = dimensions
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    def encode(self, texts: Sequence[str]) -> TimedVectors:
        if not texts or any(not text for text in texts):
            raise ValueError("embedding inputs must contain one or more non-empty strings")
        started = time.perf_counter()
        response = self._transport.post(
            url=self._endpoint,
            payload={"input": list(texts), "model": self._model.model_id},
            timeout_seconds=self._timeout_seconds,
        )
        vectors = parse_embedding_response(
            response, expected_count=len(texts), expected_dimensions=self._dimensions
        )
        return TimedVectors(
            vectors=vectors,
            latency_ms=(time.perf_counter() - started) * 1000,
            cache_hit=False,
        )


class OpenAiRerankClient:
    """Validate llama.cpp-style ``/v1/rerank`` scores and result ordering."""

    def __init__(
        self,
        *,
        endpoint: str,
        model: ModelIdentity,
        transport: JsonTransport,
        timeout_seconds: float,
    ) -> None:
        validate_loopback_url(endpoint)
        self._endpoint = endpoint
        self._model = model
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    @property
    def model(self) -> ModelIdentity:
        """Return the declared reranker identity for the experiment receipt."""
        return self._model

    def score(self, *, query: str, documents: Sequence[str]) -> tuple[tuple[float, ...], float]:
        if not query or not documents or any(not document for document in documents):
            raise ValueError(
                "reranking needs one non-empty query and non-empty candidate documents"
            )
        started = time.perf_counter()
        response = self._transport.post(
            url=self._endpoint,
            payload={
                "model": self._model.model_id,
                "query": query,
                "documents": list(documents),
                "top_n": len(documents),
            },
            timeout_seconds=self._timeout_seconds,
        )
        return parse_rerank_response(response, expected_count=len(documents)), (
            time.perf_counter() - started
        ) * 1000


def rerank_raw_candidates(
    *,
    query: str,
    candidates: Sequence[RankedPath],
    document_text: Mapping[str, str],
    client: OpenAiRerankClient,
) -> tuple[tuple[RankedPath, ...], float]:
    """Score exactly the already-fused candidate set without changing its scope."""
    texts: list[str] = []
    for candidate in candidates:
        text = document_text.get(candidate.path)
        if text is None or not text:
            raise ProvenanceError(f"rerank candidate {candidate.path!r} lacks frozen document text")
        texts.append(text)
    scores, latency_ms = client.score(query=query, documents=texts)
    scored = [(candidate.path, score) for candidate, score in zip(candidates, scores, strict=True)]
    raw = tuple(
        RankedPath(path=path, score=score, excluded_reason=candidate.excluded_reason)
        for (path, score), candidate in zip(scored, candidates, strict=True)
    )
    raw = tuple(sorted(raw, key=lambda item: (-item.score, item.path)))
    return raw, latency_ms


def rerank_fixed_candidates(
    *,
    query: str,
    candidates: Sequence[RankedPath],
    document_text: Mapping[str, str],
    client: OpenAiRerankClient,
) -> tuple[RankedPath, ...]:
    """Apply the unchanged lifecycle presentation order after fixed-pool reranking."""
    raw, _latency_ms = rerank_raw_candidates(
        query=query, candidates=candidates, document_text=document_text, client=client
    )
    return apply_lifecycle_order(
        [(item.path, item.score) for item in raw],
        reasons={candidate.path: candidate.excluded_reason for candidate in candidates},
    )
