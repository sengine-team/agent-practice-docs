from __future__ import annotations

import tempfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.index.store.db_baseline import DbBaseline, read_db_baseline
from agent_practice_docs.workflows.maintenance.cleanup_models import (
    CleanupMoveOperation,
    CleanupPlan,
    CleanupReferenceUpdate,
    QueuedDocRetirement,
)
from agent_practice_docs.workflows.maintenance.cleanup_references import collect_reference_counts
from agent_practice_docs.workflows.maintenance.plan_identity import PlanInputs, compute_plan_id

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.type_defs import JsonObject

_SUPERPOWERS_PREFIX = "docs/superpowers/"
_LIFECYCLE_STATUSES = frozenset({"implemented", "retired", "superseded", "abandoned"})
_MOVE_TYPES = frozenset({"move", "misplaced_superpowers_doc"})
_RETIREMENT_TYPES = frozenset({"doc_retirer_required", "lifecycle", "lifecycle_candidate"})


def build_cleanup_plan(
    repo: Path,
    *,
    config: Config | None = None,
    db_path: Path | None = None,
    only: Sequence[str] | None = None,
    types: Sequence[str] | None = None,
) -> CleanupPlan:
    repo_root = repo.resolve()
    cfg = config if config is not None else load_config(repo_root)
    index_db = default_db_path(repo_root, db_path)
    db_baseline = read_db_baseline(index_db)
    only_paths = _normalize_only_paths(only)
    type_filters = tuple(sorted(types or ()))
    docs = discover_doc_paths(repo_root, cfg)

    for doc in docs:
        validate_source_path(repo_root, doc)

    move_candidates = _move_candidates(repo_root, docs, only_paths)
    lifecycle_statuses = _lifecycle_statuses(repo_root, cfg)
    queued_retirements = _queued_doc_retirements(
        lifecycle_statuses,
        only_paths=only_paths,
        type_filters=type_filters,
    )

    replacements: dict[str, str] = {}
    blocking_reasons: list[str] = []
    for source, destination in move_candidates.items():
        if source in lifecycle_statuses:
            continue
        if not _type_enabled(type_filters, _MOVE_TYPES):
            continue
        replacements[source] = destination
        destination_path = validate_destination_path(repo_root, destination)
        if destination_path.exists() or destination_path.is_symlink():
            blocking_reasons.append(f"destination exists: {destination}")

    reference_counts = collect_reference_counts(repo_root, docs, replacements)
    operations = [
        CleanupMoveOperation(
            from_path=source,
            to_path=destination,
            reference_updates=[
                CleanupReferenceUpdate(path=path, replacements=count)
                for path, count in sorted(reference_counts.get(source, {}).items())
            ],
        )
        for source, destination in sorted(replacements.items())
    ]

    write_set_paths = write_set_paths_for(operations, queued_retirements)
    candidate_filters = _candidate_filters_payload(
        only_paths=only_paths,
        type_filters=type_filters,
        candidate_paths=docs,
    )
    plan_id = compute_plan_id(
        PlanInputs(
            repo_root=repo_root,
            config=cfg,
            db_baseline=db_baseline,
            candidate_filters=cast("JsonObject", candidate_filters),
            operations=_identity_operations(operations, queued_retirements),
            destinations=[operation.to_path for operation in operations],
            write_set_paths=write_set_paths,
        )
    )

    return CleanupPlan(
        ok=not blocking_reasons,
        applied=False,
        repo=str(repo_root),
        plan_id=plan_id,
        proposed_operations=operations,
        queued_doc_retirements=queued_retirements,
        blocking_reasons=blocking_reasons,
        candidate_filters=candidate_filters,
        db_baseline=_db_baseline_payload(db_baseline),
    )


def default_db_path(repo_root: Path, db_path: Path | None) -> Path:
    if db_path is None:
        rel_path = ".agent-practice-docs/index.db"
    elif db_path.is_absolute():
        try:
            rel_path = db_path.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"db_path escapes repo root: {db_path}") from exc
    else:
        rel_path = validate_repo_relative_path(db_path)

    rel = PurePosixPath(rel_path)
    agent_practice_docs_root = PurePosixPath(".agent-practice-docs")
    if rel == agent_practice_docs_root or not rel.is_relative_to(agent_practice_docs_root):
        raise PathSafetyError(f"db_path must be under .agent-practice-docs: {db_path}")
    validate_destination_path(repo_root, rel_path)
    return repo_root / rel_path


