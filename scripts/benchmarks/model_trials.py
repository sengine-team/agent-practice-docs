"""Run a provenance-preserving, offline retrieval-model trial.

This is an experiment runner, not an Agent Practice Docs backend.  It reads the frozen
baseline index with SQLite URI ``mode=ro`` and sends candidate requests only to
an explicitly supplied loopback HTTP endpoint.  A completed report therefore
records one machine's observations; it does not make a deployment decision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypedDict, TypeGuard, override
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.index.store.backend import fts_query
from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.index.store.vectors import (
    load_sqlite_vec,
    normalized_weighted_fusion,
    pack_vector,
)
from scripts.benchmarks import retrieval_eval

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


_CACHE_SCHEMA_VERSION = 1
_REPORT_SCHEMA_VERSION = 1
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})
_EPSILON = 1e-12
_PUBLIC_LIMIT = 10
_RAW_CANDIDATE_LIMIT = 30
_BACKEND_OVERSAMPLE = 4


class TrialError(RuntimeError):
    """Raised when a trial cannot produce provenance-safe evidence."""


class HttpProtocolError(TrialError):
    """Raised when a candidate HTTP service violates its declared contract."""


class ProvenanceError(TrialError):
    """Raised when an input changes or cannot be tied to the frozen baseline."""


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
        return _fingerprint(asdict(self))


@dataclass(frozen=True)
class TrialInputs:
    """The immutable inputs whose fingerprints bind a trial report."""

    corpus_sha256: str
    dataset_sha256: str
    configuration_sha256: str
    baseline_report_sha256: str
    chunks_sha256: str


@dataclass(frozen=True)
class TimedVectors:
    """Validated vectors and whether this process measured their encoding time."""

    vectors: tuple[tuple[float, ...], ...]
    latency_ms: float | None
    cache_hit: bool


@dataclass(frozen=True)
class RankedPath:
    """One raw result before Agent Practice Docs's lifecycle presentation order."""

    path: str
    score: float
    excluded_reason: str | None


class CandidateQueryResult(TypedDict):
    """Serializable evidence for one query's fixed before/after candidate set."""

    id: str
    query: str
    relevance: dict[str, int]
    raw_pre_rerank: list[dict[str, object]]
    raw_post_rerank: list[dict[str, object]] | None
    pre_rerank: list[dict[str, object]]
    post_rerank: list[dict[str, object]] | None
    pre_metrics: retrieval_eval.MetricsResult
    post_metrics: retrieval_eval.MetricsResult | None
    raw_pre_metrics: retrieval_eval.MetricsResult
    raw_post_metrics: retrieval_eval.MetricsResult | None
    lexical_candidate_count: int
    vector_candidate_count: int
    query_encoding_latency_ms: float | None
    rerank_latency_ms: float | None


class CandidateTrialResult(TypedDict):
    """Candidate quality evidence whose timings state cache and measurement boundaries."""

    model: dict[str, object]
    inputs: dict[str, object]
    provisional: bool
    document_encoding: dict[str, object]
    query_encoding: dict[str, object]
    reranking: dict[str, object] | None
    mean_pre_metrics: retrieval_eval.MetricsResult
    mean_post_metrics: retrieval_eval.MetricsResult | None
    mean_raw_pre_metrics: retrieval_eval.MetricsResult
    mean_raw_post_metrics: retrieval_eval.MetricsResult | None
    queries: list[CandidateQueryResult]


class JsonTransport(Protocol):
    """Small typed seam for loopback HTTP and deterministic test doubles."""

    def post(
        self, *, url: str, payload: Mapping[str, object], timeout_seconds: float
    ) -> object: ...


class LoopbackJsonTransport:
    """JSON transport that refuses non-loopback endpoints before making a request."""

    def post(self, *, url: str, payload: Mapping[str, object], timeout_seconds: float) -> object:
        _validate_loopback_url(url)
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
        _validate_loopback_url(endpoint)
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
        vectors = _parse_embedding_response(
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
        _validate_loopback_url(endpoint)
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
        return _parse_rerank_response(response, expected_count=len(documents)), (
            time.perf_counter() - started
        ) * 1000


def _validate_loopback_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS or not parsed.path:
        raise ValueError("candidate endpoint must be an explicit http loopback URL with a path")
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "candidate endpoint must not contain credentials, query parameters, or fragments"
        )


def _as_object(value: object, *, context: str) -> JsonObject:
    if not is_json_object(value):
        raise HttpProtocolError(f"{context} must be a JSON object")
    return value


def _is_json_list(value: object) -> TypeGuard[list[JsonValue]]:
    return is_json_value(value) and isinstance(value, list)


def _as_list(value: object, *, context: str) -> list[JsonValue]:
    if not _is_json_list(value):
        raise HttpProtocolError(f"{context} must be a JSON array")
    return value


def _finite_float(value: object, *, context: str) -> float:
    if isinstance(value, int):
        numeric = float(value)
    elif isinstance(value, float):
        numeric = value
    else:
        raise HttpProtocolError(f"{context} must be a finite number")
    if not math.isfinite(numeric):
        raise HttpProtocolError(f"{context} must be a finite number")
    return numeric


