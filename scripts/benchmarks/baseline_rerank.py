"""Rerank the verified BGE baseline's fixed raw candidate pools.

This experiment sidecar never re-embeds the frozen corpus or queries.  It
first proves the saved BGE vectors still reproduce the captured raw and public
controls, then sends only each fixed raw top-30 pool to a declared loopback
rerank endpoint.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value
from scripts.benchmarks import frozen_baseline, retrieval_eval, trial_endpoints

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


_PUBLIC_LIMIT = 10
_RAW_CANDIDATE_LIMIT = 30
_REPORT_SCHEMA_VERSION = 1
_BGE_DIMENSIONS = 1024
_BGE_MODEL_ID = "BAAI/bge-m3"
_BGE_QUERY_PREPROCESSING = "agent_practice_docs.semantic.embedding.embed.embed_query raw query"


class BaselineRerankError(RuntimeError):
    """Raised when baseline evidence cannot safely support reranking."""


class QueryRerankResult(TypedDict):
    id: str
    query: str
    relevance: dict[str, int]
    raw_pre_rerank: list[dict[str, object]]
    raw_post_rerank: list[dict[str, object]]
    public_pre_rerank: list[dict[str, object]]
    public_post_rerank: list[dict[str, object]]
    raw_pre_metrics: retrieval_eval.MetricsResult
    raw_post_metrics: retrieval_eval.MetricsResult
    public_pre_metrics: retrieval_eval.MetricsResult
    public_post_metrics: retrieval_eval.MetricsResult
    rerank_latency_ms: float


class BaselineRerankResult(TypedDict):
    schema_version: int
    status: str
    baseline: dict[str, object]
    reranker: dict[str, object]
    mean_raw_pre_metrics: retrieval_eval.MetricsResult
    mean_raw_post_metrics: retrieval_eval.MetricsResult
    mean_public_pre_metrics: retrieval_eval.MetricsResult
    mean_public_post_metrics: retrieval_eval.MetricsResult
    queries: list[QueryRerankResult]


@dataclass(frozen=True)
class CaptureInputs:
    corpus_sha256: str
    dataset_sha256: str
    configuration_sha256: str
    baseline_report_sha256: str
    hybrid_index_sha256: str
    chunks_sha256: str


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json_object(path: Path, *, context: str) -> JsonObject:
    try:
        source = path.read_bytes()
        raw: object = json.loads(source.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BaselineRerankError(f"cannot read {context}: {exc}") from exc
    if not is_json_object(raw):
        raise BaselineRerankError(f"{context} must be a JSON object")
    return raw


def _json_object_with_sha256(path: Path, *, context: str) -> tuple[JsonObject, str]:
    try:
        source = path.read_bytes()
        raw: object = json.loads(source.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BaselineRerankError(f"cannot read {context}: {exc}") from exc
    if not is_json_object(raw):
        raise BaselineRerankError(f"{context} must be a JSON object")
    return raw, hashlib.sha256(source).hexdigest()


def _required_object(value: JsonValue | None, *, context: str) -> JsonObject:
    if not is_json_object(value):
        raise BaselineRerankError(f"{context} must be a JSON object")
    return value


def _required_list(value: JsonValue | None, *, context: str) -> list[JsonValue]:
    if not is_json_value(value) or not isinstance(value, list):
        raise BaselineRerankError(f"{context} must be a JSON array")
    return value


def _required_paths(value: JsonValue | None, *, context: str) -> list[str]:
    rows = _required_list(value, context=context)
    if not all(isinstance(row, str) and row for row in rows):
        raise BaselineRerankError(f"{context} must be non-empty strings")
    return [row for row in rows if isinstance(row, str)]


def _finite_score(value: JsonValue | None, *, context: str) -> float:
    if isinstance(value, int):
        score = float(value)
    elif isinstance(value, float):
        score = value
    else:
        raise BaselineRerankError(f"{context} must be a finite number")
    if not math.isfinite(score):
        raise BaselineRerankError(f"{context} must be a finite number")
    return score


def _mean_metrics(rows: Sequence[retrieval_eval.MetricsResult]) -> retrieval_eval.MetricsResult:
    if not rows:
        raise BaselineRerankError("cannot calculate metrics for zero queries")
    return {
        "recall@1": sum(row["recall@1"] for row in rows) / len(rows),
        "recall@5": sum(row["recall@5"] for row in rows) / len(rows),
        "recall@10": sum(row["recall@10"] for row in rows) / len(rows),
        "ndcg@10": sum(row["ndcg@10"] for row in rows) / len(rows),
    }


def _capture_inputs(
    *, bound: frozen_baseline.TrialInputs, baseline_index: Path, chunks: Sequence[tuple[str, str]]
) -> CaptureInputs:
    return CaptureInputs(
        corpus_sha256=bound.corpus_sha256,
        dataset_sha256=bound.dataset_sha256,
        configuration_sha256=bound.configuration_sha256,
        baseline_report_sha256=bound.baseline_report_sha256,
        hybrid_index_sha256=_sha256_file(baseline_index),
        chunks_sha256=frozen_baseline.chunks_fingerprint(chunks),
    )


def _validate_receipt_inputs(
    *, diagnostic: JsonObject, vectors_receipt: JsonObject, expected: CaptureInputs
) -> None:
    expected_json: dict[str, JsonValue] = {
        "corpus_sha256": expected.corpus_sha256,
        "dataset_sha256": expected.dataset_sha256,
        "configuration_sha256": expected.configuration_sha256,
        "baseline_report_sha256": expected.baseline_report_sha256,
        "hybrid_index_sha256": expected.hybrid_index_sha256,
        "chunks_sha256": expected.chunks_sha256,
    }
    if (
        diagnostic.get("baseline_report_sha256") != expected.baseline_report_sha256
        or diagnostic.get("inputs") != expected_json
        or vectors_receipt.get("inputs") != expected_json
    ):
        raise BaselineRerankError("diagnostic or query-vector receipt does not bind these inputs")
    coverage = _required_object(diagnostic.get("vector_coverage"), context="diagnostic coverage")
    model = _required_object(coverage.get("model"), context="diagnostic coverage model")
    identity = _required_object(vectors_receipt.get("identity"), context="query vector identity")
    if (
        model.get("model_id") != _BGE_MODEL_ID
        or identity.get("model_id") != _BGE_MODEL_ID
        or model.get("model_id") != identity.get("model_id")
        or model.get("revision") != identity.get("revision")
        or model.get("dimensions") != _BGE_DIMENSIONS
        or identity.get("dimensions") != _BGE_DIMENSIONS
        or identity.get("preprocessing") != _BGE_QUERY_PREPROCESSING
    ):
        raise BaselineRerankError("query-vector identity does not match diagnostic BGE coverage")


def _load_queries(
    *, report: JsonObject, queries_path: Path
) -> tuple[list[retrieval_eval.EvalQuery], dict[str, list[str]]]:
    corpus = _required_object(report.get("corpus"), context="baseline report.corpus")
    paths = _required_paths(corpus.get("paths"), context="baseline report.corpus.paths")
    data = queries_path.read_bytes()
    queries = retrieval_eval.load_queries(queries_path, corpus_paths=set(paths), dataset_bytes=data)
    modes = _required_object(report.get("modes"), context="baseline report.modes")
    hybrid = _required_object(modes.get("hybrid"), context="baseline report.modes.hybrid")
    expected: dict[str, list[str]] = {}
    for value in _required_list(hybrid.get("queries"), context="baseline hybrid queries"):
        row = _required_object(value, context="baseline hybrid query")
        identifier = row.get("id")
        if not isinstance(identifier, str) or identifier in expected:
            raise BaselineRerankError("baseline report has duplicate or invalid hybrid query IDs")
        expected[identifier] = _required_paths(
            row.get("ranked_paths"), context="baseline hybrid ranked paths"
        )
    if set(expected) != {query.identifier for query in queries}:
        raise BaselineRerankError("baseline report hybrid results do not cover current queries")
    return queries, expected


def _fixed_raw_pools(
    *,
    diagnostic: JsonObject,
    queries: Sequence[retrieval_eval.EvalQuery],
    lifecycle_reasons: Mapping[str, str | None],
) -> dict[str, tuple[frozen_baseline.RankedPath, ...]]:
    controls = _required_object(diagnostic.get("per_query_controls"), context="diagnostic controls")
    hybrid = _required_object(controls.get("hybrid"), context="diagnostic hybrid controls")
    if (
        hybrid.get("candidate_limit") != _RAW_CANDIDATE_LIMIT
        or hybrid.get("vector_chunk_limit") != _RAW_CANDIDATE_LIMIT * 4
    ):
        raise BaselineRerankError("diagnostic does not declare the fixed raw top-30 candidate pool")
    rows = _required_list(hybrid.get("queries"), context="diagnostic hybrid controls")
    pools: dict[str, tuple[frozen_baseline.RankedPath, ...]] = {}
    for value in rows:
        row = _required_object(value, context="diagnostic hybrid query")
        identifier = row.get("id")
        if not isinstance(identifier, str) or identifier in pools:
            raise BaselineRerankError("diagnostic has duplicate or invalid query controls")
        candidates: list[frozen_baseline.RankedPath] = []
        seen: set[str] = set()
        for candidate_value in _required_list(
            row.get("raw_candidates"), context="diagnostic raw candidates"
        ):
            candidate = _required_object(candidate_value, context="diagnostic raw candidate")
            path = candidate.get("path")
            if not isinstance(path, str) or not path or path in seen:
                raise BaselineRerankError("diagnostic raw pool has invalid or duplicate paths")
            if path not in lifecycle_reasons:
                raise BaselineRerankError("diagnostic raw pool lacks a frozen lifecycle path")
            reason = candidate.get("excluded_reason")
            if reason != lifecycle_reasons[path]:
                raise BaselineRerankError("diagnostic raw pool lifecycle classification drifted")
            candidates.append(
                frozen_baseline.RankedPath(
                    path=path,
                    score=_finite_score(candidate.get("score"), context="diagnostic raw score"),
                    excluded_reason=reason if isinstance(reason, str) else None,
                )
            )
            seen.add(path)
        if len(candidates) != _RAW_CANDIDATE_LIMIT:
            raise BaselineRerankError("diagnostic raw pool must contain exactly 30 candidates")
        pools[identifier] = tuple(candidates)
    if set(pools) != {query.identifier for query in queries}:
        raise BaselineRerankError("diagnostic raw pools do not cover current queries")
    return pools


def _ranked_payload(items: Sequence[frozen_baseline.RankedPath]) -> list[dict[str, object]]:
    return [
        {"path": item.path, "score": item.score, "excluded_reason": item.excluded_reason}
        for item in items
    ]


def _validate_output(*, repo: Path, output: Path, protected: Sequence[Path]) -> None:
    resolved_repo = repo.resolve()
    resolved_output = output.resolve()
    if resolved_output == resolved_repo or resolved_repo in resolved_output.parents:
        raise ValueError("output must be outside the frozen repository")
    if output.exists():
        raise ValueError("output must be a fresh path and must not replace a prior receipt")
    for source in protected:
        resolved_source = source.resolve()
        if resolved_output == resolved_source or (
            resolved_source.is_dir() and resolved_output in resolved_source.parents
        ):
            raise ValueError("output must not overwrite or be placed inside a protected input")


def _write_fresh_json(path: Path, value: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / ".nobackup").touch()
    if path.exists():
        raise ValueError(f"refusing to replace existing output: {path}")
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary.write(json.dumps(value, indent=2, sort_keys=True))
        temporary.write("\n")
        staged = Path(temporary.name)
    try:
        os.link(staged, path, follow_symlinks=False)
    finally:
        staged.unlink(missing_ok=True)


def execute_baseline_rerank(
    *,
    repo: Path,
    queries_path: Path,
    baseline_report_path: Path,
    diagnostic_path: Path,
    baseline_index: Path,
    baseline_query_vectors_path: Path,
    reranker: trial_endpoints.OpenAiRerankClient,
    timeout_seconds: float,
) -> BaselineRerankResult:
    """Replay BGE exactly, then rerank each verified raw pool without re-embedding."""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("rerank timeout must be finite and positive")
    protected_hashes = {
        "queries": _sha256_file(queries_path),
        "baseline_report": _sha256_file(baseline_report_path),
        "diagnostic": _sha256_file(diagnostic_path),
        "baseline_index": _sha256_file(baseline_index),
        "baseline_query_vectors": _sha256_file(baseline_query_vectors_path),
    }
    bound = frozen_baseline.verify_baseline_inputs(
        repo=repo, queries_path=queries_path, baseline_report_path=baseline_report_path
    )
    report = _json_object(baseline_report_path, context="baseline report")
    diagnostic = _json_object(diagnostic_path, context="diagnostic")
    vectors_receipt = _json_object(baseline_query_vectors_path, context="query-vector receipt")
    queries, baseline_public_paths = _load_queries(report=report, queries_path=queries_path)
    chunks = frozen_baseline.frozen_chunks(baseline_index)
    inputs = _capture_inputs(bound=bound, baseline_index=baseline_index, chunks=chunks)
    _validate_receipt_inputs(
        diagnostic=diagnostic, vectors_receipt=vectors_receipt, expected=inputs
    )
    query_vectors = frozen_baseline.load_baseline_query_vectors(
        baseline_query_vectors_path, expected_dimensions=_BGE_DIMENSIONS
    )
    if set(query_vectors) != {query.identifier for query in queries}:
        raise BaselineRerankError("query-vector receipt does not cover exactly the current queries")
    lifecycle_reasons = frozen_baseline.frozen_lifecycle_reasons(repo)
    report_paths = _required_paths(
        _required_object(report.get("corpus"), context="baseline report.corpus").get("paths"),
        context="baseline report.corpus.paths",
    )
    if set(lifecycle_reasons) != set(report_paths):
        raise BaselineRerankError("frozen lifecycle graph paths do not match baseline corpus")
    frozen_baseline.replay_baseline_hybrid(
        queries=queries,
        index_path=baseline_index,
        query_vectors=query_vectors,
        diagnostic=diagnostic,
        lifecycle_reasons=lifecycle_reasons,
    )
    pools = _fixed_raw_pools(
        diagnostic=diagnostic, queries=queries, lifecycle_reasons=lifecycle_reasons
    )
    documents = frozen_baseline.frozen_document_text(baseline_index)
    results: list[QueryRerankResult] = []
    raw_pre_metrics: list[retrieval_eval.MetricsResult] = []
    raw_post_metrics: list[retrieval_eval.MetricsResult] = []
    public_pre_metrics: list[retrieval_eval.MetricsResult] = []
    public_post_metrics: list[retrieval_eval.MetricsResult] = []
    rerank_latencies: list[float] = []
    for query in queries:
        raw_before = pools[query.identifier]
        public_before = frozen_baseline.apply_lifecycle_order(
            [(item.path, item.score) for item in raw_before], reasons=lifecycle_reasons
        )
        public_before_paths = [item.path for item in public_before[:_PUBLIC_LIMIT]]
        if public_before_paths != baseline_public_paths[query.identifier]:
            raise BaselineRerankError("public baseline report differs from replayed raw control")
        raw_after, latency_ms = trial_endpoints.rerank_raw_candidates(
            query=query.query,
            candidates=raw_before,
            document_text=documents,
            client=reranker,
        )
        if len(raw_after) != len(raw_before) or {item.path for item in raw_after} != {
            item.path for item in raw_before
        }:
            raise BaselineRerankError("reranker changed the fixed raw candidate pool")
        public_after = frozen_baseline.apply_lifecycle_order(
            [(item.path, item.score) for item in raw_after], reasons=lifecycle_reasons
        )
        raw_pre = retrieval_eval.calculate_metrics(
            [item.path for item in raw_before[:_PUBLIC_LIMIT]], query.relevance
        )
        raw_post = retrieval_eval.calculate_metrics(
            [item.path for item in raw_after[:_PUBLIC_LIMIT]], query.relevance
        )
        public_pre = retrieval_eval.calculate_metrics(public_before_paths, query.relevance)
        public_post = retrieval_eval.calculate_metrics(
            [item.path for item in public_after[:_PUBLIC_LIMIT]], query.relevance
        )
        raw_pre_metrics.append(raw_pre)
        raw_post_metrics.append(raw_post)
        public_pre_metrics.append(public_pre)
        public_post_metrics.append(public_post)
        rerank_latencies.append(latency_ms)
        results.append(
            {
                "id": query.identifier,
                "query": query.query,
                "relevance": query.relevance,
                "raw_pre_rerank": _ranked_payload(raw_before),
                "raw_post_rerank": _ranked_payload(raw_after),
                "public_pre_rerank": _ranked_payload(public_before),
                "public_post_rerank": _ranked_payload(public_after),
                "raw_pre_metrics": raw_pre,
                "raw_post_metrics": raw_post,
                "public_pre_metrics": public_pre,
                "public_post_metrics": public_post,
                "rerank_latency_ms": latency_ms,
            }
        )
    after = frozen_baseline.verify_baseline_inputs(
        repo=repo, queries_path=queries_path, baseline_report_path=baseline_report_path
    )
    after_hashes = {
        "queries": _sha256_file(queries_path),
        "baseline_report": _sha256_file(baseline_report_path),
        "diagnostic": _sha256_file(diagnostic_path),
        "baseline_index": _sha256_file(baseline_index),
        "baseline_query_vectors": _sha256_file(baseline_query_vectors_path),
    }
    if after != bound or after_hashes != protected_hashes:
        raise frozen_baseline.ProvenanceError("a frozen baseline input changed during reranking")
    return {
        "schema_version": _REPORT_SCHEMA_VERSION,
        "status": "measured",
        "baseline": {
            "embedding_model": _required_object(
                _required_object(
                    diagnostic.get("vector_coverage"), context="diagnostic coverage"
                ).get("model"),
                context="diagnostic coverage model",
            ),
            "inputs": asdict(inputs),
            "replay": {"passed": True, "candidate_limit": _RAW_CANDIDATE_LIMIT},
            "sources": {
                "diagnostic": {
                    "path": str(diagnostic_path),
                    "sha256": protected_hashes["diagnostic"],
                },
                "query_vectors": {
                    "path": str(baseline_query_vectors_path),
                    "sha256": protected_hashes["baseline_query_vectors"],
                },
            },
            "query_vectors": {
                "source": "saved immutable BGE query-vector receipt",
                "fresh_embedding_latency_ms": None,
            },
        },
        "reranker": {
            "model": asdict(reranker.model),
            "timeout_seconds": timeout_seconds,
            "candidate_policy": "fixed raw top-30 BGE hybrid pool before lifecycle presentation",
            "document_text_policy": "title: {title}\\ntext: {body}; full frozen FTS body",
            "latency_ms": rerank_latencies,
            "timing_scope": "active-machine single-process rerank observations",
        },
        "mean_raw_pre_metrics": _mean_metrics(raw_pre_metrics),
        "mean_raw_post_metrics": _mean_metrics(raw_post_metrics),
        "mean_public_pre_metrics": _mean_metrics(public_pre_metrics),
        "mean_public_post_metrics": _mean_metrics(public_post_metrics),
        "queries": results,
    }


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--baseline-report", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    parser.add_argument("--baseline-index", type=Path, required=True)
    parser.add_argument("--baseline-query-vectors", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rerank-endpoint", required=True)
    parser.add_argument("--rerank-timeout-seconds", type=float, default=300.0)
    parser.add_argument("--rerank-model-id", required=True)
    parser.add_argument("--rerank-revision", required=True)
    parser.add_argument("--rerank-artifact-sha256", required=True)
    parser.add_argument("--rerank-artifact-format", required=True)
    parser.add_argument("--rerank-preprocessing", required=True)
    parser.add_argument("--rerank-artifact-path", type=Path, required=True)
    parser.add_argument("--runtime-observation", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    try:
        repo = args.repo.resolve()
        queries_path = args.queries.resolve()
        baseline_report = args.baseline_report.resolve()
        diagnostic = args.diagnostic.resolve()
        baseline_index = args.baseline_index.resolve()
        vectors = args.baseline_query_vectors.resolve()
        artifact = args.rerank_artifact_path.resolve()
        runtime_observation = (
            args.runtime_observation.resolve() if args.runtime_observation is not None else None
        )
        protected = (
            queries_path,
            baseline_report,
            diagnostic,
            baseline_index,
            vectors,
            artifact,
            repo / "agent-practice-docs.toml",
            *((runtime_observation,) if runtime_observation is not None else ()),
        )
        output_path = args.output.resolve()
        _validate_output(repo=repo, output=output_path, protected=protected)
        if _sha256_file(artifact) != args.rerank_artifact_sha256:
            raise frozen_baseline.ProvenanceError(
                "reranker artifact bytes do not match its SHA-256"
            )
        if not math.isfinite(args.rerank_timeout_seconds) or args.rerank_timeout_seconds <= 0:
            raise ValueError("--rerank-timeout-seconds must be finite and positive")
        reranker = trial_endpoints.OpenAiRerankClient(
            endpoint=args.rerank_endpoint,
            model=trial_endpoints.ModelIdentity(
                model_id=args.rerank_model_id,
                revision=args.rerank_revision,
                artifact_sha256=args.rerank_artifact_sha256,
                artifact_format=args.rerank_artifact_format,
                dimensions=None,
                preprocessing=args.rerank_preprocessing,
            ),
            transport=trial_endpoints.LoopbackJsonTransport(),
            timeout_seconds=args.rerank_timeout_seconds,
        )
        runtime_snapshot = (
            _json_object_with_sha256(runtime_observation, context="runtime observation")
            if runtime_observation is not None
            else None
        )
        result = execute_baseline_rerank(
            repo=repo,
            queries_path=queries_path,
            baseline_report_path=baseline_report,
            diagnostic_path=diagnostic,
            baseline_index=baseline_index,
            baseline_query_vectors_path=vectors,
            reranker=reranker,
            timeout_seconds=args.rerank_timeout_seconds,
        )
        output: dict[str, object] = dict(result)
        output["artifact_verification"] = {
            "reranker": {"path": str(artifact), "sha256_verified": True}
        }
        if runtime_observation is not None:
            assert runtime_snapshot is not None
            runtime_values, runtime_sha256 = runtime_snapshot
            if _sha256_file(runtime_observation) != runtime_sha256:
                raise frozen_baseline.ProvenanceError(
                    "runtime observation changed during reranking"
                )
            output["runtime_observation"] = {
                "source": "externally supplied active-machine observation",
                "sha256": runtime_sha256,
                "values": runtime_values,
            }
    except (
        OSError,
        retrieval_eval.DatasetValidationError,
        frozen_baseline.TrialError,
        BaselineRerankError,
        ValueError,
    ) as exc:
        _argument_parser().error(str(exc))
    _write_fresh_json(output_path, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
