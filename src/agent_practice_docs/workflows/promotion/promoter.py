"""Plan and apply evidence-bound promotions of private memory into governed documents."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.memory.retrieval import MemoryRetrieval, MemoryScopeRequest
from agent_practice_docs.memory.sources import scan_memory_source
from agent_practice_docs.memory.state import (
    MemoryStatePaths,
    open_memory_connection,
    profile_write_lock,
)
from agent_practice_docs.memory.store import MemoryIndex
from agent_practice_docs.workflows.documents.checks import list_issues
from agent_practice_docs.workflows.promotion.files import (
    anchor_mentions_destination,
    date_from_destination,
    directory_identity,
    ensure_operation_directory,
    fsync_directory,
    hash_file,
    link_stage,
    read_json_object,
    read_regular_text_with_hash,
    require_governed_destination,
    safe_destination,
    safe_existing_file,
    safe_governed_file,
    slug_from_destination,
    validate_non_symlink_components,
    worktree_lock,
    write_stage,
)
from agent_practice_docs.workflows.promotion.journal import (
    Journal,
    OperationPaths,
    operation_paths,
    read_journal,
    validate_stage,
    write_journal,
    write_locator,
)
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    MemoryPromotionRecoveryRequiredError,
    PromotionEvidence,
    PromotionPlan,
    PromotionReceipt,
    PromotionRequest,
    plan_digest_input,
    receipt_from_json,
)
from agent_practice_docs.workflows.promotion.render import render_promotion_output
from agent_practice_docs.workflows.promotion.validation import (
    collect_evidence,
    validate_approval,
    validate_request,
)
from agent_practice_docs.workflows.promotion.values import hash_json, hash_text

if TYPE_CHECKING:
    from agent_practice_docs.index.indexer import Index
    from agent_practice_docs.memory.retrieval import MemoryEntryView


class MemoryPromotionService:
    """Plan and apply new-only governed documents from a selected memory entry."""

    def __init__(self, *, repo: Path, index: MemoryIndex, current_repo_id: str) -> None:
        self.repo = repo.resolve()
        self.index = index
        self.current_repo_id = current_repo_id

    def plan(self, request: PromotionRequest) -> PromotionPlan:
        """Construct a complete plan without mutating memory or repository state."""
        validate_request(request)
        entry = self._selected_entry(request)
        source_hash = self._current_source_hash(entry)
        selected_repo_id = request.repo_id if request.repo_id is not None else self.current_repo_id
        destination_relative, output = render_promotion_output(
            self.repo, request, entry.original_text
        )
        destination = safe_destination(self.repo, destination_relative.as_posix())
        require_governed_destination(self.repo, destination)
        anchor = safe_governed_file(self.repo, request.anchor_path, "promotion anchor")
        anchor_text, anchor_hash = read_regular_text_with_hash(anchor, "promotion anchor")
        if destination.exists() or destination.is_symlink():
            raise MemoryPromotionError("promotion destination already exists")
        if not anchor_mentions_destination(self.repo, anchor, destination, anchor_text):
            raise MemoryPromotionError("promotion anchor does not link to the proposed destination")
        evidence = collect_evidence(self.repo, request.claims)
        output_hash = hash_text(output)
        approval_hash = self._validate_approval_if_needed(request, output_hash, evidence)
        unsigned_plan = PromotionPlan(
            plan_digest="",
            profile=self.index.profile.name,
            entry_id=entry.citation.entry_id,
            repo_id=selected_repo_id,
            scope=request.scope,
            kind=request.kind,
            status=request.status,
            destination=destination.relative_to(self.repo).as_posix(),
            anchor_path=request.anchor_path,
            source_hash=source_hash,
            config_hash=hash_file(self.index.config.path),
            anchor_hash=anchor_hash,
            output_hash=output_hash,
            output=output,
            claims=request.claims,
            evidence=evidence,
            approval_path=request.approval_path,
            approval_hash=approval_hash,
            parent_identity=directory_identity(destination.parent),
        )
        return PromotionPlan(
            plan_digest=hash_json(plan_digest_input(unsigned_plan)),
            profile=unsigned_plan.profile,
            entry_id=unsigned_plan.entry_id,
            repo_id=unsigned_plan.repo_id,
            scope=unsigned_plan.scope,
            kind=unsigned_plan.kind,
            status=unsigned_plan.status,
            destination=unsigned_plan.destination,
            anchor_path=unsigned_plan.anchor_path,
            source_hash=unsigned_plan.source_hash,
            config_hash=unsigned_plan.config_hash,
            anchor_hash=unsigned_plan.anchor_hash,
            output_hash=unsigned_plan.output_hash,
            output=unsigned_plan.output,
            claims=unsigned_plan.claims,
            evidence=unsigned_plan.evidence,
            approval_path=unsigned_plan.approval_path,
            approval_hash=unsigned_plan.approval_hash,
            parent_identity=unsigned_plan.parent_identity,
        )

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
                existing = self._receipt_for_digest(plan.plan_digest)
                if existing is not None:
                    self._validate_committed_receipt(existing, plan=plan)
                    return existing
                self._revalidate_plan(plan)
                operation_id = uuid.uuid4().hex
                destination = safe_destination(self.repo, plan.destination)
                paths = operation_paths(self.repo, self.index.paths, operation_id, destination)
                write_locator(self.repo, self.index.config.path, paths, plan)
                write_stage(paths.stage, plan.output)
                stage_stat = paths.stage.stat()
                if stage_stat.st_dev != destination.parent.stat().st_dev:
                    raise MemoryPromotionRecoveryRequiredError(
                        "promotion stage is not on the destination filesystem"
                    )
                journal = Journal(
                    operation_id,
                    plan.plan_digest,
                    plan.destination,
                    plan.output_hash,
                    str(paths.stage),
                    stage_stat.st_dev,
                    stage_stat.st_ino,
                    "prepared",
                    plan.profile,
                    plan.repo_id,
                    plan.source_hash,
                    plan.config_hash,
                    plan.anchor_hash,
                    hash_json([asdict(item) for item in plan.evidence]),
                    plan.approval_hash,
                    plan.parent_identity,
                    None,
                    None,
                    str(self.repo),
                    None,
                )
                write_journal(paths.journal, journal)
                try:
                    self._validate_destination_parent(plan, destination)
                    try:
                        link_stage(paths.stage, destination)
                    except FileExistsError as exc:
                        raise MemoryPromotionError(
                            "promotion destination was created after planning"
                        ) from exc
                    fsync_directory(destination.parent)
                    journal = journal.with_phase("file_created")
                    write_journal(paths.journal, journal)
                    self._validate_destination_parent(plan, destination)
                    check_result = self._run_lexical_strict_check()
                    self._revalidate_plan(plan)
                    journal = journal.with_check_result(check_result)
                    write_journal(paths.journal, journal)
                    receipt = self._insert_receipt(plan, check_result)
                    journal = journal.with_receipt(check_result, receipt.receipt_id)
                    write_journal(paths.journal, journal)
                    write_journal(paths.journal, journal.with_phase("committed"))
                    validate_stage(paths.stage, journal)
                    paths.stage.unlink()
                    fsync_directory(paths.stage.parent)
                    return receipt
                except Exception:
                    committed = self._receipt_for_digest(plan.plan_digest)
                    if committed is not None:
                        self._validate_committed_receipt(committed, plan=plan)
                        committed_journal = journal.with_receipt(
                            committed.check_result, committed.receipt_id
                        )
                        write_journal(paths.journal, committed_journal.with_phase("committed"))
                        if paths.stage.exists():
                            validate_stage(paths.stage, committed_journal)
                            paths.stage.unlink()
                            fsync_directory(paths.stage.parent)
                        return committed
                    self._compensate(paths, journal)
                    raise

    def _selected_entry(self, request: PromotionRequest) -> MemoryEntryView:
        retrieval = MemoryRetrieval(self.index, semantic_enabled=False)
        selected = retrieval.show(
            request.entry_id,
            request=MemoryScopeRequest(request.scope, request.repo_id),
            current_repo_id=self.current_repo_id,
        )
        if selected is None:
            raise MemoryPromotionError(
                "selected memory entry is not available in the requested scope"
            )
        return selected

    def _current_source_hash(self, entry: MemoryEntryView) -> str:
        """Read the configured source snapshot so stale index rows cannot be promoted."""
        citation = entry.citation
        matching_sources = tuple(
            source
            for source in self.index.profile.sources
            if source.source_id == citation.source_id
            and source.scope == citation.scope
            and source.repo_id == citation.repo_id
        )
        if len(matching_sources) != 1:
            raise MemoryPromotionError("selected memory source binding is no longer configured")
        scan = scan_memory_source(matching_sources[0])
        if not scan.complete:
            raise MemoryPromotionError(
                "selected memory source cannot be completely read for promotion"
            )
        matching_documents = tuple(
            document
            for document in scan.documents
            if document.relative_path == citation.source_path
        )
        if len(matching_documents) != 1:
            raise MemoryPromotionError("selected memory source document is no longer available")
        source_hash = matching_documents[0].content_hash
        if source_hash != citation.content_hash:
            raise MemoryPromotionError("selected memory source content changed since indexing")
        return source_hash

    def _validate_approval_if_needed(
        self, request: PromotionRequest, output_hash: str, evidence: tuple[PromotionEvidence, ...]
    ) -> str | None:
        if request.status == "draft":
            if request.approval_path is not None:
                raise MemoryPromotionError("draft promotion does not accept an approval artifact")
            return None
        if request.approval_path is None:
            raise MemoryPromotionError("active promotion requires a structured approval artifact")
        approval = safe_governed_file(self.repo, request.approval_path, "promotion approval")
        return validate_approval(approval, output_hash, request.claims, evidence)

    def _revalidate_plan(self, plan: PromotionPlan) -> None:
        current = self._selected_entry(
            PromotionRequest(
                plan.entry_id,
                plan.scope,
                None if plan.scope == "user" else plan.repo_id,
                plan.kind,
                plan.status,
                slug_from_destination(plan.destination),
                plan.anchor_path,
                plan.claims,
                plan.approval_path,
            )
        )
        if self._current_source_hash(current) != plan.source_hash:
            raise MemoryPromotionError("selected memory content changed since planning")
        destination = safe_destination(self.repo, plan.destination)
        require_governed_destination(self.repo, destination)
        expected_destination, expected_output = render_promotion_output(
            self.repo,
            PromotionRequest(
                plan.entry_id,
                plan.scope,
                None if plan.scope == "user" else plan.repo_id,
                plan.kind,
                plan.status,
                slug_from_destination(plan.destination),
                plan.anchor_path,
                plan.claims,
                plan.approval_path,
            ),
            current.original_text,
            rendered_date=date_from_destination(plan.destination),
        )
        if expected_destination.as_posix() != plan.destination or expected_output != plan.output:
            raise MemoryPromotionError(
                "promotion plan output is not the current canonical proposal"
            )
        if hash_text(plan.output) != plan.output_hash:
            raise MemoryPromotionError("promotion output does not match its plan hash")
        if hash_file(self.index.config.path) != plan.config_hash:
            raise MemoryPromotionError("memory configuration changed since planning")
        anchor = safe_governed_file(self.repo, plan.anchor_path, "promotion anchor")
        anchor_text, anchor_hash = read_regular_text_with_hash(anchor, "promotion anchor")
        if anchor_hash != plan.anchor_hash:
            raise MemoryPromotionError("promotion anchor changed since planning")
        if not anchor_mentions_destination(self.repo, anchor, destination, anchor_text):
            raise MemoryPromotionError("promotion anchor no longer links to the destination")
        if directory_identity(destination.parent) != plan.parent_identity:
            raise MemoryPromotionError("promotion destination parent changed since planning")
        current_evidence = collect_evidence(self.repo, plan.claims)
        if current_evidence != plan.evidence:
            raise MemoryPromotionError("promotion evidence changed since planning")
        if plan.status == "active":
            if plan.approval_path is None or plan.approval_hash is None:
                raise MemoryPromotionError("active promotion approval binding is missing")
            approval = safe_governed_file(self.repo, plan.approval_path, "promotion approval")
            approval_hash = validate_approval(
                approval, plan.output_hash, plan.claims, plan.evidence
            )
            if approval_hash != plan.approval_hash:
                raise MemoryPromotionError("promotion approval changed since planning")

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
        return build_index(self.repo, config, database, semantic=False, reference_edges=True)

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
        connection = open_memory_connection(self.index.paths, writable=True)
        try:
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS memory_promotion_receipts("
                "plan_digest TEXT PRIMARY KEY, receipt_json TEXT NOT NULL)"
            )
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO memory_promotion_receipts(plan_digest, receipt_json) VALUES (?,?)",
                    (plan.plan_digest, json.dumps(asdict(receipt), sort_keys=True)),
                )
                connection.execute(
                    "INSERT INTO memory_promotions(promotion_id, entry_id, created_ns, state, receipt_json) "
                    "VALUES (?,?,?,?,?)",
                    (
                        receipt.receipt_id,
                        plan.entry_id,
                        receipt.committed_ns,
                        "committed",
                        json.dumps(asdict(receipt), sort_keys=True),
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            return receipt
        finally:
            connection.close()

    def _receipt_for_digest(self, digest: str) -> PromotionReceipt | None:
        return self._receipt_for_digest_at(self.index.paths, digest)

    def _receipt_for_digest_at(
        self, state_paths: MemoryStatePaths, digest: str
    ) -> PromotionReceipt | None:
        connection = open_memory_connection(state_paths, writable=True)
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS memory_promotion_receipts("
                "plan_digest TEXT PRIMARY KEY, receipt_json TEXT NOT NULL)"
            )
            row = connection.execute(
                "SELECT receipt_json FROM memory_promotion_receipts WHERE plan_digest=?", (digest,)
            ).fetchone()
            if row is None or not isinstance(row[0], str):
                return None
            return receipt_from_json(row[0])
        finally:
            connection.close()

    def _validate_committed_receipt(
        self,
        receipt: PromotionReceipt,
        *,
        plan: PromotionPlan | None = None,
        journal: Journal | None = None,
    ) -> None:
        """Ensure receipt idempotence never masks a missing or substituted publication."""
        if plan is not None and (
            receipt.plan_digest != plan.plan_digest
            or receipt.destination != plan.destination
            or receipt.output_hash != plan.output_hash
            or receipt.source_hash != plan.source_hash
        ):
            raise MemoryPromotionRecoveryRequiredError(
                "promotion receipt does not bind the requested plan"
            )
        if journal is not None and (
            receipt.plan_digest != journal.plan_digest
            or receipt.destination != journal.destination
            or receipt.output_hash != journal.output_hash
            or journal.receipt_id is not None
            and receipt.receipt_id != journal.receipt_id
            or journal.check_result is not None
            and receipt.check_result != journal.check_result
        ):
            raise MemoryPromotionRecoveryRequiredError(
                "promotion receipt does not bind the recovery journal"
            )
        destination = safe_existing_file(self.repo, receipt.destination, "published promotion")
        if hash_file(destination) != receipt.output_hash:
            raise MemoryPromotionRecoveryRequiredError(
                "published promotion hash differs from its receipt"
            )
        if journal is not None:
            identity = destination.stat()
            if identity.st_dev != journal.stage_device or identity.st_ino != journal.stage_inode:
                raise MemoryPromotionRecoveryRequiredError(
                    "published promotion identity differs from the staged journal"
                )

    def _recover_pending(self) -> None:
        locator_dir = self.repo / ".agent-practice-docs" / "memory-promotion-state" / "locators"
        if not locator_dir.exists():
            return
        ensure_operation_directory(locator_dir)
        validate_non_symlink_components(locator_dir)
        for locator in locator_dir.iterdir():
            if locator.suffix != ".json":
                continue
            data = read_json_object(locator, "promotion locator")
            journal_value = data.get("journal_path")
            profile_directory_value = data.get("profile_directory")
            database_value = data.get("database")
            lock_value = data.get("lock")
            if (
                not isinstance(journal_value, str)
                or not isinstance(profile_directory_value, str)
                or not isinstance(database_value, str)
                or not isinstance(lock_value, str)
            ):
                raise MemoryPromotionRecoveryRequiredError("promotion locator has no journal path")
            journal_path = Path(journal_value)
            validate_non_symlink_components(journal_path)
            journal = read_journal(journal_path)
            locator_profile = data.get("profile")
            locator_repo = data.get("repo")
            locator_config_path = data.get("config_path")
            locator_digest = data.get("plan_digest")
            locator_source_hash = data.get("source_hash")
            locator_config_hash = data.get("config_hash")
            locator_anchor_hash = data.get("anchor_hash")
            locator_evidence_hash = data.get("evidence_hash")
            locator_approval_hash = data.get("approval_hash")
            locator_parent_identity = data.get("parent_identity")
            if not (
                isinstance(locator_profile, str)
                and isinstance(locator_repo, str)
                and isinstance(locator_config_path, str)
                and isinstance(locator_digest, str)
                and isinstance(locator_source_hash, str)
                and isinstance(locator_config_hash, str)
                and isinstance(locator_anchor_hash, str)
                and isinstance(locator_evidence_hash, str)
                and (locator_approval_hash is None or isinstance(locator_approval_hash, str))
                and isinstance(locator_parent_identity, str)
            ):
                raise MemoryPromotionRecoveryRequiredError("promotion locator is malformed")
            if (
                locator_repo != str(self.repo)
                or journal.physical_repo != str(self.repo)
                or locator_profile != journal.profile
                or locator_digest != journal.plan_digest
                or locator_source_hash != journal.source_hash
                or locator_config_hash != journal.config_hash
                or locator_anchor_hash != journal.anchor_hash
                or locator_evidence_hash != journal.evidence_hash
                or locator_approval_hash != journal.approval_hash
                or locator_parent_identity != journal.parent_identity
                or not Path(locator_config_path).is_absolute()
            ):
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion locator bindings do not match journal"
                )
            profile_directory = Path(profile_directory_value)
            database = Path(database_value)
            lock = Path(lock_value)
            validate_non_symlink_components(profile_directory)
            recovered_paths = MemoryStatePaths(
                profile_directory,
                database,
                lock,
            )
            if (
                journal.operation_id != locator.stem
                or journal_path.parent != profile_directory / "promotion-journal"
                or database != profile_directory / "index.sqlite"
                or lock != profile_directory / "index.lock"
            ):
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion locator does not bind safe state paths"
                )
            if journal.phase in {"rolled_back", "committed"}:
                continue
            if journal.phase == "recovery_required":
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion journal requires manual recovery"
                )
            destination = safe_destination(self.repo, journal.destination)
            expected_stage = (
                destination.parent
                / ".agent-practice-docs-memory-promotion-staging"
                / f"{journal.operation_id}.stage"
            )
            if Path(journal.stage_path) != expected_stage:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion journal has an unsafe stage path"
                )
            validate_non_symlink_components(expected_stage.parent)
            paths = OperationPaths(locator, journal_path, expected_stage)
            with profile_write_lock(recovered_paths):
                existing = self._receipt_for_digest_at(recovered_paths, journal.plan_digest)
                if existing is not None:
                    self._validate_committed_receipt(existing, journal=journal)
                    if (
                        journal.check_result is not None
                        and journal.check_result != existing.check_result
                    ):
                        raise MemoryPromotionRecoveryRequiredError(
                            "promotion receipt strict-check result differs from recovery journal"
                        )
                    self._run_lexical_strict_check()
                    completed_journal = journal.with_receipt(
                        existing.check_result, existing.receipt_id
                    )
                    write_journal(journal_path, completed_journal.with_phase("committed"))
                    if expected_stage.exists():
                        validate_stage(expected_stage, completed_journal)
                        expected_stage.unlink()
                        fsync_directory(expected_stage.parent)
                else:
                    if journal.phase == "committed":
                        raise MemoryPromotionRecoveryRequiredError(
                            "committed promotion journal has no receipt"
                        )
                    self._compensate(paths, journal)

    def _compensate(self, paths: OperationPaths, journal: Journal) -> None:
        destination = safe_destination(self.repo, journal.destination)
        try:
            if paths.stage.exists():
                validate_stage(paths.stage, journal)
            removed_destination = False
            if destination.exists():
                identity = destination.stat()
                if (
                    identity.st_dev != journal.stage_device
                    or identity.st_ino != journal.stage_inode
                ):
                    if journal.phase != "prepared":
                        raise MemoryPromotionRecoveryRequiredError(
                            "published destination identity differs from the staged file"
                        )
                elif hash_file(destination) != journal.output_hash:
                    raise MemoryPromotionRecoveryRequiredError(
                        "published destination hash differs from the staged file"
                    )
                else:
                    destination.unlink()
                    fsync_directory(destination.parent)
                    removed_destination = True
            if paths.stage.exists():
                paths.stage.unlink()
                fsync_directory(paths.stage.parent)
            if removed_destination:
                self._rebuild_governed_lexical_index()
            write_journal(paths.journal, journal.with_phase("rolled_back"))
        except Exception as exc:
            try:
                write_journal(paths.journal, journal.with_recovery_error(str(exc)))
            except Exception as journal_error:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion compensation failed before recovery state was durable"
                ) from journal_error
            if isinstance(exc, MemoryPromotionRecoveryRequiredError):
                raise
            raise MemoryPromotionRecoveryRequiredError("promotion compensation failed") from exc
