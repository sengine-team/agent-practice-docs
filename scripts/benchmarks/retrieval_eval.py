"""Run a provenance-preserving lexical and hybrid retrieval evaluation.

The runner keeps every index in a caller-designated scratch directory.  It
never opens a repository's live ``.agent-practice-docs`` database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.discover import classify_doc_candidate, discover_docs
from agent_practice_docs.index.indexer import Index, build_index
from agent_practice_docs.index.store.backend import RetrievalReport
from agent_practice_docs.retrieval.search import search_docs_with_report
from agent_practice_docs.semantic.embedding.embed import semantic_search_configuration

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


MAX_GRADE = 3
RETRIEVAL_LIMIT = 10
_REQUIRED_ROW_KEYS = frozenset({"id", "query", "relevance", "source_ref", "judgment"})
_SQLITE_AUXILIARY_SUFFIXES = ("", "-journal", "-shm", "-wal")


class DatasetValidationError(ValueError):
    """Raised when an evaluation JSONL dataset cannot be used safely."""


class HybridConfigurationError(RuntimeError):
    """Raised when hybrid evaluation could start a private semantic runtime."""


class HybridComparisonError(RuntimeError):
    """Raised when hybrid retrieval did not contribute to a comparison."""


@dataclass(frozen=True)
class EvalQuery:
    """A validated relevance judgment for one query."""

    identifier: str
    query: str
    relevance: dict[str, int]
    source_ref: str
    judgment: str

    @property
    def is_draft(self) -> bool:
        return "draft" in self.judgment.casefold()


@dataclass(frozen=True)
class _JsonObject:
    pairs: tuple[tuple[str, object], ...]


MetricsResult = TypedDict(
    "MetricsResult",
    {"recall@1": float, "recall@5": float, "recall@10": float, "ndcg@10": float},
)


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


class CorpusManifest(TypedDict):
    repo: str
    git_head: str | None
    git_dirty: bool | None
    content_sha256: str
    document_count: int
    paths: list[str]


class DatasetManifest(TypedDict):
    path: str
    sha256: str
    query_count: int
    has_draft_judgments: bool


class ConfigurationManifest(TypedDict):
    path: str
    sha256: str


class EvaluationReport(TypedDict):
    schema_version: int
    provisional: bool
    dataset: DatasetManifest
    configuration: ConfigurationManifest
    corpus: CorpusManifest
    modes: dict[str, ModeResult]


def _json_object_without_duplicate_keys(pairs: list[tuple[str, object]]) -> _JsonObject:
    seen: set[str] = set()
    for key, _value in pairs:
        if key in seen:
            raise DatasetValidationError(f"duplicate JSON key {key!r}")
        seen.add(key)
    return _JsonObject(tuple(pairs))


def _require_nonempty_string(value: object, *, field: str, location: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DatasetValidationError(f"{location}: {field} must be a non-empty string")
    return value


def _string_keyed_object(value: object, *, location: str, field: str) -> dict[str, object]:
    if not isinstance(value, _JsonObject):
        raise DatasetValidationError(f"{location}: {field} must be a JSON object")
    normalized: dict[str, object] = {}
    for key, item in value.pairs:
        normalized[key] = item
    return normalized


def _validated_relevance(value: object, *, location: str) -> dict[str, int]:
    raw_relevance = _string_keyed_object(value, location=location, field="relevance")
    if not raw_relevance:
        raise DatasetValidationError(f"{location}: relevance must be a non-empty object")

    relevance: dict[str, int] = {}
    for path, grade in raw_relevance.items():
        if not path:
            raise DatasetValidationError(f"{location}: relevance paths must be non-empty strings")
        if type(grade) is not int or not 0 <= grade <= MAX_GRADE:
            raise DatasetValidationError(
                f"{location}: relevance grade for {path!r} must be an integer from 0 to {MAX_GRADE}"
            )
        relevance[path] = grade
    if not any(grade > 0 for grade in relevance.values()):
        raise DatasetValidationError(
            f"{location}: relevance must contain at least one positive grade"
        )
    return relevance


def _read_dataset_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DatasetValidationError(f"cannot read evaluation dataset {path}: {exc}") from exc


def load_queries(
    path: Path, *, corpus_paths: set[str], dataset_bytes: bytes | None = None
) -> list[EvalQuery]:
    """Load JSONL judgments and require every labeled path in the indexed corpus."""
    queries: list[EvalQuery] = []
    identifiers: set[str] = set()
    normalized_queries: set[str] = set()
    try:
        lines = (
            (dataset_bytes if dataset_bytes is not None else _read_dataset_bytes(path))
            .decode("utf-8")
            .splitlines()
        )
    except UnicodeDecodeError as exc:
        raise DatasetValidationError(f"cannot decode evaluation dataset {path} as UTF-8") from exc

    for line_number, raw_line in enumerate(lines, start=1):
        if not raw_line.strip():
            continue
        location = f"{path}:{line_number}"
        try:
            decoded: object = json.loads(
                raw_line, object_pairs_hook=_json_object_without_duplicate_keys
            )
        except json.JSONDecodeError as exc:
            raise DatasetValidationError(f"{location}: invalid JSON: {exc.msg}") from exc
        row = _string_keyed_object(decoded, location=location, field="row")
        if frozenset(row) != _REQUIRED_ROW_KEYS:
            missing = sorted(_REQUIRED_ROW_KEYS - frozenset(row))
            extra = sorted(frozenset(row) - _REQUIRED_ROW_KEYS)
            raise DatasetValidationError(
                f"{location}: expected keys {_REQUIRED_ROW_KEYS}; missing={missing}, extra={extra}"
            )

        identifier = _require_nonempty_string(row["id"], field="id", location=location)
        if identifier in identifiers:
            raise DatasetValidationError(f"{location}: duplicate query id {identifier!r}")
        identifiers.add(identifier)
        query = _require_nonempty_string(row["query"], field="query", location=location)
        normalized_query = " ".join(query.split())
        if normalized_query in normalized_queries:
            raise DatasetValidationError(f"{location}: duplicate query text {query!r}")
        normalized_queries.add(normalized_query)
        relevance = _validated_relevance(row["relevance"], location=location)
        unknown_paths = sorted(set(relevance) - corpus_paths)
        if unknown_paths:
            raise DatasetValidationError(
                f"{location}: relevance labels are outside the indexed corpus: {unknown_paths}"
            )
        queries.append(
            EvalQuery(
                identifier=identifier,
                query=query,
                relevance=relevance,
                source_ref=_require_nonempty_string(
                    row["source_ref"], field="source_ref", location=location
                ),
                judgment=_require_nonempty_string(
                    row["judgment"], field="judgment", location=location
                ),
            )
        )
    if not queries:
        raise DatasetValidationError(f"{path}: evaluation dataset contains no rows")
    return queries


def _deduplicated_paths(paths: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    unique_paths: list[str] = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            unique_paths.append(path)
    return unique_paths


def calculate_metrics(ranked_paths: Sequence[str], relevance: Mapping[str, int]) -> MetricsResult:
    """Return recall and graded nDCG after discarding duplicate result paths."""
    unique_paths = _deduplicated_paths(ranked_paths)
    relevant_paths = {path for path, grade in relevance.items() if grade > 0}
    if not relevant_paths:
        raise ValueError("relevance must contain at least one positive grade")

    def recall_at(limit: int) -> float:
        retrieved = set(unique_paths[:limit])
        return len(relevant_paths & retrieved) / len(relevant_paths)

    dcg = sum(
        ((2 ** relevance.get(path, 0) - 1) / _discount(position))
        for position, path in enumerate(unique_paths[:RETRIEVAL_LIMIT], start=1)
    )
    ideal_grades = sorted(relevance.values(), reverse=True)[:RETRIEVAL_LIMIT]
    ideal_dcg = sum(
        ((2**grade - 1) / _discount(position))
        for position, grade in enumerate(ideal_grades, start=1)
    )
    return {
        "recall@1": recall_at(1),
        "recall@5": recall_at(5),
        "recall@10": recall_at(RETRIEVAL_LIMIT),
        "ndcg@10": dcg / ideal_dcg if ideal_dcg else 0.0,
    }


def _discount(position: int) -> float:
    from math import log2

    return log2(position + 1)


def _mean_metrics(rows: Sequence[MetricsResult]) -> MetricsResult:
    if not rows:
        raise ValueError("cannot calculate metrics for zero queries")
    return {
        "recall@1": sum(row["recall@1"] for row in rows) / len(rows),
        "recall@5": sum(row["recall@5"] for row in rows) / len(rows),
        "recall@10": sum(row["recall@10"] for row in rows) / len(rows),
        "ndcg@10": sum(row["ndcg@10"] for row in rows) / len(rows),
    }


def _git_value(repo: Path, *args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def build_corpus_manifest(repo: Path, document_paths: Sequence[str]) -> CorpusManifest:
    """Fingerprint the documents actually selected by the loaded agent-practice-docs config."""
    digest = hashlib.sha256()
    for relative_path in document_paths:
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update((repo / relative_path).read_bytes())
        digest.update(b"\0")
    dirty = _git_value(repo, "status", "--porcelain", "--untracked-files=all")
    return {
        "repo": str(repo),
        "git_head": _git_value(repo, "rev-parse", "HEAD"),
        "git_dirty": None if dirty is None else bool(dirty),
        "content_sha256": digest.hexdigest(),
        "document_count": len(document_paths),
        "paths": list(document_paths),
    }


def ensure_corpus_unchanged(before: CorpusManifest, after: CorpusManifest) -> None:
    """Fail rather than attach rankings to a corpus that changed during the run."""
    if before != after:
        raise RuntimeError("corpus changed during evaluation; discard the partial comparison")


def build_dataset_manifest(
    path: Path, queries: Sequence[EvalQuery], dataset_bytes: bytes
) -> DatasetManifest:
    return {
        "path": str(path),
        "sha256": hashlib.sha256(dataset_bytes).hexdigest(),
        "query_count": len(queries),
        "has_draft_judgments": any(query.is_draft for query in queries),
    }


def ensure_dataset_unchanged(before: DatasetManifest, dataset_bytes: bytes) -> None:
    if before["sha256"] != hashlib.sha256(dataset_bytes).hexdigest():
        raise RuntimeError(
            "evaluation dataset changed during evaluation; discard the partial comparison"
        )


def build_configuration_manifest(repo: Path) -> ConfigurationManifest:
    config_path = repo / "agent-practice-docs.toml"
    source = config_path.read_bytes() if config_path.exists() else b""
    return {"path": str(config_path), "sha256": hashlib.sha256(source).hexdigest()}


def ensure_configuration_unchanged(
    before: ConfigurationManifest, after: ConfigurationManifest
) -> None:
    if before != after:
        raise RuntimeError(
            "agent-practice-docs configuration changed during evaluation; discard the partial comparison"
        )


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


def _prepare_directory(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / ".nobackup").touch()
    return path


def _create_output_parent(path: Path) -> None:
    """Create only missing report directories and exclude those generated directories from backup."""
    missing: list[Path] = []
    parent = path.parent
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    for directory in reversed(missing):
        directory.mkdir()
        (directory / ".nobackup").touch()


def _prepare_work_directory(repo: Path, work_dir: Path) -> Path:
    resolved_work_dir = work_dir.resolve()
    live_index_dir = (repo / ".agent-practice-docs").resolve()
    if resolved_work_dir == repo:
        raise ValueError("--work-dir must be a dedicated scratch directory, not --repo")
    if resolved_work_dir == live_index_dir or live_index_dir in resolved_work_dir.parents:
        raise ValueError(
            "--work-dir must be outside the repository's live .agent-practice-docs directory"
        )
    return _prepare_directory(resolved_work_dir)


def _prepare_mode_directory(*, repo: Path, work_dir: Path, mode: str) -> Path:
    """Prepare a mode directory only after rejecting paths that could reach the live index."""
    mode_dir = work_dir / mode
    if mode_dir.is_symlink():
        raise ValueError(f"benchmark mode directory must not be a symlink: {mode_dir}")
    live_index_dir = (repo / ".agent-practice-docs").resolve()
    index_path = mode_dir / "index.sqlite"
    database_paths = (index_path, index_path.with_name(index_path.name + ".build-lock.sqlite"))
    for database_path in database_paths:
        for suffix in _SQLITE_AUXILIARY_SUFFIXES:
            candidate = Path(f"{database_path}{suffix}")
            if candidate.is_symlink():
                raise ValueError(f"benchmark database path must not be a symlink: {candidate}")
            if candidate.exists() and candidate.stat().st_nlink > 1:
                raise ValueError(f"benchmark database path must be exclusively owned: {candidate}")
            resolved_candidate = candidate.resolve()
            if resolved_candidate == live_index_dir or live_index_dir in resolved_candidate.parents:
                raise ValueError(
                    "benchmark database path must be outside the repository's live .agent-practice-docs directory"
                )
    return _prepare_directory(mode_dir)


def _close_index(index: Index) -> None:
    connection = getattr(index.backend, "con", None)
    if isinstance(connection, sqlite3.Connection):
        connection.close()


def _discover_document_paths(repo: Path, config: Config) -> list[str]:
    return [
        path.as_posix()
        for path in discover_docs(
            repo,
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        )
    ]


def _would_be_discovered_document(*, destination: Path, repo: Path, config: Config) -> bool:
    try:
        relative_destination = destination.relative_to(repo)
    except ValueError:
        return False
    classification = classify_doc_candidate(
        repo,
        relative_destination,
        roots=config.roots,
        include=config.include,
        exclude=config.exclude,
        check_ignore_marker=False,
    )
    return classification.in_scope


def validate_output_destination(*, output: Path, repo: Path, queries_path: Path) -> None:
    """Reject output locations that could overwrite benchmark inputs or a live index."""
    destination = output.resolve()
    resolved_queries = queries_path.resolve()
    live_index_dir = (repo / ".agent-practice-docs").resolve()
    config_path = (repo / "agent-practice-docs.toml").resolve()
    if destination == resolved_queries:
        raise ValueError("--output must not overwrite --queries")
    if destination == config_path:
        raise ValueError("--output must not overwrite agent-practice-docs.toml")
    if destination == live_index_dir or live_index_dir in destination.parents:
        raise ValueError(
            "--output must be outside the repository's live .agent-practice-docs directory"
        )
    if destination.exists() and destination.is_dir():
        raise ValueError("--output must name a report file, not a directory")
    if destination.exists() and destination.stat().st_nlink > 1:
        raise ValueError("--output must be an exclusively owned report file")
    config = load_config(repo)
    if _would_be_discovered_document(destination=destination, repo=repo, config=config):
        raise ValueError("--output must not create an indexed corpus document")
    protected_documents = {
        (repo / path).resolve() for path in _discover_document_paths(repo, config)
    }
    if destination in protected_documents:
        raise ValueError("--output must not overwrite an indexed corpus document")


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
    mode_dir = _prepare_mode_directory(repo=repo, work_dir=work_dir, mode=mode)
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
            hits, report = search_docs_with_report(index, query.query, limit=RETRIEVAL_LIMIT)
            if mode == "hybrid":
                ensure_healthy_hybrid_report(report)
            ranked_paths = _deduplicated_paths([hit.path for hit in hits])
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
        "mean_metrics": _mean_metrics([result["metrics"] for result in query_results]),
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
    document_paths = _discover_document_paths(resolved_repo, config)
    dataset_bytes = _read_dataset_bytes(resolved_queries_path)
    queries = load_queries(
        resolved_queries_path, corpus_paths=set(document_paths), dataset_bytes=dataset_bytes
    )
    if any(query.is_draft for query in queries) and not allow_draft:
        raise DatasetValidationError(
            "evaluation labels are draft; pass --allow-draft to produce a provisional report"
        )
    prepared_work_dir = _prepare_work_directory(resolved_repo, work_dir)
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
    document_paths_after = _discover_document_paths(resolved_repo, config)
    corpus_after = build_corpus_manifest(resolved_repo, document_paths_after)
    ensure_corpus_unchanged(corpus_before, corpus_after)
    ensure_dataset_unchanged(dataset_before, _read_dataset_bytes(resolved_queries_path))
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
    _create_output_parent(args.output)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