def _parse_embedding_response(
    response: object, *, expected_count: int, expected_dimensions: int
) -> tuple[tuple[float, ...], ...]:
    root = _as_object(response, context="embedding response")
    data = _as_list(root.get("data"), context="embedding response.data")
    if len(data) != expected_count:
        raise HttpProtocolError(
            f"embedding response returned {len(data)} vectors, expected {expected_count}"
        )
    parsed: list[tuple[int, tuple[float, ...]]] = []
    seen_indexes: set[int] = set()
    for position, item in enumerate(data):
        row = _as_object(item, context=f"embedding response.data[{position}]")
        index = row.get("index")
        if type(index) is not int or index < 0 or index >= expected_count or index in seen_indexes:
            raise HttpProtocolError(
                "embedding response indexes must be a unique complete input permutation"
            )
        seen_indexes.add(index)
        values = _as_list(
            row.get("embedding"), context=f"embedding response.data[{position}].embedding"
        )
        if len(values) != expected_dimensions:
            raise HttpProtocolError(
                f"embedding response vector {index} has dimension {len(values)}, "
                f"expected {expected_dimensions}"
            )
        parsed.append(
            (
                index,
                tuple(
                    _finite_float(value, context=f"embedding response vector {index}")
                    for value in values
                ),
            )
        )
    if len(seen_indexes) != expected_count:
        raise HttpProtocolError("embedding response indexes are incomplete")
    return tuple(vector for _index, vector in sorted(parsed))


def _parse_rerank_response(response: object, *, expected_count: int) -> tuple[float, ...]:
    root = _as_object(response, context="rerank response")
    rows = _as_list(root.get("results"), context="rerank response.results")
    if len(rows) != expected_count:
        raise HttpProtocolError(
            f"rerank response returned {len(rows)} scores, expected {expected_count}"
        )
    scores: list[float | None] = [None] * expected_count
    for position, item in enumerate(rows):
        row = _as_object(item, context=f"rerank response.results[{position}]")
        index = row.get("index")
        if (
            type(index) is not int
            or index < 0
            or index >= expected_count
            or scores[index] is not None
        ):
            raise HttpProtocolError(
                "rerank response indexes must be a unique complete input permutation"
            )
        scores[index] = _finite_float(row.get("relevance_score"), context="rerank relevance_score")
    if any(score is None for score in scores):
        raise HttpProtocolError("rerank response indexes are incomplete")
    return tuple(score for score in scores if score is not None)


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def _fingerprint(value: object) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def chunks_fingerprint(chunks: Sequence[tuple[str, str]]) -> str:
    """Return the ordered frozen chunk identity-and-content fingerprint."""
    return _fingerprint(chunks)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cache_path(cache_dir: Path, *, namespace: str) -> Path:
    return cache_dir / f"{namespace}.json"


def load_or_encode_cached(
    *,
    cache_dir: Path,
    namespace: str,
    model: ModelIdentity,
    inputs: TrialInputs,
    texts: Sequence[str],
    encoder: OpenAiEmbeddingClient,
) -> TimedVectors:
    """Use only a cache record bound to exact model, inputs, and text bytes."""
    if not namespace or "/" in namespace or "\\" in namespace:
        raise ValueError("cache namespace must be a plain non-empty file stem")
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / ".nobackup").touch()
    expected = {
        "schema_version": _CACHE_SCHEMA_VERSION,
        "model": asdict(model),
        "inputs": asdict(inputs),
        "text_sha256": _fingerprint(list(texts)),
    }
    target = _cache_path(cache_dir, namespace=namespace)
    if target.exists():
        try:
            raw: object = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProvenanceError(f"cannot read embedding cache {target}: {exc}") from exc
        record = _as_object(raw, context="embedding cache")
        if record.get("identity") != expected:
            raise ProvenanceError("embedding cache identity does not match this trial")
        vectors = _parse_embedding_response(
            {"data": record.get("data")},
            expected_count=len(texts),
            expected_dimensions=model.dimensions or 0,
        )
        return TimedVectors(vectors=vectors, latency_ms=None, cache_hit=True)
    encoded = encoder.encode(texts)
    data = [
        {"index": index, "embedding": list(vector)} for index, vector in enumerate(encoded.vectors)
    ]
    _atomic_write_json(target, {"identity": expected, "data": data})
    return encoded


def _atomic_write_json(path: Path, value: object) -> None:
    if path.exists() and path.stat().st_nlink > 1:
        raise ValueError(f"refusing to replace hard-linked output: {path}")
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary.write(json.dumps(value, indent=2, sort_keys=True))
        temporary.write("\n")
        temporary_path = Path(temporary.name)
    os.replace(temporary_path, path)


def _readonly_connection(path: Path) -> sqlite3.Connection:
    resolved = path.resolve()
    if not resolved.is_file():
        raise ValueError(f"baseline index must be a regular SQLite file: {path}")
    return sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)


