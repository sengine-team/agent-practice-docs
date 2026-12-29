"""Run a provenance-preserving lexical and hybrid retrieval evaluation.

The runner keeps every index in a caller-designated scratch directory.  It
never opens a repository's live ``.agent-practice-docs`` database.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.index.indexer import Index, build_index
from agent_practice_docs.index.store.vectors import is_sqlite_connection
from agent_practice_docs.retrieval.search import SearchOptions, search_docs_with_report
from agent_practice_docs.semantic.embedding.embed import semantic_search_configuration
from scripts.benchmarks.retrieval_dataset import (
    DatasetValidationError,
    build_dataset_manifest,
    ensure_dataset_unchanged,
    load_queries,
    read_dataset_bytes,
)
from scripts.benchmarks.retrieval_manifest import (
    build_configuration_manifest,
    build_corpus_manifest,
    ensure_configuration_unchanged,
    ensure_corpus_unchanged,
)
from scripts.benchmarks.retrieval_metrics import (
    RETRIEVAL_LIMIT,
    calculate_metrics,
    deduplicated_paths,
    mean_metrics,
)
from scripts.benchmarks.retrieval_paths import (
    create_output_parent,
    discover_document_paths,
    prepare_mode_directory,
    prepare_work_directory,
    validate_output_destination,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.index.store.backend import RetrievalReport
    from scripts.benchmarks.retrieval_dataset import DatasetManifest, EvalQuery
    from scripts.benchmarks.retrieval_manifest import ConfigurationManifest, CorpusManifest
    from scripts.benchmarks.retrieval_metrics import MetricsResult


class HybridConfigurationError(RuntimeError):
    """Raised when hybrid evaluation could start a private semantic runtime."""


class HybridComparisonError(RuntimeError):
    """Raised when hybrid retrieval did not contribute to a comparison."""


class RetrievalResult(TypedDict):
    backend: str
    degraded: bool
    degraded_reason: str | None


class QueryResult(TypedDict):
    id: str
    query: str
    relevance: dict[str, int]
    source_ref: str
    judgment: str
    ranked_paths: list[str]
    retrieval: RetrievalResult
    latency_ms: float
    metrics: MetricsResult


class ModeResult(TypedDict):
    build_seconds: float
    mean_metrics: MetricsResult
    queries: list[QueryResult]


class EvaluationReport(TypedDict):
    schema_version: int
    provisional: bool
    dataset: DatasetManifest
    configuration: ConfigurationManifest
    corpus: CorpusManifest
    modes: dict[str, ModeResult]


def _validate_hybrid_configuration() -> None:
    configuration = semantic_search_configuration()
    if configuration["semantic_mode"] != "daemon" or not configuration["semantic_connect_only"]:
        raise HybridConfigurationError(
            "hybrid evaluation requires a caller-managed shared semantic daemon: set "
            "AGENT_PRACTICE_DOCS_SEMANTIC_MODE=daemon and AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1"
        )


def ensure_healthy_hybrid_report(report: RetrievalReport) -> None:
    """Reject a comparison whenever semantic retrieval did not contribute."""
    if report.backend != "hybrid" or report.degraded:
        reason = report.degraded_reason or "hybrid retrieval was unavailable"
        raise HybridComparisonError(f"hybrid retrieval degraded: {reason}")


def _close_index(index: Index) -> None:
    connection = getattr(index.backend, "con", None)
    if is_sqlite_connection(connection):
        connection.close()


def _evaluate_mode(
    *,
    mode: str,
    repo: Path,
    config: Config,
    queries: Sequence[EvalQuery],
    work_dir: Path,
) -> ModeResult:
    if mode == "hybrid":
        _validate_hybrid_configuration()
    mode_dir = prepare_mode_directory(repo=repo, work_dir=work_dir, mode=mode)
    started = time.perf_counter()
    index = build_index(
        repo,
        config,
        mode_dir / "index.sqlite",
        semantic=mode == "hybrid",
        cache=False,
    )
    build_seconds = time.perf_counter() - started
    query_results: list[QueryResult] = []
    try:
        for query in queries:
            query_started = time.perf_counter()
            hits, report = search_docs_with_report(
                index, query.query, SearchOptions(limit=RETRIEVAL_LIMIT)
            )
            if mode == "hybrid":
                ensure_healthy_hybrid_report(report)
            ranked_paths = deduplicated_paths([hit.path for hit in hits])
            metrics = calculate_metrics(ranked_paths, query.relevance)
            query_results.append(
                {
                    "id": query.identifier,
                    "query": query.query,
                    "relevance": query.relevance,
                    "source_ref": query.source_ref,
                    "judgment": query.judgment,
                    "ranked_paths": ranked_paths,
                    "retrieval": {
                        "backend": report.backend,
                        "degraded": report.degraded,
                        "degraded_reason": report.degraded_reason,
                    },
                    "latency_ms": (time.perf_counter() - query_started) * 1000,
                    "metrics": metrics,
                }
            )
    finally:
        _close_index(index)
    return {
        "build_seconds": build_seconds,
        "mean_metrics": mean_metrics([result["metrics"] for result in query_results]),
        "queries": query_results,
    }


def run_evaluation(
    *,
    repo: Path,
    queries_path: Path,
    work_dir: Path,
    modes: str,
    allow_draft: bool,
) -> EvaluationReport:
    """Evaluate one repository without reading or writing its live search index."""
    resolved_repo = repo.resolve()
    if not resolved_repo.is_dir():
        raise ValueError(f"--repo must be an existing directory: {repo}")
    config = load_config(resolved_repo)
    resolved_queries_path = queries_path.resolve()
    document_paths = discover_document_paths(resolved_repo, config)
    dataset_bytes = read_dataset_bytes(resolved_queries_path)
    queries = load_queries(
        resolved_queries_path, corpus_paths=set(document_paths), dataset_bytes=dataset_bytes
    )
    if any(query.is_draft for query in queries) and not allow_draft:
        raise DatasetValidationError(
            "evaluation labels are draft; pass --allow-draft to produce a provisional report"
        )
    prepared_work_dir = prepare_work_directory(resolved_repo, work_dir)
    corpus_before = build_corpus_manifest(resolved_repo, document_paths)
    dataset_before = build_dataset_manifest(resolved_queries_path, queries, dataset_bytes)
    configuration_before = build_configuration_manifest(resolved_repo)
    selected_modes = ("lexical", "hybrid") if modes == "both" else (modes,)
    mode_results = {
        mode: _evaluate_mode(
            mode=mode,
            repo=resolved_repo,
            config=config,
            queries=queries,
            work_dir=prepared_work_dir,
        )
        for mode in selected_modes
    }
    document_paths_after = discover_document_paths(resolved_repo, config)
    corpus_after = build_corpus_manifest(resolved_repo, document_paths_after)
    ensure_corpus_unchanged(corpus_before, corpus_after)
    ensure_dataset_unchanged(dataset_before, read_dataset_bytes(resolved_queries_path))
    ensure_configuration_unchanged(
        configuration_before, build_configuration_manifest(resolved_repo)
    )
    return {
        "schema_version": 1,
        "provisional": any(query.is_draft for query in queries),
        "dataset": dataset_before,
        "configuration": configuration_before,
        "corpus": corpus_before,
        "modes": mode_results,
    }


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="repository to index")
    parser.add_argument("--queries", type=Path, required=True, help="JSONL relevance judgments")
    parser.add_argument("--output", type=Path, required=True, help="report JSON destination")
    parser.add_argument(
        "--work-dir",
        type=Path,
        required=True,
        help="isolated scratch directory for benchmark index databases",
    )
    parser.add_argument(
        "--modes",
        choices=("lexical", "hybrid", "both"),
        default="both",
        help="retrieval mode or comparison to run (default: both)",
    )
    parser.add_argument(
        "--allow-draft",
        action="store_true",
        help="allow draft labels and mark the output provisional",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    try:
        resolved_repo = args.repo.resolve()
        if not resolved_repo.is_dir():
            raise ValueError(f"--repo must be an existing directory: {args.repo}")
        validate_output_destination(
            output=args.output,
            repo=resolved_repo,
            queries_path=args.queries,
        )
        report = run_evaluation(
            repo=resolved_repo,
            queries_path=args.queries,
            work_dir=args.work_dir,
            modes=args.modes,
            allow_draft=args.allow_draft,
        )
    except (
        DatasetValidationError,
        HybridComparisonError,
        HybridConfigurationError,
        ValueError,
    ) as exc:
        _argument_parser().error(str(exc))
    create_output_parent(args.output)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
