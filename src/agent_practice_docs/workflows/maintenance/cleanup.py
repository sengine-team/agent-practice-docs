from __future__ import annotations

import json
import logging
import subprocess
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.path_safety import (
    ensure_agent_practice_docs_dir,
    validate_operations_dir,
)
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.workflows.documents.checks import list_issues
from agent_practice_docs.workflows.maintenance.cleanup_models import (
    CleanupApplyError,
    CleanupApplyResult,
    CleanupCheckResult,
    CleanupPlan,
    CleanupReview,
    CleanupRollbackInfo,
)
from agent_practice_docs.workflows.maintenance.cleanup_paths import (
    default_db_path,
    discover_doc_paths,
    write_set_paths_for,
)
from agent_practice_docs.workflows.maintenance.cleanup_plan import build_cleanup_plan
from agent_practice_docs.workflows.maintenance.cleanup_references import collect_reference_edits
from agent_practice_docs.workflows.maintenance.cleanup_transaction import (
    cleanup_manifest_relpath,
    execute_mutations,
    prepare_manifest,
    rollback,
    write_manifest,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.index.operation_txn import (
        ManifestOperation,
        OperationTransactionManifest,
    )
    from agent_practice_docs.workflows.maintenance.cleanup_references import ReferenceEdit

__all__ = [
    "CleanupApplyError",
    "CleanupApplyResult",
    "CleanupPlan",
    "CleanupReview",
    "apply_cleanup_plan",
    "build_cleanup_plan",
    "cleanup_manifest_relpath",
    "discover_doc_paths",
]

logger = logging.getLogger(__name__)


def apply_cleanup_plan(
    repo: Path, review: CleanupReview, *, db_path: Path | None = None
) -> CleanupApplyResult:
    repo_root = repo.resolve()
    current_plan = _revalidated_plan(repo_root, review, db_path)
    docs = discover_doc_paths(repo_root, load_config(repo_root))
    replacements = {
        operation.from_path: operation.to_path for operation in current_plan.proposed_operations
    }
    edits = collect_reference_edits(repo_root, docs, replacements)
    index_db = default_db_path(repo_root, db_path)
    manifest = prepare_manifest(repo_root, current_plan, edits)
    write_manifest(repo_root, manifest)
    result = _apply_or_roll_back(repo_root, current_plan, edits, manifest, index_db)
    write_manifest(
        repo_root,
        manifest.with_phase(phase="completed", rollback_result="not_needed"),
    )
    return result


def _revalidated_plan(repo_root: Path, review: CleanupReview, db_path: Path | None) -> CleanupPlan:
    """Return the current plan once it still matches the confirmed, reviewed one."""
    if not review.confirm:
        raise CleanupApplyError("cleanup apply requires explicit confirmation")
    if review.plan_id is None:
        raise CleanupApplyError("cleanup apply requires a plan id")
    reviewed_plan = _reviewed_plan(review)
    if reviewed_plan.plan_id != review.plan_id:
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
    return current_plan


def _apply_or_roll_back(
    repo_root: Path,
    plan: CleanupPlan,
    edits: Sequence[ReferenceEdit],
    manifest: OperationTransactionManifest,
    index_db: Path,
) -> CleanupApplyResult:
    applied_operations: list[ManifestOperation] = []
    try:
        references_updated = execute_mutations(repo_root, plan, edits, manifest, applied_operations)
        check = _run_post_apply_checks(repo_root, index_db)
    except Exception as exc:
        failure = exc if isinstance(exc, CleanupApplyError) else CleanupApplyError(str(exc))
        try:
            rollback(repo_root, applied_operations)
            _reindex_current_files(repo_root, index_db)
        except Exception as rollback_exc:
            logger.exception("cleanup rollback failed for plan %s", plan.plan_id)
            write_manifest(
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
            reason = (
                str(rollback_exc)
                if isinstance(rollback_exc, CleanupApplyError)
                else f"rollback reindex failed: {rollback_exc}"
            )
            raise CleanupApplyError(f"{failure}; rollback failed: {reason}") from exc
        write_manifest(
            repo_root,
            manifest.with_phase(phase="rolled_back", rollback_result="completed"),
        )
        raise failure from exc

    return CleanupApplyResult(
        ok=True,
        applied=True,
        repo=str(repo_root),
        plan_id=plan.plan_id,
        moved=plan.proposed_operations,
        retired=[],
        deleted=[],
        retained=[],
        references_updated=references_updated,
        rollback=CleanupRollbackInfo(
            available=True,
            manifest=cleanup_manifest_relpath(plan.plan_id),
            performed=False,
        ),
        check=check,
    )


def _reviewed_plan(review: CleanupReview) -> CleanupPlan:
    if review.plan is not None and review.plan_file is not None:
        raise CleanupApplyError("provide either a reviewed plan or a plan file, not both")
    if review.plan is not None:
        return review.plan
    if review.plan_file is None:
        raise CleanupApplyError("cleanup apply requires a reviewed plan or plan file")
    with review.plan_file.open(encoding="utf-8") as plan_stream:
        raw_plan: object = json.load(plan_stream)
    return CleanupPlan.model_validate(raw_plan)


def _ensure_clean_write_set(repo_root: Path, plan: CleanupPlan) -> None:
    write_set = write_set_paths_for(plan.proposed_operations, plan.queued_doc_retirements)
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
    items = cast("list[object]", value)
    return tuple(item for item in items if isinstance(item, str))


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
    return build_index(repo_root, filesystem_cfg, db_path, BuildOptions(semantic=False))