def discover_doc_paths(repo_root: Path, cfg: Config) -> tuple[str, ...]:
    return tuple(
        path.as_posix()
        for path in discover_docs(
            repo_root,
            cfg.doc_scope(),
            cfg.mode,
            include_untracked=cfg.index_untracked,
        )
    )


def _normalize_only_paths(only: Sequence[str] | None) -> tuple[str, ...]:
    return tuple(sorted(validate_repo_relative_path(path) for path in (only or ())))


def _move_candidates(
    repo_root: Path,
    docs: Sequence[str],
    only_paths: Sequence[str],
) -> dict[str, str]:
    only_set = set(only_paths)
    candidates: dict[str, str] = {}
    for source in docs:
        destination = _cleanup_destination(source)
        if destination is None:
            continue
        if only_set and source not in only_set and destination not in only_set:
            continue
        validate_source_path(repo_root, source)
        validate_destination_path(repo_root, destination)
        candidates[source] = destination
    return candidates


def _cleanup_destination(path: str) -> str | None:
    if not path.startswith(_SUPERPOWERS_PREFIX):
        return None
    suffix = path.removeprefix(_SUPERPOWERS_PREFIX)
    while suffix.startswith("superpowers/"):
        suffix = suffix.removeprefix("superpowers/")
    return f"docs/{suffix}" if suffix else None


def _lifecycle_statuses(repo_root: Path, cfg: Config) -> dict[str, str]:
    with tempfile.TemporaryDirectory(prefix="agent-practice-docs-cleanup-plan-") as tmp:
        index = build_index(repo_root, cfg, Path(tmp) / "index.db", semantic=False)
        try:
            out: dict[str, str] = {}
            for path, node in index.graph.nodes.items():
                if node.status is not None and node.status.value in _LIFECYCLE_STATUSES:
                    out[path] = node.status.value
            return out
        finally:
            index.close()


def _queued_doc_retirements(
    lifecycle_statuses: Mapping[str, str],
    *,
    only_paths: Sequence[str],
    type_filters: Sequence[str],
) -> list[QueuedDocRetirement]:
    if not _type_enabled(type_filters, _RETIREMENT_TYPES):
        return []
    only_set = set(only_paths)
    return [
        QueuedDocRetirement(
            path=path,
            reason=f"{status} lifecycle candidate",
        )
        for path, status in sorted(lifecycle_statuses.items())
        if not only_set or path in only_set
    ]


def _type_enabled(type_filters: Sequence[str], accepted: frozenset[str]) -> bool:
    if not type_filters:
        return True
    return any(item in accepted for item in type_filters)


def _identity_operations(
    operations: Sequence[CleanupMoveOperation],
    queued_retirements: Sequence[QueuedDocRetirement],
) -> list[JsonObject]:
    return [
        *[operation.plan_payload() for operation in operations],
        *[
            {
                "type": "doc_retirer_required",
                "path": retirement.path,
                "reason": retirement.reason,
                "recommended_tool": retirement.recommended_tool,
            }
            for retirement in queued_retirements
        ],
    ]


def write_set_paths_for(
    operations: Sequence[CleanupMoveOperation],
    queued_retirements: Sequence[QueuedDocRetirement] = (),
) -> tuple[str, ...]:
    paths: set[str] = set()
    for operation in operations:
        paths.add(operation.from_path)
        paths.add(operation.to_path)
        for update in operation.reference_updates:
            paths.add(update.path)
    for retirement in queued_retirements:
        paths.add(retirement.path)
    return tuple(sorted(paths))


def _candidate_filters_payload(
    *,
    only_paths: Sequence[str],
    type_filters: Sequence[str],
    candidate_paths: Sequence[str],
) -> dict[str, object]:
    return {
        "only": list(only_paths),
        "types": list(type_filters),
        "candidate_paths": list(candidate_paths),
        "cleanup_roots": [_SUPERPOWERS_PREFIX.rstrip("/")],
    }


def _db_baseline_payload(db_baseline: DbBaseline) -> dict[str, object]:
    return {
        "available": db_baseline.available,
        "db_path": db_baseline.db_path,
        "db_identity": db_baseline.db_identity,
        "doc_paths": list(db_baseline.doc_paths),
        "reason": db_baseline.reason,
    }
