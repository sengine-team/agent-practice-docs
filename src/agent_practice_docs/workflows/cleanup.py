from __future__ import annotations

import json
import os
import posixpath
import subprocess
import tempfile
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Literal, cast

from pydantic import BaseModel, Field

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_operations_dir,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.core.type_defs import JsonObject
from agent_practice_docs.index.db_baseline import DbBaseline, read_db_baseline
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.index.operation_txn import (
    InverseOperation,
    ManifestOperation,
    OperationTransactionManifest,
    capture_manifest_operation,
)
from agent_practice_docs.workflows.checks import list_issues
from agent_practice_docs.workflows.plan_identity import compute_plan_id
from agent_practice_docs.workflows.refactor_refs import ReferenceOccurrence, scan_references

_SUPERPOWERS_PREFIX = "docs/superpowers/"
_LIFECYCLE_STATUSES = frozenset({"implemented", "retired", "superseded", "abandoned"})
_MOVE_TYPES = frozenset({"move", "misplaced_superpowers_doc"})
_RETIREMENT_TYPES = frozenset({"doc_retirer_required", "lifecycle", "lifecycle_candidate"})


class CleanupApplyError(RuntimeError):
    pass


class CleanupReferenceUpdate(BaseModel):
    path: str
    replacements: int


class CleanupMoveOperation(BaseModel):
    type: Literal["move"] = "move"
    from_path: str
    to_path: str
    reference_updates: list[CleanupReferenceUpdate] = Field(default_factory=list)

    def plan_payload(self) -> JsonObject:
        return {
            "type": self.type,
            "from": self.from_path,
            "to": self.to_path,
            "reference_updates": [
                cast(JsonObject, update.model_dump(mode="json"))
                for update in self.reference_updates
            ],
        }


class QueuedDocRetirement(BaseModel):
    path: str
    reason: str
    recommended_tool: str = "agent_practice_docs_doc_retirer_plan"


class CleanupPlan(BaseModel):
    ok: bool
    applied: bool
    repo: str
    plan_id: str
    proposed_operations: list[CleanupMoveOperation]
    queued_doc_retirements: list[QueuedDocRetirement]
    blocking_reasons: list[str]
    candidate_filters: dict[str, object]
    db_baseline: dict[str, object]


class CleanupRollbackInfo(BaseModel):
    available: bool
    manifest: str
    performed: bool


class CleanupCheckResult(BaseModel):
    strict_exit_code: int
    issue_count: int
    error_count: int


class CleanupApplyResult(BaseModel):
    ok: bool
    applied: bool
    repo: str
    plan_id: str
    moved: list[CleanupMoveOperation]
    retired: list[str]
    deleted: list[str]
    retained: list[str]
    references_updated: list[CleanupReferenceUpdate]
    rollback: CleanupRollbackInfo
    check: CleanupCheckResult


