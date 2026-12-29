"""Rerank the verified BGE baseline's fixed raw candidate pools.

This experiment sidecar never re-embeds the frozen corpus or queries.  It
first proves the saved BGE vectors still reproduce the captured raw and public
controls, then sends only each fixed raw top-30 pool to a declared loopback
rerank endpoint.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from scripts.benchmarks.models import trial_endpoints
from scripts.benchmarks.models.runtime_observation import RuntimeObservation
from scripts.benchmarks.rerank.baseline_fields import BaselineRerankError
from scripts.benchmarks.rerank.baseline_replay import (
    PUBLIC_LIMIT,
    RAW_CANDIDATE_LIMIT,
    Replay,
    covered_model,
    replay_baseline,
)
from scripts.benchmarks.retrieval import dataset, frozen_baseline, frozen_index
from scripts.benchmarks.retrieval.baseline_files import add_baseline_arguments, baseline_files
from scripts.benchmarks.retrieval.metrics import calculate_metrics, mean_metrics
from scripts.benchmarks.retrieval.receipts import (
    file_sha256,
    validate_fresh_output,
    write_fresh_json,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from scripts.benchmarks.retrieval.baseline_files import BaselineFiles
    from scripts.benchmarks.retrieval.metrics import MetricsResult


_REPORT_SCHEMA_VERSION = 1


class QueryRerankResult(TypedDict):
    id: str
    query: str
    relevance: dict[str, int]
    raw_pre_rerank: list[dict[str, object]]
    raw_post_rerank: list[dict[str, object]]
    public_pre_rerank: list[dict[str, object]]
    public_post_rerank: list[dict[str, object]]
    raw_pre_metrics: MetricsResult
    raw_post_metrics: MetricsResult
    public_pre_metrics: MetricsResult
    public_post_metrics: MetricsResult
    rerank_latency_ms: float


class BaselineRerankResult(TypedDict):
    schema_version: int
    status: str
    baseline: dict[str, object]
    reranker: dict[str, object]
    mean_raw_pre_metrics: MetricsResult
    mean_raw_post_metrics: MetricsResult
    mean_public_pre_metrics: MetricsResult
    mean_public_post_metrics: MetricsResult
    queries: list[QueryRerankResult]


def _top_metrics(
    ranked: Sequence[frozen_baseline.RankedPath], query: dataset.EvalQuery
) -> MetricsResult:
    return calculate_metrics([item.path for item in ranked[:PUBLIC_LIMIT]], query.relevance)


def _rerank_query(
    query: dataset.EvalQuery,
    replay: Replay,
    *,
    documents: Mapping[str, str],
    reranker: trial_endpoints.OpenAiRerankClient,
) -> QueryRerankResult:
    raw_before = replay.pools[query.identifier]
    reasons = replay.lifecycle_reasons
    public_before = frozen_baseline.apply_lifecycle_order(
        [(item.path, item.score) for item in raw_before], reasons=reasons
    )
    public_before_paths = [item.path for item in public_before[:PUBLIC_LIMIT]]
    if public_before_paths != replay.public_paths[query.identifier]:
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
        [(item.path, item.score) for item in raw_after], reasons=reasons
    )
    return {
        "id": query.identifier,
        "query": query.query,
        "relevance": query.relevance,
        "raw_pre_rerank": frozen_baseline.ranked_payload(raw_before),
        "raw_post_rerank": frozen_baseline.ranked_payload(raw_after),
        "public_pre_rerank": frozen_baseline.ranked_payload(public_before),
        "public_post_rerank": frozen_baseline.ranked_payload(public_after),
        "raw_pre_metrics": _top_metrics(raw_before, query),
        "raw_post_metrics": _top_metrics(raw_after, query),
        "public_pre_metrics": _top_metrics(public_before, query),
        "public_post_metrics": _top_metrics(public_after, query),
        "rerank_latency_ms": latency_ms,
    }


def execute_baseline_rerank(
    files: BaselineFiles,
    *,
    reranker: trial_endpoints.OpenAiRerankClient,
    timeout_seconds: float,
) -> BaselineRerankResult:
    """Replay BGE exactly, then rerank each verified raw pool without re-embedding."""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("rerank timeout must be finite and positive")
    protected_hashes = files.hashes()
    bound = files.verify()
    replay = replay_baseline(files, bound)
    documents = frozen_index.frozen_document_text(files.index)
    results = [
        _rerank_query(query, replay, documents=documents, reranker=reranker)
        for query in replay.queries
    ]
    after = files.verify()
    if after != bound or files.hashes() != protected_hashes:
        raise frozen_baseline.ProvenanceError("a frozen baseline input changed during reranking")
    return {
        "schema_version": _REPORT_SCHEMA_VERSION,
        "status": "measured",
        "baseline": {
            "embedding_model": covered_model(replay.diagnostic),
            "inputs": asdict(replay.inputs),
            "replay": {"passed": True, "candidate_limit": RAW_CANDIDATE_LIMIT},
            "sources": {
                "diagnostic": {
                    "path": str(files.diagnostic),
                    "sha256": protected_hashes["diagnostic"],
                },
                "query_vectors": {
                    "path": str(files.query_vectors),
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
            "latency_ms": [row["rerank_latency_ms"] for row in results],
            "timing_scope": "active-machine single-process rerank observations",
        },
        "mean_raw_pre_metrics": mean_metrics([row["raw_pre_metrics"] for row in results]),
        "mean_raw_post_metrics": mean_metrics([row["raw_post_metrics"] for row in results]),
        "mean_public_pre_metrics": mean_metrics([row["public_pre_metrics"] for row in results]),
        "mean_public_post_metrics": mean_metrics([row["public_post_metrics"] for row in results]),
        "queries": results,
    }


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    add_baseline_arguments(parser)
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


def _reranker(args: argparse.Namespace, artifact: Path) -> trial_endpoints.OpenAiRerankClient:
    """Verify the declared artifact bytes and build the loopback client."""
    if file_sha256(artifact) != args.rerank_artifact_sha256:
        raise frozen_baseline.ProvenanceError("reranker artifact bytes do not match its SHA-256")
    if not math.isfinite(args.rerank_timeout_seconds) or args.rerank_timeout_seconds <= 0:
        raise ValueError("--rerank-timeout-seconds must be finite and positive")
    return trial_endpoints.OpenAiRerankClient(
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


def _report(args: argparse.Namespace) -> tuple[Path, dict[str, object]]:
    files = baseline_files(args)
    artifact = args.rerank_artifact_path.resolve()
    observation = RuntimeObservation.resolved(args.runtime_observation)
    output_path = args.output.resolve()
    validate_fresh_output(
        repo=files.repo,
        output=output_path,
        protected=(*files.protected(), artifact, *observation.protected()),
        error=ValueError,
    )
    reranker = _reranker(args, artifact)
    observation.snapshot()
    result = execute_baseline_rerank(
        files, reranker=reranker, timeout_seconds=args.rerank_timeout_seconds
    )
    output: dict[str, object] = dict(result)
    output["artifact_verification"] = {"reranker": {"path": str(artifact), "sha256_verified": True}}
    observation.attach(output, during="reranking")
    return output_path, output


def main(argv: Sequence[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    try:
        output_path, output = _report(args)
    except (
        OSError,
        dataset.DatasetValidationError,
        frozen_baseline.TrialError,
        BaselineRerankError,
        ValueError,
    ) as exc:
        _argument_parser().error(str(exc))
    write_fresh_json(output_path, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
