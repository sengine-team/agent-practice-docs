"""Capture a replayable BGE retrieval diagnostic beside an isolated baseline.

The helper is intentionally outside Agent Practice Docs's product backend.  It reads a
fresh ``retrieval_eval.py`` report and its isolated hybrid SQLite database,
asks the already-running shared embedding daemon for query vectors, and writes
two new receipts only after proving that its public replay matches the report.
"""

from __future__ import annotations

import argparse
import math
import os
import time
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object
from agent_practice_docs.index.store.vectors import normalized_weighted_fusion
from agent_practice_docs.semantic.daemon_client import daemon_state, readiness
from agent_practice_docs.semantic.embedding import embed
from scripts.benchmarks import baseline_binding, frozen_baseline, frozen_index, retrieval_dataset
from scripts.benchmarks.capture_outputs import publish_receipts, validate_capture_output
from scripts.benchmarks.index_coverage import (
    CaptureError,
    index_model_identity,
    vector_coverage,
)
from scripts.benchmarks.receipts import (
    file_sha256,
    fingerprint,
    read_json_object,
)
from scripts.benchmarks.retrieval_metrics import calculate_metrics, mean_metrics

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from scripts.benchmarks.index_coverage import VectorCoverageReceipt
    from scripts.benchmarks.retrieval_metrics import MetricsResult


_CANDIDATE_LIMIT = 30
_PUBLIC_LIMIT = 10
_SCHEMA_VERSION = 1


class CaptureQuery(TypedDict):
    id: str
    query: str
    relevance: dict[str, int]
    raw_candidates: list[dict[str, JsonValue]]
    public_ranked_paths: list[str]
    replayed_public_paths: list[str]
    public_order_matches: bool
    raw_metrics: MetricsResult
    public_metrics: MetricsResult


class QueryVectorReceipt(TypedDict):
    schema_version: int
    identity: dict[str, object]
    inputs: dict[str, object]
    vectors: dict[str, list[float]]
    query_latency_ms: dict[str, float]
    timing_scope: str


class DiagnosticReceipt(TypedDict):
    schema_version: int
    provisional: bool
    baseline_report_sha256: str
    inputs: dict[str, object]
    vector_coverage: VectorCoverageReceipt
    query_count: int
    raw_backend_metrics: MetricsResult
    public_metrics: MetricsResult
    per_query_controls: dict[str, object]


def _baseline_report(path: Path) -> JsonObject:
    report, _digest = read_json_object(path, context="baseline report", error=CaptureError)
    return report


def _required_object(value: JsonValue | None, *, context: str) -> JsonObject:
    if not is_json_object(value):
        raise CaptureError(f"{context} must be a JSON object")
    return value


