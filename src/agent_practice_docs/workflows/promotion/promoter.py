"""Plan and apply evidence-bound promotions of private memory into governed documents."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.memory.state import profile_write_lock
from agent_practice_docs.workflows.documents.checks import list_issues
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    MemoryPromotionRecoveryRequiredError,
    PromotionReceipt,
)
from agent_practice_docs.workflows.promotion.planning import (
    PromotionContext,
    build_plan,
    revalidate_plan,
)
from agent_practice_docs.workflows.promotion.transaction import (
    Journal,
    compensate,
    directory_identity,
    discard_stage,
    fsync_directory,
    insert_receipt,
    link_stage,
    mark_committed,
    operation_paths,
    pending_locators,
    read_pending,
    receipt_for_digest,
    safe_destination,
    validate_committed_receipt,
    worktree_lock,
    write_journal,
    write_locator,
    write_stage,
)
from agent_practice_docs.workflows.promotion.values import hash_json

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.index.indexer import Index
    from agent_practice_docs.memory.search import MemoryIndex
    from agent_practice_docs.workflows.promotion.models import PromotionPlan, PromotionRequest
    from agent_practice_docs.workflows.promotion.transaction import OperationPaths


class MemoryPromotionService:
    """Plan and apply new-only governed documents from a selected memory entry."""

    def __init__(self, *, repo: Path, index: MemoryIndex, current_repo_id: str) -> None:
        self.repo = repo.resolve()
        self.index = index
        self.current_repo_id = current_repo_id

    def plan(self, request: PromotionRequest) -> PromotionPlan:
        """Construct a complete plan without mutating memory or repository state."""
        return build_plan(self._context(), request)

    def apply(self, plan: PromotionPlan, *, confirmation_digest: str) -> PromotionReceipt:
        """Publish a revalidated plan with durable journal and receipt semantics."""
        if confirmation_digest != plan.plan_digest:
            raise MemoryPromotionError(
                "promotion confirmation does not match the exact plan digest"
            )
        with worktree_lock(self.repo):
            self._recover_pending()
            if plan.profile != self.index.profile.name:
                raise MemoryPromotionError("promotion plan belongs to a different memory profile")
            with profile_write_lock(self.index.paths):
                existing = receipt_for_digest(self.index.paths, plan.plan_digest)
                if existing is not None:
                    validate_committed_receipt(self.repo, existing, plan=plan)
                    return existing
                revalidate_plan(self._context(), plan)
                destination = safe_destination(self.repo, plan.destination)
                paths, journal = self._prepare(plan, destination)
                return self._publish(plan, destination, paths, journal)

    def _context(self) -> PromotionContext:
        return PromotionContext(self.repo, self.index, self.current_repo_id)

    def _prepare(self, plan: PromotionPlan, destination: Path) -> tuple[OperationPaths, Journal]:
        """Stage the output and journal the operation before anything is published."""
        operation_id = uuid.uuid4().hex
        paths = operation_paths(self.repo, self.index.paths, operation_id, destination)
        write_locator(self.repo, self.index.config.path, paths, plan)
        write_stage(paths.stage, plan.output)
        stage_stat = paths.stage.stat()
        if stage_stat.st_dev != destination.parent.stat().st_dev:
            raise MemoryPromotionRecoveryRequiredError(
                "promotion stage is not on the destination filesystem"
            )
        journal = Journal(
            operation_id=operation_id,
            plan_digest=plan.plan_digest,
            destination=plan.destination,
            output_hash=plan.output_hash,
            stage_path=str(paths.stage),
            stage_device=stage_stat.st_dev,
            stage_inode=stage_stat.st_ino,
            phase="prepared",
            profile=plan.profile,
            repo_id=plan.repo_id,
            source_hash=plan.source_hash,
            config_hash=plan.config_hash,
            anchor_hash=plan.anchor_hash,
            evidence_hash=hash_json([asdict(item) for item in plan.evidence]),
            approval_hash=plan.approval_hash,
            parent_identity=plan.parent_identity,
            check_result=None,
            receipt_id=None,
            physical_repo=str(self.repo),
            recovery_error=None,
        )
        write_journal(paths.journal, journal)
        return paths, journal

    def _publish(
        self, plan: PromotionPlan, destination: Path, paths: OperationPaths, journal: Journal
    ) -> PromotionReceipt:
        """Link the staged file into place, check it and commit, or undo the publication."""
        try:
            self._validate_destination_parent(plan, destination)
            try:
                link_stage(paths.stage, destination)
            except FileExistsError as exc:
                raise MemoryPromotionError(
                    "promotion destination was created after planning"
                ) from exc
            fsync_directory(destination.parent)
            journal = replace(journal, phase="file_created")
            write_journal(paths.journal, journal)
            self._validate_destination_parent(plan, destination)
            check_result = self._run_lexical_strict_check()
            revalidate_plan(self._context(), plan)
            journal = journal.with_check_result(check_result)
            write_journal(paths.journal, journal)
            receipt = self._insert_receipt(plan, check_result)
            journal = journal.with_receipt(check_result, receipt.receipt_id)
            write_journal(paths.journal, journal)
            write_journal(paths.journal, replace(journal, phase="committed"))
            discard_stage(paths.stage, journal)
            return receipt
        except Exception:
            committed = receipt_for_digest(self.index.paths, plan.plan_digest)
            if committed is not None:
                validate_committed_receipt(self.repo, committed, plan=plan)
                mark_committed(paths.journal, paths.stage, journal, committed)
                return committed
            self._compensate(paths, journal)
            raise

    def _validate_destination_parent(self, plan: PromotionPlan, destination: Path) -> None:
        if directory_identity(destination.parent) != plan.parent_identity:
            raise MemoryPromotionError("promotion destination parent changed since planning")

    def _run_lexical_strict_check(self) -> str:
        index = self._rebuild_governed_lexical_index()
        failures = [issue for issue in list_issues(index) if issue.severity == "error"]
        if failures:
            raise MemoryPromotionError("lexical strict integrity check failed after publication")
        return "lexical-strict-ok"

    def _rebuild_governed_lexical_index(self) -> Index:
        """Refresh the governed document FTS table without touching memory state."""
        config = load_config(self.repo)
        database = self.repo / ".agent-practice-docs" / "index.db"
        return build_index(
            self.repo, config, database, BuildOptions(semantic=False, reference_edges=True)
        )

    def _insert_receipt(self, plan: PromotionPlan, check_result: str) -> PromotionReceipt:
        receipt = PromotionReceipt(
            uuid.uuid4().hex,
            plan.plan_digest,
            plan.destination,
            plan.output_hash,
            plan.source_hash,
            plan.evidence,
            plan.approval_hash,
            check_result,
            time.time_ns(),
        )
        insert_receipt(self.index.paths, plan.entry_id, receipt)
        return receipt

    def _recover_pending(self) -> None:
        for locator in pending_locators(self.repo):
            pending = read_pending(self.repo, locator)
            if pending is None:
                continue
            journal, paths = pending.journal, pending.paths
            with profile_write_lock(pending.state_paths):
                existing = receipt_for_digest(pending.state_paths, journal.plan_digest)
                if existing is None:
                    self._compensate(paths, journal)
                    continue
                validate_committed_receipt(self.repo, existing, journal=journal)
                self._run_lexical_strict_check()
                mark_committed(paths.journal, paths.stage, journal, existing)

    def _compensate(self, paths: OperationPaths, journal: Journal) -> None:
        compensate(self.repo, paths, journal, rebuild_index=self._rebuild_governed_lexical_index)
