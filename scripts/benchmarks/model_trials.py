"""Run a provenance-preserving, offline retrieval-model trial.

This is an experiment runner, not an Agent Practice Docs backend.  It reads the frozen
baseline index with SQLite URI ``mode=ro`` and sends candidate requests only to
an explicitly supplied loopback HTTP endpoint.  A completed report therefore
records one machine's observations; it does not make a deployment decision.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.index.store.vectors import normalized_weighted_fusion
from scripts.benchmarks import retrieval_eval
from scripts.benchmarks.frozen_baseline import (
    BACKEND_OVERSAMPLE,
    PUBLIC_LIMIT,
    RAW_CANDIDATE_LIMIT,
    ProvenanceError,
    RankedPath,
    TrialError,
    TrialInputs,
    apply_lifecycle_order,
    as_list,
    as_object,
    atomic_write_json,
    chunks_fingerprint,
    file_sha256,
    frozen_chunks,
    frozen_document_text,
    frozen_lifecycle_reasons,
    lexical_scores,
    load_baseline_query_vectors,
    load_json_object,
    load_json_object_with_digest,
    replay_baseline_hybrid,
    verify_baseline_inputs,
)
from scripts.benchmarks.trial_endpoints import (
    LoopbackJsonTransport,
    ModelIdentity,
    OpenAiEmbeddingClient,
    OpenAiRerankClient,
    TimedVectors,
    load_or_encode_cached,
    rerank_raw_candidates,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


_REPORT_SCHEMA_VERSION = 1
_EPSILON = 1e-12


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
            chunk_limit=candidate_limit * BACKEND_OVERSAMPLE,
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
            [item.path for item in raw_before[:PUBLIC_LIMIT]], query.relevance
        )
        before_paths = [item.path for item in before[:PUBLIC_LIMIT]]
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
                [item.path for item in raw_after[:PUBLIC_LIMIT]], query.relevance
            )
            after_metrics = retrieval_eval.calculate_metrics(
                [item.path for item in after[:PUBLIC_LIMIT]], query.relevance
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
        "baseline_index": file_sha256(baseline_index),
        "baseline_report": file_sha256(baseline_report_path),
        "diagnostic": file_sha256(diagnostic_path),
        "baseline_query_vectors": file_sha256(baseline_query_vectors_path),
        "queries": file_sha256(queries_path),
    }
    inputs_unbound = verify_baseline_inputs(
        repo=repo, queries_path=queries_path, baseline_report_path=baseline_report_path
    )
    report = load_json_object(baseline_report_path, context="baseline report")
    corpus = as_object(report.get("corpus"), context="baseline report.corpus")
    paths = as_list(corpus.get("paths"), context="baseline report.corpus.paths")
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
    diagnostic = load_json_object(diagnostic_path, context="baseline diagnostic")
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
        candidate_limit=RAW_CANDIDATE_LIMIT,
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
        "baseline_index": file_sha256(baseline_index),
        "baseline_report": file_sha256(baseline_report_path),
        "diagnostic": file_sha256(diagnostic_path),
        "baseline_query_vectors": file_sha256(baseline_query_vectors_path),
        "queries": file_sha256(queries_path),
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
            load_json_object_with_digest(runtime_observation, context="runtime observation")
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
        if file_sha256(args.artifact_path) != model.artifact_sha256:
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
            if file_sha256(args.rerank_artifact_path) != args.rerank_artifact_sha256:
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
            if file_sha256(runtime_observation) != runtime_observation_sha256:
                raise ProvenanceError("runtime observation changed during candidate execution")
            report["runtime_observation"] = {
                "source": "externally supplied active-machine observation",
                "sha256": runtime_observation_sha256,
                "values": runtime_observation_values,
            }
    except (OSError, retrieval_eval.DatasetValidationError, TrialError, ValueError) as exc:
        _argument_parser().error(str(exc))
    atomic_write_json(args.output, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