def _required_string_list(value: JsonValue | None, *, context: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise CaptureError(f"{context} must be an array of strings")
    return [item for item in value if isinstance(item, str)]


def _validate_connect_only_environment() -> None:
    configuration = embed.semantic_search_configuration()
    if configuration["semantic_mode"] != "daemon" or not configuration["semantic_connect_only"]:
        raise CaptureError(
            "capture requires AGENT_PRACTICE_DOCS_SEMANTIC_MODE=daemon and AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1"
        )
    if os.environ.get("HF_HUB_OFFLINE") != "1" or os.environ.get("TRANSFORMERS_OFFLINE") != "1":
        raise CaptureError("capture requires HF_HUB_OFFLINE=1 and TRANSFORMERS_OFFLINE=1")
    if os.environ.get("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", "").strip():
        raise CaptureError("capture must not enable AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK")
    if os.environ.get("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE") != "4":
        raise CaptureError("capture requires AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE=4")


def _require_ready_shared_daemon() -> dict[str, object]:
    """Require the shared daemon to be ready without granting it spawn authority."""
    status = readiness.ensure_ready(timeout_sec=30.0, spawn=False)
    expected_revision = embed.PINNED_REVISION
    if (
        status.get("state") != "ready"
        or status.get("available") is not True
        or not isinstance(expected_revision, str)
        or status.get("model_revision") != expected_revision
    ):
        raise CaptureError(f"shared embedding daemon is not ready: {status!r}")
    return status


def _load_queries_for_report(
    *, repo: Path, queries_path: Path, baseline_report: Path
) -> tuple[list[retrieval_dataset.EvalQuery], frozen_baseline.CaptureInputs, list[str]]:
    bound = baseline_binding.verify_baseline_inputs(
        repo=repo, queries_path=queries_path, baseline_report_path=baseline_report
    )
    report = _baseline_report(baseline_report)
    corpus = _required_object(report.get("corpus"), context="baseline report.corpus")
    paths = _required_string_list(corpus.get("paths"), context="baseline report.corpus.paths")
    dataset_bytes = queries_path.read_bytes()
    queries = retrieval_dataset.load_queries(
        queries_path, corpus_paths=set(paths), dataset_bytes=dataset_bytes
    )
    return (
        queries,
        frozen_baseline.CaptureInputs(
            corpus_sha256=bound.corpus_sha256,
            dataset_sha256=bound.dataset_sha256,
            configuration_sha256=bound.configuration_sha256,
            baseline_report_sha256=bound.baseline_report_sha256,
            hybrid_index_sha256="",
            chunks_sha256="",
        ),
        paths,
    )


def _baseline_public_paths(baseline_report: Path) -> dict[str, list[str]]:
    report = _baseline_report(baseline_report)
    modes = _required_object(report.get("modes"), context="baseline report.modes")
    hybrid = _required_object(modes.get("hybrid"), context="baseline report.modes.hybrid")
    raw_queries = hybrid.get("queries")
    if not isinstance(raw_queries, list):
        raise CaptureError("baseline report hybrid queries must be an array")
    result: dict[str, list[str]] = {}
    for raw_query in raw_queries:
        query = _required_object(raw_query, context="baseline report hybrid query")
        identifier = query.get("id")
        if not isinstance(identifier, str) or identifier in result:
            raise CaptureError("baseline report hybrid queries have invalid or duplicate IDs")
        result[identifier] = _required_string_list(
            query.get("ranked_paths"), context="baseline report hybrid ranked_paths"
        )
    return result


def _serialize_candidates(
    raw: Sequence[tuple[str, float]], *, reasons: Mapping[str, str | None]
) -> list[dict[str, JsonValue]]:
    rows: list[dict[str, JsonValue]] = []
    for path, score in raw:
        reason = reasons.get(path)
        if path not in reasons:
            raise CaptureError(f"candidate {path!r} lacks a frozen lifecycle reason")
        rows.append({"path": path, "score": score, "excluded_reason": reason})
    return rows


def capture(
    *,
    repo: Path,
    queries_path: Path,
    baseline_report: Path,
    hybrid_index: Path,
    query_vector: Callable[[str], list[float] | None],
) -> tuple[DiagnosticReceipt, QueryVectorReceipt]:
    """Build receipts in memory; callers write them only after a drift check."""
    queries, unbound_inputs, report_paths = _load_queries_for_report(
        repo=repo, queries_path=queries_path, baseline_report=baseline_report
    )
    chunks = frozen_index.frozen_chunks(hybrid_index)
    inputs = frozen_baseline.CaptureInputs(
        corpus_sha256=unbound_inputs.corpus_sha256,
        dataset_sha256=unbound_inputs.dataset_sha256,
        configuration_sha256=unbound_inputs.configuration_sha256,
        baseline_report_sha256=unbound_inputs.baseline_report_sha256,
        hybrid_index_sha256=file_sha256(hybrid_index),
        chunks_sha256=fingerprint(chunks),
    )
    coverage = vector_coverage(hybrid_index, chunks=chunks)
    model_identity = index_model_identity(coverage)
    reasons = frozen_baseline.frozen_lifecycle_reasons(repo)
    if set(reasons) != set(report_paths):
        raise CaptureError("frozen lifecycle graph paths do not match baseline report paths")
    expected_public = _baseline_public_paths(baseline_report)
    if set(expected_public) != {query.identifier for query in queries}:
        raise CaptureError("baseline report hybrid paths do not cover the current query set")
    vectors: dict[str, list[float]] = {}
    query_latency_ms: dict[str, float] = {}
    controls: list[CaptureQuery] = []
    raw_metrics: list[MetricsResult] = []
    public_metrics: list[MetricsResult] = []
    for query in queries:
        started = time.perf_counter()
        vector = query_vector(query.query)
        query_latency_ms[query.identifier] = (time.perf_counter() - started) * 1000.0
        if (
            vector is None
            or len(vector) != embed.DIM
            or any(not math.isfinite(value) for value in vector)
        ):
            raise CaptureError(
                f"shared daemon returned an invalid query vector for {query.identifier!r}"
            )
        vectors[query.identifier] = vector
        lexical = frozen_index.lexical_scores(
            index_path=hybrid_index, query=query.query, candidate_limit=_CANDIDATE_LIMIT
        )
        dense = frozen_index.baseline_vector_scores(
            index_path=hybrid_index, query_vector=vector, candidate_limit=_CANDIDATE_LIMIT
        )
        raw = normalized_weighted_fusion(lexical, dense, alpha=0.5)[:_CANDIDATE_LIMIT]
        replayed = frozen_baseline.apply_lifecycle_order(raw, reasons=reasons)[:_PUBLIC_LIMIT]
        replayed_paths = [item.path for item in replayed]
        public_paths = expected_public[query.identifier]
        if replayed_paths != public_paths:
            raise CaptureError(f"public baseline replay differs for {query.identifier!r}")
        raw_result = calculate_metrics(
            [path for path, _score in raw[:_PUBLIC_LIMIT]], query.relevance
        )
        public_result = calculate_metrics(replayed_paths, query.relevance)
        raw_metrics.append(raw_result)
        public_metrics.append(public_result)
        controls.append(
            {
                "id": query.identifier,
                "query": query.query,
                "relevance": query.relevance,
                "raw_candidates": _serialize_candidates(raw, reasons=reasons),
                "public_ranked_paths": public_paths,
                "replayed_public_paths": replayed_paths,
                "public_order_matches": True,
                "raw_metrics": raw_result,
                "public_metrics": public_result,
            }
        )
    input_json = asdict(inputs)
    diagnostic: DiagnosticReceipt = {
        "schema_version": _SCHEMA_VERSION,
        "provisional": any(query.is_draft for query in queries),
        "baseline_report_sha256": inputs.baseline_report_sha256,
        "inputs": input_json,
        "vector_coverage": coverage,
        "query_count": len(queries),
        "raw_backend_metrics": mean_metrics(raw_metrics),
        "public_metrics": mean_metrics(public_metrics),
        "per_query_controls": {
            "hybrid": {
                "candidate_limit": _CANDIDATE_LIMIT,
                "vector_chunk_limit": _CANDIDATE_LIMIT * 4,
                "public_order_replay_matches": len(controls),
                "queries": controls,
            }
        },
    }
    vectors_receipt: QueryVectorReceipt = {
        "schema_version": _SCHEMA_VERSION,
        "identity": {
            **model_identity,
            "preprocessing": "agent_practice_docs.semantic.embedding.embed.embed_query raw query",
            "preflight_expected_identity": {
                "model_id": embed.MODEL_ID,
                "revision": embed.PINNED_REVISION,
                "dimensions": embed.DIM,
            },
            "transport_status_after_capture": daemon_state.daemon_status(),
        },
        "inputs": input_json,
        "vectors": vectors,
        "query_latency_ms": query_latency_ms,
        "timing_scope": "active-machine shared-daemon query calls; not a controlled benchmark",
    }
    return diagnostic, vectors_receipt


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--baseline-report", type=Path, required=True)
    parser.add_argument("--hybrid-index", type=Path, required=True)
    parser.add_argument("--diagnostic-output", type=Path, required=True)
    parser.add_argument("--query-vectors-output", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    repo = args.repo.resolve()
    queries = args.queries.resolve()
    report = args.baseline_report.resolve()
    index = args.hybrid_index.resolve()
    diagnostic_output = args.diagnostic_output.resolve()
    vectors_output = args.query_vectors_output.resolve()
    protected = (queries, report, index)
    try:
        _validate_connect_only_environment()
        validate_capture_output(diagnostic_output, repo=repo, protected=protected)
        validate_capture_output(vectors_output, repo=repo, protected=protected)
        if diagnostic_output == vectors_output:
            raise ValueError("diagnostic and vector outputs must be distinct")
        before_binding = baseline_binding.verify_baseline_inputs(
            repo=repo, queries_path=queries, baseline_report_path=report
        )
        before = (file_sha256(queries), file_sha256(report), file_sha256(index))
        preflight_status = _require_ready_shared_daemon()
        diagnostic, vectors = capture(
            repo=repo,
            queries_path=queries,
            baseline_report=report,
            hybrid_index=index,
            query_vector=embed.embed_query,
        )
        after = (file_sha256(queries), file_sha256(report), file_sha256(index))
        after_binding = baseline_binding.verify_baseline_inputs(
            repo=repo, queries_path=queries, baseline_report_path=report
        )
        if before != after or before_binding != after_binding:
            raise CaptureError("capture inputs changed; refusing to publish partial receipts")
    except (
        OSError,
        frozen_baseline.ProvenanceError,
        retrieval_dataset.DatasetValidationError,
        CaptureError,
        ValueError,
    ) as exc:
        _argument_parser().error(str(exc))
    vectors["identity"]["preflight_status"] = preflight_status
    try:
        publish_receipts(
            diagnostic_path=diagnostic_output,
            diagnostic=diagnostic,
            vectors_path=vectors_output,
            vectors=vectors,
        )
    except (OSError, ValueError) as exc:
        _argument_parser().error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