class _ReferenceEdit(BaseModel):
    path: str
    byte_start: int
    byte_end: int
    replacement_text: str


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
    index_db = _default_db_path(repo_root, db_path)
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

    reference_counts = _collect_reference_counts(repo_root, docs, replacements)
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

    write_set_paths = _write_set_paths(operations, queued_retirements)
    candidate_filters = _candidate_filters_payload(
        only_paths=only_paths,
        type_filters=type_filters,
        candidate_paths=docs,
    )
    plan_id = compute_plan_id(
        repo_root=repo_root,
        config=cfg,
        db_baseline=db_baseline,
        candidate_filters=cast(JsonObject, candidate_filters),
        operations=_identity_operations(operations, queued_retirements),
        destinations=[operation.to_path for operation in operations],
        write_set_paths=write_set_paths,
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


def apply_cleanup_plan(
    repo: Path,
    *,
    plan: CleanupPlan | None = None,
    plan_file: Path | None = None,
    plan_id: str | None = None,
    confirm: bool = False,
    db_path: Path | None = None,
) -> CleanupApplyResult:
    if not confirm:
        raise CleanupApplyError("cleanup apply requires explicit confirmation")
    if plan_id is None:
        raise CleanupApplyError("cleanup apply requires a plan id")

    repo_root = repo.resolve()
    reviewed_plan = _reviewed_plan(plan=plan, plan_file=plan_file)
    if reviewed_plan.plan_id != plan_id:
        raise CleanupApplyError("provided plan id does not match reviewed plan")

    only_paths, type_filters = _filters_from_plan(reviewed_plan)
    current_plan = build_cleanup_plan(
        repo_root,
        db_path=db_path,
        only=only_paths,
        types=type_filters,
    )
    if current_plan.plan_id != reviewed_plan.plan_id:
        raise CleanupApplyError("plan id does not match current repo state")
    if current_plan.blocking_reasons:
        raise CleanupApplyError(
            "cleanup plan has blocking reasons: " + "; ".join(current_plan.blocking_reasons)
        )
    _ensure_clean_write_set(repo_root, current_plan)

    cfg = load_config(repo_root)
    docs = discover_doc_paths(repo_root, cfg)
    replacements = {
        operation.from_path: operation.to_path for operation in current_plan.proposed_operations
    }
    edits = _collect_reference_edits(repo_root, docs, replacements)
    index_db = _default_db_path(repo_root, db_path)
    manifest = _prepare_manifest(repo_root, current_plan, edits)
    manifest_rel = cleanup_manifest_relpath(current_plan.plan_id)
    _write_manifest(repo_root, manifest)

    applied_operations: list[ManifestOperation] = []
    references_updated: list[CleanupReferenceUpdate] = []
    try:
        references_updated, applied_operations = _execute_mutations(
            repo_root,
            current_plan,
            edits,
            manifest,
        )
        check = _run_post_apply_checks(repo_root, index_db)
    except Exception as exc:
        rollback_error: CleanupApplyError | None = None
        try:
            _rollback(repo_root, applied_operations)
            _reindex_current_files(repo_root, index_db)
        except CleanupApplyError as rollback_exc:
            rollback_error = rollback_exc
        except Exception as rollback_exc:
            rollback_error = CleanupApplyError(f"rollback reindex failed: {rollback_exc}")

        if rollback_error is None:
            _write_manifest(
                repo_root,
                manifest.with_phase(phase="rolled_back", rollback_result="completed"),
            )
        else:
            _write_manifest(
                repo_root,
                manifest.with_phase(
                    phase="rollback_failed",
                    rollback_result="failed",
                    manual_recovery_note=(
                        "Restore backup paths and inverse operations from this manifest "
                        "before retrying cleanup."
                    ),
                ),
            )

        if isinstance(exc, CleanupApplyError):
            failure = exc
        else:
            failure = CleanupApplyError(str(exc))
        if rollback_error is not None:
            raise CleanupApplyError(f"{failure}; rollback failed: {rollback_error}") from exc
        raise failure from exc

    _write_manifest(
        repo_root,
        manifest.with_phase(phase="completed", rollback_result="not_needed"),
    )
    return CleanupApplyResult(
        ok=True,
        applied=True,
        repo=str(repo_root),
        plan_id=current_plan.plan_id,
        moved=current_plan.proposed_operations,
        retired=[],
        deleted=[],
        retained=[],
        references_updated=references_updated,
        rollback=CleanupRollbackInfo(
            available=True,
            manifest=manifest_rel,
            performed=False,
        ),
        check=check,
    )


def cleanup_manifest_relpath(plan_id: str) -> str:
    safe_id = _safe_identifier(plan_id)
    return f".agent-practice-docs/operations/cleanup-{safe_id}.json"


def _default_db_path(repo_root: Path, db_path: Path | None) -> Path:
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
            cfg.roots,
            cfg.mode,
            include=cfg.include,
            include_untracked=cfg.index_untracked,
            exclude=cfg.exclude,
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
    out: dict[str, str] = {}
    for path, node in index.graph.nodes.items():
        if node.status is not None and node.status.value in _LIFECYCLE_STATUSES:
            out[path] = node.status.value
    return out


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


def _collect_reference_counts(
    repo_root: Path,
    docs: Sequence[str],
    replacements: Mapping[str, str],
) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    for source in docs:
        for occurrence in scan_references(repo_root, source, replacements=replacements):
            moved_source = occurrence.resolved_repo_path
            if moved_source is None or moved_source not in replacements:
                continue
            replacement = _replacement_for_occurrence(occurrence, replacements)
            if replacement is None or replacement == occurrence.raw_target:
                continue
            counts.setdefault(moved_source, {})
            counts[moved_source][source] = counts[moved_source].get(source, 0) + 1
    return {source: dict(paths) for source, paths in counts.items()}


def _collect_reference_edits(
    repo_root: Path,
    docs: Sequence[str],
    replacements: Mapping[str, str],
) -> list[_ReferenceEdit]:
    if not replacements:
        return []

    edits: list[_ReferenceEdit] = []
    seen: set[tuple[str, int, int, str]] = set()
    for source in docs:
        validate_destination_path(repo_root, source)
        for occurrence in scan_references(repo_root, source, replacements=replacements):
            if occurrence.resolved_repo_path is None:
                continue
            if occurrence.resolved_repo_path not in replacements:
                continue
            replacement = _replacement_for_occurrence(occurrence, replacements)
            if replacement is None or replacement == occurrence.raw_target:
                continue
            key = (source, occurrence.byte_start, occurrence.byte_end, replacement)
            if key in seen:
                continue
            seen.add(key)
            edits.append(
                _ReferenceEdit(
                    path=source,
                    byte_start=occurrence.byte_start,
                    byte_end=occurrence.byte_end,
                    replacement_text=replacement,
                )
            )
    return sorted(edits, key=lambda item: (item.path, item.byte_start, item.byte_end))


def _replacement_for_occurrence(
    occurrence: ReferenceOccurrence,
    replacements: Mapping[str, str],
) -> str | None:
    if occurrence.resolved_repo_path is None:
        return None
    moved_target = replacements.get(occurrence.resolved_repo_path)
    if moved_target is None:
        return None
    final_source = replacements.get(occurrence.source_path, occurrence.source_path)
    _target_path, suffix = _split_target_suffix(occurrence.raw_target)
    return f"{_relative_from_source(final_source, moved_target)}{suffix}"


def _split_target_suffix(raw_target: str) -> tuple[str, str]:
    indexes = [idx for idx in (raw_target.find("#"), raw_target.find("?")) if idx >= 0]
    if not indexes:
        return raw_target, ""
    split_at = min(indexes)
    return raw_target[:split_at], raw_target[split_at:]


def _relative_from_source(source_rel: str, target_repo_path: str) -> str:
    source_dir = PurePosixPath(source_rel).parent.as_posix()
    if source_dir == ".":
        source_dir = "."
    return posixpath.relpath(target_repo_path, start=source_dir)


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


def _write_set_paths(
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


def _reviewed_plan(
    *,
    plan: CleanupPlan | None,
    plan_file: Path | None,
) -> CleanupPlan:
    if plan is not None and plan_file is not None:
        raise CleanupApplyError("provide either a reviewed plan or a plan file, not both")
    if plan is not None:
        return plan
    if plan_file is None:
        raise CleanupApplyError("cleanup apply requires a reviewed plan or plan file")

    raw_data: object = json.loads(plan_file.read_text(encoding="utf-8"))
    return CleanupPlan.model_validate(raw_data)


def _ensure_clean_write_set(repo_root: Path, plan: CleanupPlan) -> None:
    write_set = _write_set_paths(plan.proposed_operations, plan.queued_doc_retirements)
    if not write_set:
        return
    result = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain", "--", *write_set],
        check=True,
        capture_output=True,
        text=True,
    )
    dirty = [line for line in result.stdout.splitlines() if line.strip()]
    if dirty:
        raise CleanupApplyError("dirty write-set files: " + "; ".join(dirty))


def _filters_from_plan(plan: CleanupPlan) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return (
        _string_tuple(plan.candidate_filters.get("only", [])),
        _string_tuple(plan.candidate_filters.get("types", [])),
    )


def _string_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    items = cast(list[object], value)
    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
    return tuple(out)


def _prepare_manifest(
    repo_root: Path,
    plan: CleanupPlan,
    edits: Sequence[_ReferenceEdit],
) -> OperationTransactionManifest:
    ensure_agent_practice_docs_dir(repo_root)
    operations_dir = validate_operations_dir(repo_root)
    operations_dir.mkdir(parents=True, exist_ok=True)
    validate_destination_path(repo_root, cleanup_manifest_relpath(plan.plan_id))

    edits_by_path = _edits_by_path(edits)
    operations: list[ManifestOperation] = []
    for path in sorted(edits_by_path):
        backup = _backup_relpath(plan.plan_id, path)
        operations.append(
            capture_manifest_operation(
                repo_root=repo_root,
                action="rewrite",
                source=path,
                destination=path,
                inverse=InverseOperation(
                    action="restore",
                    source=backup,
                    destination=path,
                ),
                backup_path=backup,
                preimage_path="destination",
            )
        )

    for operation in plan.proposed_operations:
        operations.append(
            capture_manifest_operation(
                repo_root=repo_root,
                action="move",
                source=operation.from_path,
                destination=operation.to_path,
                inverse=InverseOperation(
                    action="move",
                    source=operation.to_path,
                    destination=operation.from_path,
                ),
            )
        )

    return OperationTransactionManifest(
        transaction_id=f"cleanup-{_safe_identifier(plan.plan_id)}",
        phase="prepared",
        operations=tuple(operations),
        rollback_result="not_attempted",
    )


def _execute_mutations(
    repo_root: Path,
    plan: CleanupPlan,
    edits: Sequence[_ReferenceEdit],
    manifest: OperationTransactionManifest,
) -> tuple[list[CleanupReferenceUpdate], list[ManifestOperation]]:
    edits_by_path = _edits_by_path(edits)
    manifest_by_action_path = _manifest_operations_by_action_path(manifest)
    applied_operations: list[ManifestOperation] = []
    references_updated: list[CleanupReferenceUpdate] = []

    for path, path_edits in sorted(edits_by_path.items()):
        operation = manifest_by_action_path[("rewrite", path)]
        backup = operation.backup_path
        if backup is None:
            raise CleanupApplyError(f"missing backup path for rewrite: {path}")
        original = validate_source_path(repo_root, path).read_bytes()
        _atomic_write_bytes(repo_root, backup, original)
        rewritten = _apply_edits(original, path_edits)
        _atomic_write_bytes(repo_root, path, rewritten)
        applied_operations.append(operation)
        references_updated.append(CleanupReferenceUpdate(path=path, replacements=len(path_edits)))

    for operation in plan.proposed_operations:
        manifest_operation = manifest_by_action_path[("move", operation.from_path)]
        source = validate_source_path(repo_root, operation.from_path)
        destination = validate_destination_path(repo_root, operation.to_path)
        if destination.exists() or destination.is_symlink():
            raise CleanupApplyError(f"destination exists: {operation.to_path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination = validate_destination_path(repo_root, operation.to_path)
        if destination.exists() or destination.is_symlink():
            raise CleanupApplyError(f"destination exists: {operation.to_path}")
        os.replace(source, destination)
        applied_operations.append(manifest_operation)

    return references_updated, applied_operations


def _edits_by_path(edits: Sequence[_ReferenceEdit]) -> dict[str, list[_ReferenceEdit]]:
    out: dict[str, list[_ReferenceEdit]] = defaultdict(list)
    for edit in edits:
        out[edit.path].append(edit)
    return {
        path: sorted(path_edits, key=lambda item: item.byte_start, reverse=True)
        for path, path_edits in out.items()
    }


def _manifest_operations_by_action_path(
    manifest: OperationTransactionManifest,
) -> dict[tuple[str, str], ManifestOperation]:
    out: dict[tuple[str, str], ManifestOperation] = {}
    for operation in manifest.operations:
        key_path = operation.source if operation.action == "move" else operation.destination
        if key_path is None:
            continue
        out[(operation.action, key_path)] = operation
    return out


def _apply_edits(original: bytes, edits: Sequence[_ReferenceEdit]) -> bytes:
    rewritten = original
    for edit in edits:
        rewritten = (
            rewritten[: edit.byte_start]
            + edit.replacement_text.encode("utf-8")
            + rewritten[edit.byte_end :]
        )
    return rewritten


def _run_post_apply_checks(repo_root: Path, db_path: Path) -> CleanupCheckResult:
    index = _reindex_current_files(repo_root, db_path)
    issues = list_issues(index)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        first = errors[0]
        raise CleanupApplyError(
            f"strict check failed: {len(errors)} error(s); first={first.type} {first.path}"
        )
    return CleanupCheckResult(strict_exit_code=0, issue_count=len(issues), error_count=0)


def _reindex_current_files(repo_root: Path, db_path: Path):
    cfg = load_config(repo_root)
    filesystem_cfg = cfg.model_copy(update={"mode": "filesystem"})
    validate_operations_dir(repo_root)
    ensure_agent_practice_docs_dir(repo_root)
    return build_index(repo_root, filesystem_cfg, db_path, semantic=False)


def _rollback(repo_root: Path, applied_operations: Sequence[ManifestOperation]) -> None:
    errors: list[str] = []
    for operation in reversed(applied_operations):
        try:
            if operation.action == "move":
                _rollback_move(repo_root, operation)
            elif operation.action == "rewrite":
                _rollback_rewrite(repo_root, operation)
        except Exception as exc:
            errors.append(f"{operation.action} {operation.source or operation.destination}: {exc}")
    if errors:
        raise CleanupApplyError("; ".join(errors))


def _rollback_move(repo_root: Path, operation: ManifestOperation) -> None:
    inverse = operation.inverse
    if inverse.source is None or inverse.destination is None:
        raise CleanupApplyError("move rollback missing inverse paths")
    source = validate_source_path(repo_root, inverse.source)
    destination = validate_destination_path(repo_root, inverse.destination)
    if destination.exists() or destination.is_symlink():
        raise CleanupApplyError(f"rollback destination exists: {inverse.destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination = validate_destination_path(repo_root, inverse.destination)
    os.replace(source, destination)


def _rollback_rewrite(repo_root: Path, operation: ManifestOperation) -> None:
    if operation.backup_path is None or operation.destination is None:
        raise CleanupApplyError("rewrite rollback missing backup or destination")
    backup = validate_source_path(repo_root, operation.backup_path)
    _atomic_write_bytes(repo_root, operation.destination, backup.read_bytes())


def _backup_relpath(plan_id: str, path: str) -> str:
    return f".agent-practice-docs/operations/cleanup-{_safe_identifier(plan_id)}/backups/{path}"


def _write_manifest(repo_root: Path, manifest: OperationTransactionManifest) -> None:
    manifest_rel = f".agent-practice-docs/operations/{manifest.transaction_id}.json"
    _atomic_write_json(repo_root, manifest_rel, manifest.to_dict())


def _atomic_write_json(repo_root: Path, destination: str, payload: JsonObject) -> None:
    encoded = json.dumps(
        payload,
        indent=2,
        sort_keys=True,
        ensure_ascii=True,
    ).encode("utf-8")
    _atomic_write_bytes(repo_root, destination, encoded + b"\n")


def _atomic_write_bytes(repo_root: Path, destination: str, payload: bytes) -> None:
    destination_path = validate_destination_path(repo_root, destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    destination_path = validate_destination_path(repo_root, destination)
    temp_name = f".{destination_path.name}.agent-practice-docs-tmp-{uuid.uuid4().hex}"
    temp_path = destination_path.with_name(temp_name)
    temp_rel = temp_path.relative_to(repo_root.resolve()).as_posix()
    validate_destination_path(repo_root, temp_rel)
    try:
        with temp_path.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        validate_destination_path(repo_root, destination)
        os.replace(temp_path, destination_path)
    finally:
        if temp_path.exists() or temp_path.is_symlink():
            temp_path.unlink()


def _safe_identifier(value: str) -> str:
    raw = value.removeprefix("sha256:")
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in raw)
