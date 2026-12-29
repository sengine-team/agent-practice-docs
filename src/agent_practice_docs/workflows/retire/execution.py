from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import validate_destination_path, validate_source_path
from agent_practice_docs.workflows.documents.refactor_refs import scan_references
from agent_practice_docs.workflows.retire.models import (
    ApplyConfirmationError,
    DocRetireError,
    RetentionAction,
)
from agent_practice_docs.workflows.retire.planning import (
    APPLYABLE_ACTIONS,
    excluded_reference_sources,
)
from agent_practice_docs.workflows.retire.rewrite import (
    decision_entry,
    with_retired_status_and_tombstone,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_practice_docs.index.operation_txn import OperationTransactionManifest
    from agent_practice_docs.workflows.retire.models import PlanItem, RetirementPlan
    from agent_practice_docs.workflows.retire.transaction import FileTransaction


logger = logging.getLogger(__name__)


def apply_or_roll_back(
    tx: FileTransaction,
    plan: RetirementPlan,
    *,
    reindex: Callable[[], None],
    strict_check: Callable[[], None],
) -> OperationTransactionManifest:
    """Apply every applyable item, restoring the files if anything afterwards fails."""
    try:
        for item in plan.items:
            if item.action in APPLYABLE_ACTIONS:
                _apply_item(tx, item, plan.plan_id)
        tx.write_manifest("prepared")
        reindex()
        strict_check()
        return tx.write_manifest("committed", rollback_result="not_needed")
    except Exception as exc:
        try:
            tx.rollback()
            reindex()
        except Exception as rollback_exc:
            logger.exception("retirement rollback failed for plan %s", plan.plan_id)
            tx.write_manifest("rollback_failed", rollback_result="failed")
            raise DocRetireError(f"{exc}; rollback reindex failed: {rollback_exc}") from exc
        tx.write_manifest("rolled_back", rollback_result="success")
        raise


def _apply_item(tx: FileTransaction, item: PlanItem, plan_id: str) -> None:
    _apply_reference_updates(tx, item)
    if item.action is RetentionAction.MOVE_ONLY:
        _apply_move(tx, item)
        return
    if item.action is RetentionAction.DELETE_AFTER_RETIREMENT:
        _append_decision(tx, item, plan_id)
        tx.delete(item.path)
        return
    _apply_retired_tombstone(tx, item, plan_id)
    if item.action is RetentionAction.RETIRE_WITH_DECISION:
        _append_decision(tx, item, plan_id)


def _apply_reference_updates(tx: FileTransaction, item: PlanItem) -> None:
    excluded = excluded_reference_sources(item)
    source_paths = sorted(
        {
            reference.source_path
            for reference in item.inbound_references
            if reference.source_path not in excluded
        }
    )
    if not source_paths:
        return

    # Reference occurrences are rescanned against the file as it stands right
    # now, not trusted from the plan-time byte offsets recorded on `item`:
    # an earlier item in this same apply may already have edited one of
    # these source files (its own status-flip + tombstone, or a prior
    # item's reference rewrite), and stale offsets computed before that
    # edit would splice the wrong bytes. Rescanning here, immediately
    # before each splice, always matches the file's current content.
    replacement_target = (
        item.request.move_to
        if item.action is RetentionAction.MOVE_ONLY
        else item.request.replacement
    )
    replacements = {item.request.path: replacement_target} if replacement_target is not None else {}

    for source_path in source_paths:
        occurrences = [
            occurrence
            for occurrence in scan_references(tx.repo_root, source_path, replacements=replacements)
            if occurrence.resolved_repo_path == item.request.path
        ]
        if not occurrences:
            continue
        path = validate_source_path(tx.repo_root, source_path)
        data = path.read_bytes()
        for occurrence in sorted(occurrences, key=lambda occ: occ.byte_start, reverse=True):
            replacement_text = occurrence.replacement_text
            if replacement_text is None:
                raise ApplyConfirmationError(f"reference cannot be rewritten: {source_path}")
            data = (
                data[: occurrence.byte_start]
                + replacement_text.encode("utf-8")
                + data[occurrence.byte_end :]
            )
        tx.write_text(source_path, data.decode("utf-8"), action="rewrite_references")


def _apply_move(tx: FileTransaction, item: PlanItem) -> None:
    if item.request.move_to is None:
        raise ApplyConfirmationError(f"move destination is required for {item.path}")
    tx.move(item.path, item.request.move_to)


def _apply_retired_tombstone(tx: FileTransaction, item: PlanItem, plan_id: str) -> None:
    source = validate_source_path(tx.repo_root, item.path)
    text = source.read_text(encoding="utf-8", errors="replace")
    tx.write_text(
        item.path,
        with_retired_status_and_tombstone(text, item, plan_id),
        action="write_tombstone",
    )


def _append_decision(tx: FileTransaction, item: PlanItem, plan_id: str) -> None:
    decisions_rel = "docs/context/decisions.md"
    decisions_path = validate_destination_path(tx.repo_root, decisions_rel)
    existing = (
        decisions_path.read_text(encoding="utf-8", errors="replace")
        if decisions_path.exists()
        else ""
    )
    prefix = existing or "# Decisions\n\n"
    entry = decision_entry(item, plan_id)
    separator = "" if prefix.endswith("\n\n") else "\n\n"
    tx.write_text(
        decisions_rel,
        f"{prefix}{separator}{entry}",
        action="append_decision",
    )
