"""Score a candidate embedding model's vectors against the frozen baseline control."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.index.store.vectors import normalized_weighted_fusion
from scripts.benchmarks.models.candidate_vectors import (
    validate_candidate_vectors,
    vector_document_scores,
)
from scripts.benchmarks.models.trial_endpoints import rerank_raw_candidates
from scripts.benchmarks.retrieval import frozen_index
from scripts.benchmarks.retrieval.frozen_baseline import (
    BACKEND_OVERSAMPLE,
    PUBLIC_LIMIT,
    ProvenanceError,
    RankedPath,
    TrialError,
    apply_lifecycle_order,
    ranked_payload,
)
from scripts.benchmarks.retrieval.metrics import calculate_metrics, mean_metrics
from scripts.benchmarks.retrieval.receipts import fingerprint

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from scripts.benchmarks.models.trial_endpoints import (
        ModelIdentity,
        OpenAiRerankClient,
        TimedVectors,
    )
    from scripts.benchmarks.retrieval.dataset import EvalQuery
    from scripts.benchmarks.retrieval.frozen_baseline import TrialInputs
    from scripts.benchmarks.retrieval.metrics import MetricsResult


class CandidateQueryResult(TypedDict):
    """Serializable evidence for one query's fixed before/after candidate set."""

    id: str
    query: str
    relevance: dict[str, int]
    raw_pre_rerank: list[dict[str, object]]
    raw_post_rerank: list[dict[str, object]] | None
    pre_rerank: list[dict[str, object]]
    post_rerank: list[dict[str, object]] | None
    pre_metrics: MetricsResult
    post_metrics: MetricsResult | None
    raw_pre_metrics: MetricsResult
    raw_post_metrics: MetricsResult | None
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
    mean_pre_metrics: MetricsResult
    mean_post_metrics: MetricsResult | None
    mean_raw_pre_metrics: MetricsResult
    mean_raw_post_metrics: MetricsResult | None
    queries: list[CandidateQueryResult]


@dataclass(frozen=True)
class TrialControl:
    """The frozen baseline one candidate is compared against."""

    queries: Sequence[EvalQuery]
    index_path: Path
    chunks: Sequence[tuple[str, str]]
    inputs: TrialInputs
    lifecycle_by_query: Mapping[str, Mapping[str, str | None]]
    candidate_limit: int


@dataclass(frozen=True)
class CandidateEncodings:
    """The candidate model's vectors and the timing observed while encoding them."""

    chunk_vectors: Sequence[Sequence[float]]
    query_vectors: Sequence[Sequence[float]]
    query_latencies_ms: Sequence[float | None]
    documents: TimedVectors
    queries: TimedVectors


@dataclass(frozen=True)
class _Scorer:
    """What every query of one trial is scored with."""

    index_path: Path
    candidate_limit: int
    vector_chunks: Sequence[tuple[str, Sequence[float]]]
    documents: Mapping[str, str]
    reranker: OpenAiRerankClient | None

    def score(
        self,
        query: EvalQuery,
        vector: Sequence[float],
        reasons: Mapping[str, str | None],
    ) -> CandidateQueryResult:
        lexical = frozen_index.lexical_scores(
            index_path=self.index_path, query=query.query, candidate_limit=self.candidate_limit
        )
        dense = vector_document_scores(
            query=vector,
            chunks=self.vector_chunks,
            chunk_limit=self.candidate_limit * BACKEND_OVERSAMPLE,
        )
        raw_scores = normalized_weighted_fusion(lexical, dense, alpha=0.5)[: self.candidate_limit]
        raw_before = tuple(
            RankedPath(path=path, score=score, excluded_reason=reasons.get(path))
            for path, score in raw_scores
        )
        if any(item.path not in reasons for item in raw_before):
            raise ProvenanceError("candidate lacks a frozen lifecycle classification")
        before = apply_lifecycle_order(raw_scores, reasons=reasons)
        result: CandidateQueryResult = {
            "id": query.identifier,
            "query": query.query,
            "relevance": query.relevance,
            "raw_pre_rerank": ranked_payload(raw_before),
            "raw_post_rerank": None,
            "pre_rerank": ranked_payload(before),
            "post_rerank": None,
            "pre_metrics": _top_metrics(before, query),
            "post_metrics": None,
            "raw_pre_metrics": _top_metrics(raw_before, query),
            "raw_post_metrics": None,
            "lexical_candidate_count": len(lexical),
            "vector_candidate_count": len(dense),
            "query_encoding_latency_ms": None,
            "rerank_latency_ms": None,
        }
        if self.reranker is None:
            return result
        raw_after, result["rerank_latency_ms"] = rerank_raw_candidates(
            query=query.query,
            candidates=raw_before,
            document_text=self.documents,
            client=self.reranker,
        )
        after = apply_lifecycle_order(
            [(item.path, item.score) for item in raw_after], reasons=reasons
        )
        result["raw_post_rerank"] = ranked_payload(raw_after)
        result["post_rerank"] = ranked_payload(after)
        result["raw_post_metrics"] = _top_metrics(raw_after, query)
        result["post_metrics"] = _top_metrics(after, query)
        return result