def lexical_scores(*, index_path: Path, query: str, candidate_limit: int) -> dict[str, float]:
    """Read the frozen FTS control using its existing scoring and candidate budget."""
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    with _readonly_connection(index_path) as connection:
        try:
            rows = connection.execute(
                "SELECT path, bm25(docs, 0.0, 0.0, 10.0, 5.0, 1.0) "
                "FROM docs WHERE docs MATCH ? ORDER BY 2 LIMIT ?",
                (fts_query(query), candidate_limit * _BACKEND_OVERSAMPLE),
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise ProvenanceError(f"cannot query frozen lexical index: {exc}") from exc
    result: dict[str, float] = {}
    for path, raw_score in rows:
        if not isinstance(path, str) or type(raw_score) not in {int, float}:
            raise ProvenanceError("frozen lexical index returned an invalid row")
        score = -float(raw_score)
        if not math.isfinite(score):
            raise ProvenanceError("frozen lexical index returned a non-finite score")
        if path in result:
            raise ProvenanceError(f"frozen lexical index returned duplicate path {path!r}")
        result[path] = score
    return result


def frozen_chunks(index_path: Path) -> tuple[tuple[str, str], ...]:
    """Read chunk text from the immutable FTS document bodies and verify metadata hashes."""
    with _readonly_connection(index_path) as connection:
        documents = connection.execute("SELECT path, body FROM docs ORDER BY path").fetchall()
        metadata = connection.execute(
            "SELECT doc_path, heading, body_hash FROM chunk_meta ORDER BY chunk_id"
        ).fetchall()
    chunks: list[tuple[str, str, str | None, str]] = []
    for path, body in documents:
        if not isinstance(path, str) or not isinstance(body, str):
            raise ProvenanceError("frozen index contains an invalid document body")
        for heading, text in chunk_doc(body):
            chunks.append(
                (path, text, heading, hashlib.sha256(text.encode("utf-8")).hexdigest()[:16])
            )
    expected = [(path, heading, digest) for path, _text, heading, digest in chunks]
    actual: list[tuple[str, str | None, str]] = []
    for path, heading, digest in metadata:
        if (
            not isinstance(path, str)
            or not isinstance(heading, str | type(None))
            or not isinstance(digest, str)
        ):
            raise ProvenanceError("frozen chunk metadata has an invalid row")
        actual.append((path, heading, digest))
    if sorted(expected) != sorted(actual):
        raise ProvenanceError("frozen chunk metadata does not match document chunk identities")
    return tuple((path, text) for path, text, _heading, _digest in chunks)


def baseline_vector_scores(
    *, index_path: Path, query_vector: Sequence[float], candidate_limit: int
) -> dict[str, float]:
    """Run frozen BGE query vectors through sqlite-vec without mutating its database."""
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    with _readonly_connection(index_path) as connection:
        connection.enable_load_extension(True)
        try:
            load_sqlite_vec(connection)
        finally:
            connection.enable_load_extension(False)
        rows = connection.execute(
            "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k=?",
            (pack_vector(query_vector), candidate_limit * _BACKEND_OVERSAMPLE),
        ).fetchall()
        chunk_ids: list[int] = []
        distances: dict[int, float] = {}
        for chunk_id, distance in rows:
            if type(chunk_id) is not int or type(distance) not in {int, float}:
                raise ProvenanceError("frozen vector index returned an invalid KNN row")
            if chunk_id in distances or not math.isfinite(float(distance)):
                raise ProvenanceError(
                    "frozen vector index returned duplicate or non-finite KNN rows"
                )
            chunk_ids.append(chunk_id)
            distances[chunk_id] = float(distance)
        if not chunk_ids:
            raise ProvenanceError("frozen vector index returned no chunks for baseline replay")
        placeholders = ",".join("?" for _ in chunk_ids)
        metadata = connection.execute(
            f"SELECT chunk_id, doc_path FROM chunk_meta WHERE chunk_id IN ({placeholders})",
            chunk_ids,
        ).fetchall()
    metadata_ids: set[int] = set()
    best: dict[str, float] = {}
    for chunk_id, path in metadata:
        if type(chunk_id) is not int or not isinstance(path, str) or chunk_id not in distances:
            raise ProvenanceError("frozen vector metadata did not match KNN rows")
        if chunk_id in metadata_ids:
            raise ProvenanceError("frozen vector metadata returned duplicate KNN chunk IDs")
        metadata_ids.add(chunk_id)
        similarity = 1.0 - distances[chunk_id]
        prior = best.get(path)
        if prior is None or similarity > prior:
            best[path] = similarity
    if metadata_ids != set(chunk_ids):
        raise ProvenanceError("frozen vector metadata is incomplete for KNN rows")
    return best


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        raise TrialError("candidate vectors must have equal non-zero dimensions")
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm <= _EPSILON or right_norm <= _EPSILON:
        raise TrialError("candidate vectors must have non-zero norms")
    score = dot / (left_norm * right_norm)
    if not math.isfinite(score):
        raise TrialError("candidate cosine similarity was non-finite")
    return score


def _validate_candidate_vectors(
    vectors: Sequence[Sequence[float]], *, expected_dimensions: int
) -> None:
    for index, vector in enumerate(vectors):
        if len(vector) != expected_dimensions:
            raise TrialError(
                f"candidate vector {index} has dimension {len(vector)}, expected {expected_dimensions}"
            )
        if any(not math.isfinite(value) for value in vector):
            raise TrialError(f"candidate vector {index} contains a non-finite value")


def vector_document_scores(
    *,
    query: Sequence[float],
    chunks: Sequence[tuple[str, Sequence[float]]],
    chunk_limit: int,
) -> dict[str, float]:
    """Keep the best chunk score per document after the fixed KNN-equivalent budget."""
    if chunk_limit < 1:
        raise ValueError("chunk_limit must be positive")
    scored = [(path, _cosine_similarity(query, vector)) for path, vector in chunks]
    scored.sort(key=lambda item: (-item[1], item[0]))
    best: dict[str, float] = {}
    for path, score in scored[:chunk_limit]:
        previous = best.get(path)
        if previous is None or score > previous:
            best[path] = score
    return best


def lifecycle_reasons_from_control(control: Mapping[str, object]) -> dict[str, str | None]:
    """Load immutable lifecycle classifications saved with the baseline control."""
    try:
        rows_object = _as_list(
            control.get("raw_candidates"), context="baseline control.raw_candidates"
        )
    except HttpProtocolError as exc:
        raise ProvenanceError("baseline control lacks raw_candidates") from exc
    reasons: dict[str, str | None] = {}
    for row_value in rows_object:
        row = _as_object(row_value, context="baseline control raw candidate")
        path = row.get("path")
        reason = row.get("excluded_reason")
        if not isinstance(path, str) or not path:
            raise ProvenanceError("baseline lifecycle control has an invalid path")
        if reason is not None and not isinstance(reason, str):
            raise ProvenanceError("baseline lifecycle control has an invalid excluded reason")
        if path in reasons and reasons[path] != reason:
            raise ProvenanceError("baseline lifecycle control has inconsistent duplicate paths")
        reasons[path] = reason
    return reasons


def frozen_lifecycle_reasons(repo: Path) -> dict[str, str | None]:
    """Derive the current public lifecycle reason for every frozen corpus path."""
    config = load_config(repo)
    index = build_index(repo, config, Path(":memory:"), semantic=False, cache=False)
    try:
        reasons: dict[str, str | None] = {}
        deprioritize = set(config.deprioritize)
        for path, node in index.graph.nodes.items():
            parts: list[str] = []
            if node.status and node.status.value in deprioritize:
                parts.append(f"status={node.status.value}")
            if node.stale_since:
                parts.append(f"stale_since={node.stale_since.isoformat()}")
            reasons[path] = "; ".join(parts) or None
        return reasons
    finally:
        connection = getattr(index.backend, "con", None)
        if isinstance(connection, sqlite3.Connection):
            connection.close()


def apply_lifecycle_order(
    scores: Sequence[tuple[str, float]], *, reasons: Mapping[str, str | None]
) -> tuple[RankedPath, ...]:
    """Apply the public sort after preserving exact frozen lifecycle reasons."""
    ranked: list[RankedPath] = []
    for path, score in scores:
        if path not in reasons:
            raise ProvenanceError(
                f"candidate {path!r} lacks a frozen lifecycle classification; refusing inference"
            )
        if not math.isfinite(score):
            raise TrialError("fused score was non-finite")
        ranked.append(RankedPath(path=path, score=score, excluded_reason=reasons[path]))
    ranked.sort(key=lambda item: (item.excluded_reason is not None, -item.score, item.path))
    return tuple(ranked)


def replay_baseline_hybrid(
    *,
    queries: Sequence[retrieval_eval.EvalQuery],
    index_path: Path,
    query_vectors: Mapping[str, Sequence[float]],
    diagnostic: Mapping[str, JsonValue],
    lifecycle_reasons: Mapping[str, str | None],
    candidate_limit: int = _RAW_CANDIDATE_LIMIT,
) -> None:
    """Require the frozen BGE control to match saved raw and public rankings exactly."""
    controls = _as_object(diagnostic.get("per_query_controls"), context="diagnostic controls")
    hybrid = _as_object(controls.get("hybrid"), context="diagnostic hybrid controls")
    saved_rows = _as_list(hybrid.get("queries"), context="diagnostic hybrid query controls")
    saved_by_id: dict[str, JsonObject] = {}
    for value in saved_rows:
        row = _as_object(value, context="diagnostic hybrid query control")
        identifier = row.get("id")
        if not isinstance(identifier, str) or identifier in saved_by_id:
            raise ProvenanceError("diagnostic hybrid controls have duplicate or invalid query IDs")
        saved_by_id[identifier] = row
    if set(saved_by_id) != {query.identifier for query in queries}:
        raise ProvenanceError("diagnostic hybrid controls do not cover the current query set")
    for query in queries:
        vector = query_vectors.get(query.identifier)
        if vector is None:
            raise ProvenanceError(f"baseline query vector is missing for {query.identifier!r}")
        lexical = lexical_scores(
            index_path=index_path, query=query.query, candidate_limit=candidate_limit
        )
        dense = baseline_vector_scores(
            index_path=index_path, query_vector=vector, candidate_limit=candidate_limit
        )
        raw = normalized_weighted_fusion(lexical, dense, alpha=0.5)[:candidate_limit]
        expected = saved_by_id[query.identifier]
        expected_candidates = _as_list(
            expected.get("raw_candidates"), context="diagnostic raw candidates"
        )
        if len(expected_candidates) != len(raw):
            raise ProvenanceError(
                f"baseline replay candidate count differs for {query.identifier!r}"
            )
        for actual, expected_value in zip(raw, expected_candidates, strict=True):
            expected_row = _as_object(expected_value, context="diagnostic raw candidate")
            expected_path = expected_row.get("path")
            expected_score = expected_row.get("score")
            if not isinstance(expected_path, str) or not isinstance(expected_score, int | float):
                raise ProvenanceError(
                    f"baseline raw replay has an invalid row for {query.identifier!r}"
                )
            if actual[0] != expected_path or not math.isclose(
                actual[1], float(expected_score), rel_tol=0.0, abs_tol=1e-9
            ):
                raise ProvenanceError(f"baseline raw replay differs for {query.identifier!r}")
            control_reason = expected_row.get("excluded_reason")
            if control_reason != lifecycle_reasons.get(actual[0]):
                raise ProvenanceError(f"baseline lifecycle replay differs for {query.identifier!r}")
        public_paths = [
            item.path for item in apply_lifecycle_order(raw, reasons=lifecycle_reasons)
        ][:_PUBLIC_LIMIT]
        expected_public = _as_list(
            expected.get("public_ranked_paths"), context="diagnostic public paths"
        )
        if public_paths != expected_public:
            raise ProvenanceError(f"baseline public replay differs for {query.identifier!r}")


def fuse_and_present(
    *,
    lexical: Mapping[str, float],
    vector: Mapping[str, float],
    reasons: Mapping[str, str | None],
    candidate_limit: int,
    alpha: float = 0.5,
) -> tuple[RankedPath, ...]:
    """Use Agent Practice Docs's exact fusion helper, then its public lifecycle order.

    The candidate budget is imposed before the presentation sort.  This
    matches the baseline's raw-control boundary, so lifecycle deprioritization
    cannot silently add a candidate that dense or lexical retrieval did not
    select.
    """
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    fused = normalized_weighted_fusion(lexical, vector, alpha=alpha)
    return apply_lifecycle_order(fused[:candidate_limit], reasons=reasons)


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


def frozen_document_text(index_path: Path) -> dict[str, str]:
    """Return the immutable FTS bodies used to build the frozen chunk control."""
    with _readonly_connection(index_path) as connection:
        rows = connection.execute("SELECT path, title, body FROM docs ORDER BY path").fetchall()
    documents: dict[str, str] = {}
    for path, title, body in rows:
        if not isinstance(path, str) or not isinstance(title, str) or not isinstance(body, str):
            raise ProvenanceError("frozen index contains an invalid rerank document")
        if path in documents:
            raise ProvenanceError(f"frozen index contains duplicate document {path!r}")
        # This is deliberately explicit in the report's model preprocessing identity.
        documents[path] = f"title: {title}\ntext: {body}"
    return documents


def _ranked_payload(items: Sequence[RankedPath]) -> list[dict[str, object]]:
    return [
        {"path": item.path, "score": item.score, "excluded_reason": item.excluded_reason}
        for item in items
    ]


def run_candidate_trial(
    *,
    queries: Sequence[retrieval_eval.EvalQuery],
    index_path: Path,
    chunks: Sequence[tuple[str, str]],
    chunk_vectors: Sequence[Sequence[float]],
    query_vectors: Sequence[Sequence[float]],
    query_encoding_latencies_ms: Sequence[float | None],
    lifecycle_by_query: Mapping[str, Mapping[str, str | None]],
    candidate_limit: int,
    reranker: OpenAiRerankClient | None,
    model: ModelIdentity,
    inputs: TrialInputs,
    document_encoding: TimedVectors,
    query_encoding: TimedVectors,
) -> CandidateTrialResult:
    """Compare a candidate embedding model with optional fixed-pool reranking.

    Callers must obtain candidate vectors through ``load_or_encode_cached`` and
    construct ``lifecycle_by_query`` from the immutable baseline control.  The
    runner refuses a missing lifecycle row instead of treating it as current.
    """
    if len(chunks) != len(chunk_vectors):
        raise TrialError("candidate document vector count does not match frozen chunk count")
    if len(queries) != len(query_vectors):
        raise TrialError("candidate query vector count does not match query count")
    if len(queries) != len(query_encoding_latencies_ms):
        raise TrialError("candidate query timings do not match query count")
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    dimensions = model.dimensions
    if dimensions is None or dimensions < 1:
        raise TrialError("candidate model must declare positive embedding dimensions")
    if inputs.chunks_sha256 != chunks_fingerprint(chunks):
        raise ProvenanceError("frozen chunk identities or content differ from trial inputs")
    _validate_candidate_vectors(chunk_vectors, expected_dimensions=dimensions)
    _validate_candidate_vectors(query_vectors, expected_dimensions=dimensions)
    documents = frozen_document_text(index_path)
    vector_chunks = [
        (path, vector) for (path, _text), vector in zip(chunks, chunk_vectors, strict=True)
    ]
    results: list[CandidateQueryResult] = []
    pre_metrics: list[retrieval_eval.MetricsResult] = []
    post_metrics: list[retrieval_eval.MetricsResult] = []
    raw_pre_metrics: list[retrieval_eval.MetricsResult] = []
    raw_post_metrics: list[retrieval_eval.MetricsResult] = []
    rerank_latencies: list[float] = []
    for query, vector, query_latency in zip(
        queries, query_vectors, query_encoding_latencies_ms, strict=True
    ):
        reasons = lifecycle_by_query.get(query.identifier)
        if reasons is None:
            raise ProvenanceError(f"query {query.identifier!r} lacks a frozen lifecycle control")
        lexical = lexical_scores(
            index_path=index_path, query=query.query, candidate_limit=candidate_limit
        )
        dense = vector_document_scores(
            query=vector,
            chunks=vector_chunks,
            chunk_limit=candidate_limit * _BACKEND_OVERSAMPLE,
        )
        raw_before_scores = normalized_weighted_fusion(lexical, dense, alpha=0.5)[:candidate_limit]
        raw_before = tuple(
            RankedPath(path=path, score=score, excluded_reason=reasons.get(path))
            for path, score in raw_before_scores
        )
        if any(item.path not in reasons for item in raw_before):
            raise ProvenanceError("candidate lacks a frozen lifecycle classification")
        before = apply_lifecycle_order(raw_before_scores, reasons=reasons)
        raw_before_metrics = retrieval_eval.calculate_metrics(
            [item.path for item in raw_before[:_PUBLIC_LIMIT]], query.relevance
        )
        before_paths = [item.path for item in before[:_PUBLIC_LIMIT]]
        before_metrics = retrieval_eval.calculate_metrics(before_paths, query.relevance)
        pre_metrics.append(before_metrics)
        raw_pre_metrics.append(raw_before_metrics)
        after: tuple[RankedPath, ...] | None = None
        raw_after: tuple[RankedPath, ...] | None = None
        after_metrics: retrieval_eval.MetricsResult | None = None
        raw_after_metrics: retrieval_eval.MetricsResult | None = None
        rerank_latency: float | None = None
        if reranker is not None:
            raw_after, rerank_latency = rerank_raw_candidates(
                query=query.query,
                candidates=raw_before,
                document_text=documents,
                client=reranker,
            )
            rerank_latencies.append(rerank_latency)
            after = apply_lifecycle_order(
                [(item.path, item.score) for item in raw_after], reasons=reasons
            )
            raw_after_metrics = retrieval_eval.calculate_metrics(
                [item.path for item in raw_after[:_PUBLIC_LIMIT]], query.relevance
            )
            after_metrics = retrieval_eval.calculate_metrics(
                [item.path for item in after[:_PUBLIC_LIMIT]], query.relevance
            )
            post_metrics.append(after_metrics)
            raw_post_metrics.append(raw_after_metrics)
        results.append(
            {
                "id": query.identifier,
                "query": query.query,
                "relevance": query.relevance,
                "raw_pre_rerank": _ranked_payload(raw_before),
                "raw_post_rerank": _ranked_payload(raw_after) if raw_after is not None else None,
                "pre_rerank": _ranked_payload(before),
                "post_rerank": _ranked_payload(after) if after is not None else None,
                "pre_metrics": before_metrics,
                "post_metrics": after_metrics,
                "raw_pre_metrics": raw_before_metrics,
                "raw_post_metrics": raw_after_metrics,
                "lexical_candidate_count": len(lexical),
                "vector_candidate_count": len(dense),
                "query_encoding_latency_ms": query_latency,
                "rerank_latency_ms": rerank_latency,
            }
        )
    reranking: dict[str, object] | None = None
    if reranker is not None:
        reranking = {
            "model": asdict(reranker.model),
            "candidate_policy": "fixed fused candidates before lifecycle presentation",
            "latency_ms": rerank_latencies,
            "timing_scope": "active-machine single-process observations",
        }
    return {
        "model": asdict(model),
        "inputs": asdict(inputs),
        "provisional": any(query.is_draft for query in queries),
        "document_encoding": {
            "cache_hit": document_encoding.cache_hit,
            "latency_ms": document_encoding.latency_ms,
            "timing_scope": "candidate HTTP encoding only; cache hits have no fresh timing",
        },
        "query_encoding": {
            "cache_hit": query_encoding.cache_hit,
            "latency_ms": query_encoding.latency_ms,
            "timing_scope": "candidate HTTP encoding only; cache hits have no fresh timing",
        },
        "reranking": reranking,
        "mean_pre_metrics": _mean_metrics(pre_metrics),
        "mean_post_metrics": _mean_metrics(post_metrics) if reranker is not None else None,
        "mean_raw_pre_metrics": _mean_metrics(raw_pre_metrics),
        "mean_raw_post_metrics": _mean_metrics(raw_post_metrics) if reranker is not None else None,
        "queries": results,
    }


def _mean_metrics(rows: Sequence[retrieval_eval.MetricsResult]) -> retrieval_eval.MetricsResult:
    if not rows:
        raise ValueError("cannot calculate mean metrics with zero queries")
    return {
        "recall@1": sum(row["recall@1"] for row in rows) / len(rows),
        "recall@5": sum(row["recall@5"] for row in rows) / len(rows),
        "recall@10": sum(row["recall@10"] for row in rows) / len(rows),
        "ndcg@10": sum(row["ndcg@10"] for row in rows) / len(rows),
    }


def verify_baseline_inputs(
    *, repo: Path, queries_path: Path, baseline_report_path: Path
) -> TrialInputs:
    """Bind a trial to the same corpus, queries, config, and baseline report."""
    try:
        raw: object = json.loads(baseline_report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProvenanceError(f"cannot read baseline report: {exc}") from exc
    report = _as_object(raw, context="baseline report")
    corpus = _as_object(report.get("corpus"), context="baseline report.corpus")
    dataset = _as_object(report.get("dataset"), context="baseline report.dataset")
    configuration = _as_object(report.get("configuration"), context="baseline report.configuration")
    paths_raw = _as_list(corpus.get("paths"), context="baseline report.corpus.paths")
    if not all(isinstance(path, str) for path in paths_raw):
        raise ProvenanceError("baseline report has invalid corpus paths")
    paths = [path for path in paths_raw if isinstance(path, str)]
    current_corpus = retrieval_eval.build_corpus_manifest(repo, paths)
    current_dataset_bytes = queries_path.read_bytes()
    queries = retrieval_eval.load_queries(
        queries_path, corpus_paths=set(paths), dataset_bytes=current_dataset_bytes
    )
    current_dataset = retrieval_eval.build_dataset_manifest(
        queries_path, queries, current_dataset_bytes
    )
    current_configuration = retrieval_eval.build_configuration_manifest(repo)
    corpus_keys = ("content_sha256", "document_count", "paths", "git_head", "git_dirty")
    dataset_keys = ("sha256", "query_count", "has_draft_judgments")
    if (
        any(corpus.get(key) != current_corpus[key] for key in corpus_keys)
        or any(dataset.get(key) != current_dataset[key] for key in dataset_keys)
        or configuration.get("sha256") != current_configuration["sha256"]
    ):
        raise ProvenanceError(
            "frozen corpus, dataset, or configuration differs from the baseline report"
        )
    return TrialInputs(
        corpus_sha256=current_corpus["content_sha256"],
        dataset_sha256=current_dataset["sha256"],
        configuration_sha256=current_configuration["sha256"],
        baseline_report_sha256=_file_sha256(baseline_report_path),
        chunks_sha256="",
    )


def _load_json_object(path: Path, *, context: str) -> JsonObject:
    value, _digest = _load_json_object_with_digest(path, context=context)
    return value


def _load_json_object_with_digest(path: Path, *, context: str) -> tuple[JsonObject, str]:
    """Parse and fingerprint one byte snapshot so receipts cannot mix revisions."""
    try:
        source = path.read_bytes()
        raw: object = json.loads(source.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProvenanceError(f"cannot read {context}: {exc}") from exc
    return _as_object(raw, context=context), hashlib.sha256(source).hexdigest()


def load_baseline_query_vectors(
    path: Path, *, expected_dimensions: int
) -> dict[str, tuple[float, ...]]:
    """Load externally recorded connect-only BGE query vectors without inference."""
    root = _load_json_object(path, context="baseline query vectors")
    records = _as_object(root.get("vectors"), context="baseline query vectors.vectors")
    result: dict[str, tuple[float, ...]] = {}
    for identifier, raw_vector in records.items():
        values = _as_list(raw_vector, context=f"baseline vector {identifier}")
        vector = tuple(
            _finite_float(value, context=f"baseline vector {identifier}") for value in values
        )
        if len(vector) != expected_dimensions:
            raise ProvenanceError(
                f"baseline vector {identifier!r} has dimension {len(vector)}, expected {expected_dimensions}"
            )
        result[identifier] = vector
    return result


def _validate_trial_destinations(
    *,
    repo: Path,
    output: Path,
    cache_dir: Path,
    protected: Sequence[Path],
) -> None:
    resolved_repo = repo.resolve()
    resolved_output = output.resolve()
    resolved_cache = cache_dir.resolve()
    if resolved_output == resolved_repo or resolved_repo in resolved_output.parents:
        raise ValueError("--output must be outside the frozen repository")
    if resolved_cache == resolved_repo or resolved_repo in resolved_cache.parents:
        raise ValueError("--cache-dir must be outside the frozen repository")
    if resolved_output == resolved_cache or resolved_output in resolved_cache.parents:
        raise ValueError("--output and --cache-dir must not contain each other")
    for source in protected:
        resolved_source = source.resolve()
        if resolved_output == resolved_source or resolved_cache == resolved_source:
            raise ValueError("trial output or cache would overwrite a protected input")
        if resolved_source.is_dir() and (
            resolved_output in resolved_source.parents or resolved_cache in resolved_source.parents
        ):
            raise ValueError("trial output or cache must not be inside a protected input directory")
    if output.exists() and output.is_dir():
        raise ValueError("--output must name a report file")
    if output.exists() and output.stat().st_nlink > 1:
        raise ValueError("--output must be exclusively owned")


def execute_trial(
    *,
    repo: Path,
    queries_path: Path,
    baseline_report_path: Path,
    diagnostic_path: Path,
    baseline_index: Path,
    baseline_query_vectors_path: Path,
    cache_dir: Path,
    model: ModelIdentity,
    endpoint: str,
    query_prefix: str,
    document_prefix: str,
    reranker: OpenAiRerankClient | None,
) -> dict[str, object]:
    """Run a complete candidate comparison after replaying the frozen BGE control."""
    protected_hashes = {
        "baseline_index": _file_sha256(baseline_index),
        "baseline_report": _file_sha256(baseline_report_path),
        "diagnostic": _file_sha256(diagnostic_path),
        "baseline_query_vectors": _file_sha256(baseline_query_vectors_path),
        "queries": _file_sha256(queries_path),
    }
    inputs_unbound = verify_baseline_inputs(
        repo=repo, queries_path=queries_path, baseline_report_path=baseline_report_path
    )
    report = _load_json_object(baseline_report_path, context="baseline report")
    corpus = _as_object(report.get("corpus"), context="baseline report.corpus")
    paths = _as_list(corpus.get("paths"), context="baseline report.corpus.paths")
    corpus_paths = {path for path in paths if isinstance(path, str)}
    if len(corpus_paths) != len(paths):
        raise ProvenanceError("baseline report corpus paths are invalid")
    dataset_bytes = queries_path.read_bytes()
    queries = retrieval_eval.load_queries(
        queries_path, corpus_paths=corpus_paths, dataset_bytes=dataset_bytes
    )
    chunks = frozen_chunks(baseline_index)
    inputs = TrialInputs(
        corpus_sha256=inputs_unbound.corpus_sha256,
        dataset_sha256=inputs_unbound.dataset_sha256,
        configuration_sha256=inputs_unbound.configuration_sha256,
        baseline_report_sha256=inputs_unbound.baseline_report_sha256,
        chunks_sha256=chunks_fingerprint(chunks),
    )
    diagnostic = _load_json_object(diagnostic_path, context="baseline diagnostic")
    vectors = load_baseline_query_vectors(baseline_query_vectors_path, expected_dimensions=1024)
    reasons = frozen_lifecycle_reasons(repo)
    if set(reasons) != corpus_paths:
        raise ProvenanceError("frozen lifecycle graph paths do not match baseline corpus paths")
    replay_baseline_hybrid(
        queries=queries,
        index_path=baseline_index,
        query_vectors=vectors,
        diagnostic=diagnostic,
        lifecycle_reasons=reasons,
    )
    transformed_chunks = tuple((path, f"{document_prefix}{text}") for path, text in chunks)
    transformed_queries = tuple(f"{query_prefix}{query.query}" for query in queries)
    client = OpenAiEmbeddingClient(
        endpoint=endpoint,
        model=model,
        transport=LoopbackJsonTransport(),
        timeout_seconds=60.0,
    )
    document_encoding = load_or_encode_cached(
        cache_dir=cache_dir,
        namespace="documents",
        model=model,
        inputs=inputs,
        texts=[text for _path, text in transformed_chunks],
        encoder=client,
    )
    query_encoding = load_or_encode_cached(
        cache_dir=cache_dir,
        namespace="queries",
        model=model,
        inputs=inputs,
        texts=transformed_queries,
        encoder=client,
    )
    candidate = run_candidate_trial(
        queries=queries,
        index_path=baseline_index,
        chunks=chunks,
        chunk_vectors=document_encoding.vectors,
        query_vectors=query_encoding.vectors,
        query_encoding_latencies_ms=[None] * len(queries),
        lifecycle_by_query={query.identifier: reasons for query in queries},
        candidate_limit=_RAW_CANDIDATE_LIMIT,
        reranker=reranker,
        model=model,
        inputs=inputs,
        document_encoding=document_encoding,
        query_encoding=query_encoding,
    )
    after = verify_baseline_inputs(
        repo=repo, queries_path=queries_path, baseline_report_path=baseline_report_path
    )
    if after != inputs_unbound or protected_hashes != {
        "baseline_index": _file_sha256(baseline_index),
        "baseline_report": _file_sha256(baseline_report_path),
        "diagnostic": _file_sha256(diagnostic_path),
        "baseline_query_vectors": _file_sha256(baseline_query_vectors_path),
        "queries": _file_sha256(queries_path),
    }:
        raise ProvenanceError("a frozen input changed during candidate execution")
    return {
        "schema_version": _REPORT_SCHEMA_VERSION,
        "status": "measured",
        "candidate": candidate,
        "baseline_replay": {"passed": True, "mode": "hybrid", "candidate_limit": 30},
        "locators": {
            "repo": str(repo),
            "queries": str(queries_path),
            "baseline_report": str(baseline_report_path),
            "diagnostic": str(diagnostic_path),
            "baseline_index": str(baseline_index),
            "baseline_query_vectors": str(baseline_query_vectors_path),
        },
    }


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--baseline-report", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    parser.add_argument("--baseline-index", type=Path, required=True)
    parser.add_argument("--baseline-query-vectors", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--embedding-endpoint", required=True)
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--artifact-sha256", required=True)
    parser.add_argument("--artifact-format", required=True)
    parser.add_argument("--dimensions", type=int, required=True)
    parser.add_argument("--preprocessing", required=True)
    parser.add_argument("--artifact-path", type=Path, required=True)
    parser.add_argument("--query-prefix", default="")
    parser.add_argument("--document-prefix", default="")
    parser.add_argument("--rerank-endpoint")
    parser.add_argument("--rerank-model-id")
    parser.add_argument("--rerank-revision")
    parser.add_argument("--rerank-artifact-sha256")
    parser.add_argument("--rerank-artifact-format")
    parser.add_argument("--rerank-preprocessing")
    parser.add_argument("--rerank-artifact-path", type=Path)
    parser.add_argument(
        "--runtime-observation",
        type=Path,
        help="optional externally measured startup, RSS, or installation receipt JSON",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run an offline candidate trial and write a report only after all checks pass."""
    args = _argument_parser().parse_args(argv)
    model = ModelIdentity(
        model_id=args.model_id,
        revision=args.revision,
        artifact_sha256=args.artifact_sha256,
        artifact_format=args.artifact_format,
        dimensions=args.dimensions,
        preprocessing=(
            f"{args.preprocessing}; query_prefix={args.query_prefix!r}; "
            f"document_prefix={args.document_prefix!r}"
        ),
    )
    try:
        repo = args.repo.resolve()
        queries_path = args.queries.resolve()
        baseline_report = args.baseline_report.resolve()
        diagnostic = args.diagnostic.resolve()
        baseline_index = args.baseline_index.resolve()
        baseline_vectors = args.baseline_query_vectors.resolve()
        runtime_observation = (
            args.runtime_observation.resolve() if args.runtime_observation is not None else None
        )
        runtime_observation_snapshot = (
            _load_json_object_with_digest(runtime_observation, context="runtime observation")
            if runtime_observation is not None
            else None
        )
        _validate_trial_destinations(
            repo=repo,
            output=args.output,
            cache_dir=args.cache_dir,
            protected=(
                queries_path,
                baseline_report,
                diagnostic,
                baseline_index,
                baseline_vectors,
                repo / "agent-practice-docs.toml",
                *((runtime_observation,) if runtime_observation is not None else ()),
            ),
        )
        if _file_sha256(args.artifact_path) != model.artifact_sha256:
            raise ProvenanceError("candidate artifact bytes do not match --artifact-sha256")
        rerank_fields = (
            args.rerank_model_id,
            args.rerank_revision,
            args.rerank_artifact_sha256,
            args.rerank_artifact_format,
            args.rerank_preprocessing,
            args.rerank_artifact_path,
        )
        if args.rerank_endpoint is None and any(field is not None for field in rerank_fields):
            raise ValueError("reranker identity fields require --rerank-endpoint")
        if args.rerank_endpoint is not None and any(field is None for field in rerank_fields):
            raise ValueError("--rerank-endpoint requires all reranker identity fields")
        reranker = None
        if args.rerank_endpoint is not None:
            assert args.rerank_artifact_path is not None
            if _file_sha256(args.rerank_artifact_path) != args.rerank_artifact_sha256:
                raise ProvenanceError(
                    "reranker artifact bytes do not match --rerank-artifact-sha256"
                )
            reranker = OpenAiRerankClient(
                endpoint=args.rerank_endpoint,
                model=ModelIdentity(
                    model_id=args.rerank_model_id or "",
                    revision=args.rerank_revision or "",
                    artifact_sha256=args.rerank_artifact_sha256 or "",
                    artifact_format=args.rerank_artifact_format or "",
                    dimensions=None,
                    preprocessing=args.rerank_preprocessing or "",
                ),
                transport=LoopbackJsonTransport(),
                timeout_seconds=60.0,
            )
        report = execute_trial(
            repo=repo,
            queries_path=queries_path,
            baseline_report_path=baseline_report,
            diagnostic_path=diagnostic,
            baseline_index=baseline_index,
            baseline_query_vectors_path=baseline_vectors,
            cache_dir=args.cache_dir,
            model=model,
            endpoint=args.embedding_endpoint,
            query_prefix=args.query_prefix,
            document_prefix=args.document_prefix,
            reranker=reranker,
        )
        report["artifact_verification"] = {
            "candidate": {"path": str(args.artifact_path.resolve()), "sha256_verified": True},
            "reranker": (
                {
                    "path": str(args.rerank_artifact_path.resolve()),
                    "sha256_verified": True,
                }
                if args.rerank_artifact_path is not None
                else None
            ),
        }
        if runtime_observation is not None:
            assert runtime_observation_snapshot is not None
            runtime_observation_values, runtime_observation_sha256 = runtime_observation_snapshot
            if _file_sha256(runtime_observation) != runtime_observation_sha256:
                raise ProvenanceError("runtime observation changed during candidate execution")
            report["runtime_observation"] = {
                "source": "externally supplied active-machine observation",
                "sha256": runtime_observation_sha256,
                "values": runtime_observation_values,
            }
    except (OSError, retrieval_eval.DatasetValidationError, TrialError, ValueError) as exc:
        _argument_parser().error(str(exc))
    _atomic_write_json(args.output, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