def _top_metrics(ranked: Sequence[RankedPath], query: EvalQuery) -> MetricsResult:
    return calculate_metrics([item.path for item in ranked[:PUBLIC_LIMIT]], query.relevance)


def run_candidate_trial(
    control: TrialControl,
    encodings: CandidateEncodings,
    *,
    model: ModelIdentity,
    reranker: OpenAiRerankClient | None,
) -> CandidateTrialResult:
    """Compare a candidate embedding model with optional fixed-pool reranking.

    Callers must obtain candidate vectors through ``load_or_encode_cached`` and
    construct ``lifecycle_by_query`` from the immutable baseline control.  The
    runner refuses a missing lifecycle row instead of treating it as current.
    """
    _validate_trial(control, encodings, model)
    scorer = _Scorer(
        index_path=control.index_path,
        candidate_limit=control.candidate_limit,
        vector_chunks=[
            (path, vector)
            for (path, _text), vector in zip(control.chunks, encodings.chunk_vectors, strict=True)
        ],
        documents=frozen_index.frozen_document_text(control.index_path),
        reranker=reranker,
    )
    results: list[CandidateQueryResult] = []
    for query, vector, query_latency in zip(
        control.queries, encodings.query_vectors, encodings.query_latencies_ms, strict=True
    ):
        reasons = control.lifecycle_by_query.get(query.identifier)
        if reasons is None:
            raise ProvenanceError(f"query {query.identifier!r} lacks a frozen lifecycle control")
        result = scorer.score(query, vector, reasons)
        result["query_encoding_latency_ms"] = query_latency
        results.append(result)
    reranking: dict[str, object] | None = None
    if reranker is not None:
        reranking = {
            "model": asdict(reranker.model),
            "candidate_policy": "fixed fused candidates before lifecycle presentation",
            "latency_ms": [
                latency for row in results if (latency := row["rerank_latency_ms"]) is not None
            ],
            "timing_scope": "active-machine single-process observations",
        }
    return {
        "model": asdict(model),
        "inputs": asdict(control.inputs),
        "provisional": any(query.is_draft for query in control.queries),
        "document_encoding": _encoding_receipt(encodings.documents),
        "query_encoding": _encoding_receipt(encodings.queries),
        "reranking": reranking,
        "mean_pre_metrics": mean_metrics([row["pre_metrics"] for row in results]),
        "mean_post_metrics": _mean_reranked([row["post_metrics"] for row in results], reranker),
        "mean_raw_pre_metrics": mean_metrics([row["raw_pre_metrics"] for row in results]),
        "mean_raw_post_metrics": _mean_reranked(
            [row["raw_post_metrics"] for row in results], reranker
        ),
        "queries": results,
    }


def _mean_reranked(
    rows: Sequence[MetricsResult | None], reranker: OpenAiRerankClient | None
) -> MetricsResult | None:
    if reranker is None:
        return None
    return mean_metrics([row for row in rows if row is not None])


def _encoding_receipt(encoding: TimedVectors) -> dict[str, object]:
    return {
        "cache_hit": encoding.cache_hit,
        "latency_ms": encoding.latency_ms,
        "timing_scope": "candidate HTTP encoding only; cache hits have no fresh timing",
    }


def _validate_trial(
    control: TrialControl, encodings: CandidateEncodings, model: ModelIdentity
) -> None:
    if len(control.chunks) != len(encodings.chunk_vectors):
        raise TrialError("candidate document vector count does not match frozen chunk count")
    if len(control.queries) != len(encodings.query_vectors):
        raise TrialError("candidate query vector count does not match query count")
    if len(control.queries) != len(encodings.query_latencies_ms):
        raise TrialError("candidate query timings do not match query count")
    if control.candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    dimensions = model.dimensions
    if dimensions is None or dimensions < 1:
        raise TrialError("candidate model must declare positive embedding dimensions")
    if control.inputs.chunks_sha256 != fingerprint(control.chunks):
        raise ProvenanceError("frozen chunk identities or content differ from trial inputs")
    validate_candidate_vectors(encodings.chunk_vectors, expected_dimensions=dimensions)
    validate_candidate_vectors(encodings.query_vectors, expected_dimensions=dimensions)
