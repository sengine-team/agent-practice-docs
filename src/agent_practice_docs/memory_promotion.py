"""Evidence-bound promotion of scoped private memory into new governed documents.

Active promotion accepts only a declared, active approval artifact whose YAML
frontmatter has this exact shape::

    promotion_approval:
      proposed_output_sha256: <sha256>
      approver: <nonempty identity>
      expires_at: <ISO date or timestamp>
      claims:
        - id: <claim id>
          evidence:
            - path: <repo-relative path>
              sha256: <sha256>
              method: <nonempty method>
              result: <nonempty result>

The record binds every planned claim and evidence item. Unknown, duplicate, or
free-form substitutions are rejected before publication.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import posixpath
import stat
import time
import uuid
from collections.abc import Mapping as MappingABC
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypeGuard

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from yaml.tokens import AliasToken

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.core.type_defs import is_json_object
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.memory.retrieval import MemoryRetrieval, MemoryScopeRequest
from agent_practice_docs.memory.sources import scan_memory_source
from agent_practice_docs.memory.state import (
    MemoryStatePaths,
    open_memory_connection,
    profile_write_lock,
)
from agent_practice_docs.memory.store import MemoryIndex
from agent_practice_docs.workflows.checks import list_issues
from agent_practice_docs.workflows.scaffold_doc import render as render_scaffold

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence

    from agent_practice_docs.index.indexer import Index
    from agent_practice_docs.memory.retrieval import MemoryEntryView

PromotionKind = Literal["research", "spec"]
PromotionStatus = Literal["draft", "active"]
_CANONICAL_RELATES_PLACEHOLDER = "- **Relates to:** [<governed doc>](<relative/path.md>)"


class MemoryPromotionError(ValueError):
    """Raised when a promotion cannot meet its scope, evidence, or durability contract."""


class MemoryPromotionRecoveryRequiredError(MemoryPromotionError):
    """Raised when an unfinished operation cannot be safely recovered."""


@dataclass(frozen=True)
class PromotionEvidence:
    """A claim-specific, repo-relative evidence input hashed into a plan."""

    path: str
    sha256: str


@dataclass(frozen=True)
class PromotionClaim:
    """A caller-selected claim and the evidence paths that support it."""

    claim_id: str
    text: str
    evidence_paths: tuple[str, ...]


@dataclass(frozen=True)
class PromotionRequest:
    """All explicit inputs needed to make a read-only promotion plan."""

    entry_id: str
    scope: Literal["repo", "user", "all"]
    repo_id: str | None
    kind: PromotionKind
    status: PromotionStatus
    slug: str
    anchor_path: str
    claims: tuple[PromotionClaim, ...]
    approval_path: str | None = None


@dataclass(frozen=True)
class PromotionPlan:
    """An immutable, hash-bound proposal that may be applied only by exact digest."""

    plan_digest: str
    profile: str
    entry_id: str
    repo_id: str
    scope: Literal["repo", "user", "all"]
    kind: PromotionKind
    status: PromotionStatus
    destination: str
    anchor_path: str
    source_hash: str
    config_hash: str
    anchor_hash: str
    output_hash: str
    output: str
    claims: tuple[PromotionClaim, ...]
    evidence: tuple[PromotionEvidence, ...]
    approval_path: str | None
    approval_hash: str | None
    parent_identity: str


@dataclass(frozen=True)
class PromotionReceipt:
    """The durable outcome retained for idempotence and later audit."""

    receipt_id: str
    plan_digest: str
    destination: str
    output_hash: str
    source_hash: str
    evidence: tuple[PromotionEvidence, ...]
    approval_hash: str | None
    check_result: str
    committed_ns: int


def promotion_request_from_json(value: str) -> PromotionRequest:
    """Decode the explicit JSON request accepted by CLI and MCP promotion planning."""
    raw: object = json.loads(value)
    mapping = _string_key_mapping(raw, "promotion request")
    if mapping is None:
        raise MemoryPromotionError("promotion request must be a JSON object")
    required = ("entry_id", "scope", "kind", "status", "slug", "anchor_path", "claims")
    if set(mapping) - {*required, "repo_id", "approval_path"} or any(
        key not in mapping for key in required
    ):
        raise MemoryPromotionError("promotion request has unsupported or missing fields")
    entry_id = mapping.get("entry_id")
    scope = mapping.get("scope")
    repo_id = mapping.get("repo_id")
    kind = mapping.get("kind")
    status = mapping.get("status")
    slug = mapping.get("slug")
    anchor_path = mapping.get("anchor_path")
    approval_path = mapping.get("approval_path")
    claims_value = mapping.get("claims")
    parsed_scope = _scope_from_object(scope)
    parsed_kind = _kind_from_object(kind)
    parsed_status = _status_from_object(status)
    if not (
        isinstance(entry_id, str)
        and parsed_scope is not None
        and (repo_id is None or isinstance(repo_id, str))
        and parsed_kind is not None
        and parsed_status is not None
        and isinstance(slug, str)
        and isinstance(anchor_path, str)
        and (approval_path is None or isinstance(approval_path, str))
        and _is_object_list(claims_value)
    ):
        raise MemoryPromotionError("promotion request field types are invalid")
    claims = tuple(_claim_from_object(item) for item in claims_value)
    return PromotionRequest(
        entry_id,
        parsed_scope,
        repo_id,
        parsed_kind,
        parsed_status,
        slug,
        anchor_path,
        claims,
        approval_path,
    )


def promotion_plan_to_json(plan: PromotionPlan) -> str:
    """Encode a complete, confirmation-ready plan without changing its digest."""
    return json.dumps(asdict(plan), sort_keys=True, separators=(",", ":"))


def promotion_plan_from_json(value: str) -> PromotionPlan:
    """Decode and validate a plan returned by :func:`promotion_plan_to_json`."""
    raw: object = json.loads(value)
    mapping = _string_key_mapping(raw, "promotion plan")
    if mapping is None:
        raise MemoryPromotionError("promotion plan must be a JSON object")
    required = {
        "plan_digest",
        "profile",
        "entry_id",
        "repo_id",
        "scope",
        "kind",
        "status",
        "destination",
        "anchor_path",
        "source_hash",
        "config_hash",
        "anchor_hash",
        "output_hash",
        "output",
        "claims",
        "evidence",
        "approval_path",
        "approval_hash",
        "parent_identity",
    }
    if set(mapping) != required:
        raise MemoryPromotionError("promotion plan has unsupported or missing fields")
    string_fields = (
        "plan_digest",
        "profile",
        "entry_id",
        "repo_id",
        "destination",
        "anchor_path",
        "source_hash",
        "config_hash",
        "anchor_hash",
        "output_hash",
        "output",
        "parent_identity",
    )
    strings = {field: _required_string(mapping, field, "promotion plan") for field in string_fields}
    scope = mapping.get("scope")
    kind = mapping.get("kind")
    status = mapping.get("status")
    approval_path = mapping.get("approval_path")
    approval_hash = mapping.get("approval_hash")
    claims_value = mapping.get("claims")
    evidence_value = mapping.get("evidence")
    parsed_scope = _scope_from_object(scope)
    parsed_kind = _kind_from_object(kind)
    parsed_status = _status_from_object(status)
    if not (
        parsed_scope is not None
        and parsed_kind is not None
        and parsed_status is not None
        and (approval_path is None or isinstance(approval_path, str))
        and (approval_hash is None or isinstance(approval_hash, str))
        and _is_object_list(claims_value)
        and _is_object_list(evidence_value)
    ):
        raise MemoryPromotionError("promotion plan structured fields are invalid")
    claims = tuple(_claim_from_object(item) for item in claims_value)
    evidence = tuple(_evidence_from_object(item) for item in evidence_value)
    plan = PromotionPlan(
        strings["plan_digest"],
        strings["profile"],
        strings["entry_id"],
        strings["repo_id"],
        parsed_scope,
        parsed_kind,
        parsed_status,
        strings["destination"],
        strings["anchor_path"],
        strings["source_hash"],
        strings["config_hash"],
        strings["anchor_hash"],
        strings["output_hash"],
        strings["output"],
        claims,
        evidence,
        approval_path,
        approval_hash,
        strings["parent_identity"],
    )
    if _hash_json(_plan_digest_input(plan)) != plan.plan_digest:
        raise MemoryPromotionError("promotion plan digest does not match its contents")
    return plan


class MemoryPromotionService:
    """Plan and apply new-only governed documents from a selected memory entry."""

    def __init__(self, *, repo: Path, index: MemoryIndex, current_repo_id: str) -> None:
        self.repo = repo.resolve()
        self.index = index
        self.current_repo_id = current_repo_id

    def plan(self, request: PromotionRequest) -> PromotionPlan:
        """Construct a complete plan without mutating memory or repository state."""
        _validate_request(request)
        entry = self._selected_entry(request)
        source_hash = self._current_source_hash(entry)
        selected_repo_id = request.repo_id if request.repo_id is not None else self.current_repo_id
        destination_relative, output = render_promotion_output(
            self.repo, request, entry.original_text
        )
        destination = _safe_destination(self.repo, destination_relative.as_posix())
        _require_governed_destination(self.repo, destination)
        anchor = _safe_governed_file(self.repo, request.anchor_path, "promotion anchor")
        anchor_text, anchor_hash = _read_regular_text_with_hash(anchor, "promotion anchor")
        if destination.exists() or destination.is_symlink():
            raise MemoryPromotionError("promotion destination already exists")
        if not _anchor_mentions_destination(self.repo, anchor, destination, anchor_text):
            raise MemoryPromotionError("promotion anchor does not link to the proposed destination")
        evidence = _collect_evidence(self.repo, request.claims)
        output_hash = _hash_text(output)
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
            config_hash=_hash_file(self.index.config.path),
            anchor_hash=anchor_hash,
            output_hash=output_hash,
            output=output,
            claims=request.claims,
            evidence=evidence,
            approval_path=request.approval_path,
            approval_hash=approval_hash,
            parent_identity=_directory_identity(destination.parent),
        )
        return PromotionPlan(
            plan_digest=_hash_json(_plan_digest_input(unsigned_plan)),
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
        with _worktree_lock(self.repo):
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
                destination = _safe_destination(self.repo, plan.destination)
                paths = _operation_paths(self.repo, self.index.paths, operation_id, destination)
                _write_locator(self.repo, self.index.config.path, paths, plan)
                _write_stage(paths.stage, plan.output)
                stage_stat = paths.stage.stat()
                if stage_stat.st_dev != destination.parent.stat().st_dev:
                    raise MemoryPromotionRecoveryRequiredError(
                        "promotion stage is not on the destination filesystem"
                    )
                journal = _Journal(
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
                    _hash_json([asdict(item) for item in plan.evidence]),
                    plan.approval_hash,
                    plan.parent_identity,
                    None,
                    None,
                    str(self.repo),
                    None,
                )
                _write_journal(paths.journal, journal)
                try:
                    self._validate_destination_parent(plan, destination)
                    try:
                        _link_stage(paths.stage, destination)
                    except FileExistsError as exc:
                        raise MemoryPromotionError(
                            "promotion destination was created after planning"
                        ) from exc
                    _fsync_directory(destination.parent)
                    journal = journal.with_phase("file_created")
                    _write_journal(paths.journal, journal)
                    self._validate_destination_parent(plan, destination)
                    check_result = self._run_lexical_strict_check()
                    self._revalidate_plan(plan)
                    journal = journal.with_check_result(check_result)
                    _write_journal(paths.journal, journal)
                    receipt = self._insert_receipt(plan, check_result)
                    journal = journal.with_receipt(check_result, receipt.receipt_id)
                    _write_journal(paths.journal, journal)
                    _write_journal(paths.journal, journal.with_phase("committed"))
                    _validate_stage(paths.stage, journal)
                    paths.stage.unlink()
                    _fsync_directory(paths.stage.parent)
                    return receipt
                except Exception:
                    committed = self._receipt_for_digest(plan.plan_digest)
                    if committed is not None:
                        self._validate_committed_receipt(committed, plan=plan)
                        committed_journal = journal.with_receipt(
                            committed.check_result, committed.receipt_id
                        )
                        _write_journal(paths.journal, committed_journal.with_phase("committed"))
                        if paths.stage.exists():
                            _validate_stage(paths.stage, committed_journal)
                            paths.stage.unlink()
                            _fsync_directory(paths.stage.parent)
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
        approval = _safe_governed_file(self.repo, request.approval_path, "promotion approval")
        return _validate_approval(approval, output_hash, request.claims, evidence)

    def _revalidate_plan(self, plan: PromotionPlan) -> None:
        current = self._selected_entry(
            PromotionRequest(
                plan.entry_id,
                plan.scope,
                None if plan.scope == "user" else plan.repo_id,
                plan.kind,
                plan.status,
                _slug_from_destination(plan.destination),
                plan.anchor_path,
                plan.claims,
                plan.approval_path,
            )
        )
        if self._current_source_hash(current) != plan.source_hash:
            raise MemoryPromotionError("selected memory content changed since planning")
        destination = _safe_destination(self.repo, plan.destination)
        _require_governed_destination(self.repo, destination)
        expected_destination, expected_output = render_promotion_output(
            self.repo,
            PromotionRequest(
                plan.entry_id,
                plan.scope,
                None if plan.scope == "user" else plan.repo_id,
                plan.kind,
                plan.status,
                _slug_from_destination(plan.destination),
                plan.anchor_path,
                plan.claims,
                plan.approval_path,
            ),
            current.original_text,
            rendered_date=_date_from_destination(plan.destination),
        )
        if expected_destination.as_posix() != plan.destination or expected_output != plan.output:
            raise MemoryPromotionError(
                "promotion plan output is not the current canonical proposal"
            )
        if _hash_text(plan.output) != plan.output_hash:
            raise MemoryPromotionError("promotion output does not match its plan hash")
        if _hash_file(self.index.config.path) != plan.config_hash:
            raise MemoryPromotionError("memory configuration changed since planning")
        anchor = _safe_governed_file(self.repo, plan.anchor_path, "promotion anchor")
        anchor_text, anchor_hash = _read_regular_text_with_hash(anchor, "promotion anchor")
        if anchor_hash != plan.anchor_hash:
            raise MemoryPromotionError("promotion anchor changed since planning")
        if not _anchor_mentions_destination(self.repo, anchor, destination, anchor_text):
            raise MemoryPromotionError("promotion anchor no longer links to the destination")
        if _directory_identity(destination.parent) != plan.parent_identity:
            raise MemoryPromotionError("promotion destination parent changed since planning")
        current_evidence = _collect_evidence(self.repo, plan.claims)
        if current_evidence != plan.evidence:
            raise MemoryPromotionError("promotion evidence changed since planning")
        if plan.status == "active":
            if plan.approval_path is None or plan.approval_hash is None:
                raise MemoryPromotionError("active promotion approval binding is missing")
            approval = _safe_governed_file(self.repo, plan.approval_path, "promotion approval")
            approval_hash = _validate_approval(
                approval, plan.output_hash, plan.claims, plan.evidence
            )
            if approval_hash != plan.approval_hash:
                raise MemoryPromotionError("promotion approval changed since planning")

    def _validate_destination_parent(self, plan: PromotionPlan, destination: Path) -> None:
        if _directory_identity(destination.parent) != plan.parent_identity:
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
            return _receipt_from_json(row[0])
        finally:
            connection.close()

    def _validate_committed_receipt(
        self,
        receipt: PromotionReceipt,
        *,
        plan: PromotionPlan | None = None,
        journal: _Journal | None = None,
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
        destination = _safe_existing_file(self.repo, receipt.destination, "published promotion")
        if _hash_file(destination) != receipt.output_hash:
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
        _ensure_operation_directory(locator_dir)
        _validate_non_symlink_components(locator_dir)
        for locator in locator_dir.iterdir():
            if locator.suffix != ".json":
                continue
            data = _read_json_object(locator, "promotion locator")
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
            _validate_non_symlink_components(journal_path)
            journal = _read_journal(journal_path)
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
            _validate_non_symlink_components(profile_directory)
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
            destination = _safe_destination(self.repo, journal.destination)
            expected_stage = (
                destination.parent
                / ".agent-practice-docs-memory-promotion-staging"
                / f"{journal.operation_id}.stage"
            )
            if Path(journal.stage_path) != expected_stage:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion journal has an unsafe stage path"
                )
            _validate_non_symlink_components(expected_stage.parent)
            paths = _OperationPaths(locator, journal_path, expected_stage)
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
                    _write_journal(journal_path, completed_journal.with_phase("committed"))
                    if expected_stage.exists():
                        _validate_stage(expected_stage, completed_journal)
                        expected_stage.unlink()
                        _fsync_directory(expected_stage.parent)
                else:
                    if journal.phase == "committed":
                        raise MemoryPromotionRecoveryRequiredError(
                            "committed promotion journal has no receipt"
                        )
                    self._compensate(paths, journal)

    def _compensate(self, paths: _OperationPaths, journal: _Journal) -> None:
        destination = _safe_destination(self.repo, journal.destination)
        try:
            if paths.stage.exists():
                _validate_stage(paths.stage, journal)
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
                elif _hash_file(destination) != journal.output_hash:
                    raise MemoryPromotionRecoveryRequiredError(
                        "published destination hash differs from the staged file"
                    )
                else:
                    destination.unlink()
                    _fsync_directory(destination.parent)
                    removed_destination = True
            if paths.stage.exists():
                paths.stage.unlink()
                _fsync_directory(paths.stage.parent)
            if removed_destination:
                self._rebuild_governed_lexical_index()
            _write_journal(paths.journal, journal.with_phase("rolled_back"))
        except Exception as exc:
            try:
                _write_journal(paths.journal, journal.with_recovery_error(str(exc)))
            except Exception as journal_error:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion compensation failed before recovery state was durable"
                ) from journal_error
            if isinstance(exc, MemoryPromotionRecoveryRequiredError):
                raise
            raise MemoryPromotionRecoveryRequiredError("promotion compensation failed") from exc


@dataclass(frozen=True)
class _OperationPaths:
    locator: Path
    journal: Path
    stage: Path


@dataclass(frozen=True)
class _Journal:
    operation_id: str
    plan_digest: str
    destination: str
    output_hash: str
    stage_path: str
    stage_device: int
    stage_inode: int
    phase: str
    profile: str
    repo_id: str
    source_hash: str
    config_hash: str
    anchor_hash: str
    evidence_hash: str
    approval_hash: str | None
    parent_identity: str
    check_result: str | None
    receipt_id: str | None
    physical_repo: str
    recovery_error: str | None
    schema_version: int = 1

    def with_phase(self, phase: str) -> _Journal:
        return _Journal(
            self.operation_id,
            self.plan_digest,
            self.destination,
            self.output_hash,
            self.stage_path,
            self.stage_device,
            self.stage_inode,
            phase,
            self.profile,
            self.repo_id,
            self.source_hash,
            self.config_hash,
            self.anchor_hash,
            self.evidence_hash,
            self.approval_hash,
            self.parent_identity,
            self.check_result,
            self.receipt_id,
            self.physical_repo,
            self.recovery_error,
            self.schema_version,
        )

    def with_receipt(self, check_result: str, receipt_id: str) -> _Journal:
        return _Journal(
            self.operation_id,
            self.plan_digest,
            self.destination,
            self.output_hash,
            self.stage_path,
            self.stage_device,
            self.stage_inode,
            "receipt_committed",
            self.profile,
            self.repo_id,
            self.source_hash,
            self.config_hash,
            self.anchor_hash,
            self.evidence_hash,
            self.approval_hash,
            self.parent_identity,
            check_result,
            receipt_id,
            self.physical_repo,
            self.recovery_error,
            self.schema_version,
        )

    def with_check_result(self, check_result: str) -> _Journal:
        return _Journal(
            self.operation_id,
            self.plan_digest,
            self.destination,
            self.output_hash,
            self.stage_path,
            self.stage_device,
            self.stage_inode,
            "checked",
            self.profile,
            self.repo_id,
            self.source_hash,
            self.config_hash,
            self.anchor_hash,
            self.evidence_hash,
            self.approval_hash,
            self.parent_identity,
            check_result,
            self.receipt_id,
            self.physical_repo,
            self.recovery_error,
            self.schema_version,
        )

    def with_recovery_error(self, detail: str) -> _Journal:
        return _Journal(
            self.operation_id,
            self.plan_digest,
            self.destination,
            self.output_hash,
            self.stage_path,
            self.stage_device,
            self.stage_inode,
            "recovery_required",
            self.profile,
            self.repo_id,
            self.source_hash,
            self.config_hash,
            self.anchor_hash,
            self.evidence_hash,
            self.approval_hash,
            self.parent_identity,
            self.check_result,
            self.receipt_id,
            self.physical_repo,
            detail,
            self.schema_version,
        )


def _validate_request(request: PromotionRequest) -> None:
    if request.scope not in {"repo", "user", "all"}:
        raise MemoryPromotionError("promotion scope must be repo, user, or all")
    if request.scope == "user" and request.repo_id is not None:
        raise MemoryPromotionError("user promotion scope cannot include a repository id")
    if request.kind not in {"research", "spec"}:
        raise MemoryPromotionError("promotion kind must be research or spec")
    if request.status not in {"draft", "active"}:
        raise MemoryPromotionError("promotion status must be draft or active")
    if not request.slug or any(
        character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in request.slug
    ):
        raise MemoryPromotionError("promotion slug must use lowercase letters, digits, and hyphens")
    if not request.claims:
        raise MemoryPromotionError("promotion requires at least one claim")
    claim_ids = [claim.claim_id for claim in request.claims]
    if len(claim_ids) != len(set(claim_ids)) or any(not claim_id for claim_id in claim_ids):
        raise MemoryPromotionError("promotion claim ids must be nonempty and unique")
    if any(not claim.text.strip() for claim in request.claims):
        raise MemoryPromotionError("every promotion claim requires text")
    if request.status == "active" and any(not claim.evidence_paths for claim in request.claims):
        raise MemoryPromotionError("every active promotion claim requires evidence")


def _claim_from_object(value: object) -> PromotionClaim:
    mapping = _string_key_mapping(value, "promotion claim")
    if mapping is None or set(mapping) != {"claim_id", "text", "evidence_paths"}:
        raise MemoryPromotionError("promotion claim has unsupported or missing fields")
    claim_id = mapping.get("claim_id")
    text = mapping.get("text")
    evidence_paths = mapping.get("evidence_paths")
    if (
        not isinstance(claim_id, str)
        or not isinstance(text, str)
        or not _is_object_list(evidence_paths)
    ):
        raise MemoryPromotionError("promotion claim fields are invalid")
    typed_paths: list[str] = []
    for path in evidence_paths:
        if not isinstance(path, str):
            raise MemoryPromotionError("promotion evidence paths must be strings")
        typed_paths.append(path)
    return PromotionClaim(claim_id, text, tuple(typed_paths))


def _required_string(mapping: Mapping[str, object], field: str, label: str) -> str:
    value = mapping.get(field)
    if not isinstance(value, str):
        raise MemoryPromotionError(f"{label} {field} must be a string")
    return value


def _scope_from_object(value: object) -> Literal["repo", "user", "all"] | None:
    if value == "repo":
        return "repo"
    if value == "user":
        return "user"
    if value == "all":
        return "all"
    return None


def _kind_from_object(value: object) -> PromotionKind | None:
    if value == "research":
        return "research"
    if value == "spec":
        return "spec"
    return None


def _status_from_object(value: object) -> PromotionStatus | None:
    if value == "draft":
        return "draft"
    if value == "active":
        return "active"
    return None


def _evidence_from_object(value: object) -> PromotionEvidence:
    mapping = _string_key_mapping(value, "promotion evidence")
    if mapping is None or set(mapping) != {"path", "sha256"}:
        raise MemoryPromotionError("promotion evidence has unsupported or missing fields")
    path = mapping.get("path")
    sha256 = mapping.get("sha256")
    if not isinstance(path, str) or not isinstance(sha256, str):
        raise MemoryPromotionError("promotion evidence fields are invalid")
    return PromotionEvidence(path, sha256)


def _plan_digest_input(plan: PromotionPlan) -> dict[str, object]:
    return {
        "profile": plan.profile,
        "entry_id": plan.entry_id,
        "repo_id": plan.repo_id,
        "scope": plan.scope,
        "kind": plan.kind,
        "status": plan.status,
        "destination": plan.destination,
        "anchor_path": plan.anchor_path,
        "source_hash": plan.source_hash,
        "config_hash": plan.config_hash,
        "anchor_hash": plan.anchor_hash,
        "output_hash": plan.output_hash,
        "claims": [asdict(claim) for claim in plan.claims],
        "evidence": [asdict(item) for item in plan.evidence],
        "approval_path": plan.approval_path,
        "approval_hash": plan.approval_hash,
        "parent_identity": plan.parent_identity,
    }


def render_promotion_output(
    repo: Path,
    request: PromotionRequest,
    source_text: str,
    *,
    rendered_date: str | None = None,
) -> tuple[Path, str]:
    """Render the canonical governed template plus unverified promotion provenance."""
    rendered_path, scaffold = render_scaffold(
        request.kind,
        request.slug,
        date.today().isoformat() if rendered_date is None else rendered_date,
        request.status,
        repo=repo,
    )
    return rendered_path, _render_document(request, rendered_path, scaffold, source_text)


def _render_document(
    request: PromotionRequest, rendered_path: Path, scaffold: str, source_text: str
) -> str:
    if all(claim.evidence_paths for claim in request.claims):
        claim_lines = "\n".join(f"- **{claim.claim_id}:** {claim.text}" for claim in request.claims)
        evidence_section = "\n".join(
            f"- `{path}`" for claim in request.claims for path in claim.evidence_paths
        )
        provenance_statement = (
            "Its source is unverified recall; treat only the cited repository evidence as support "
            "for the claims below."
        )
    else:
        claim_lines = "\n".join(
            f"- **{claim.claim_id}:** {claim.text}"
            + (
                " _(unverified: no repository evidence was supplied)_"
                if not claim.evidence_paths
                else ""
            )
            for claim in request.claims
        )
        evidence_section = "\n".join(
            (
                "\n".join(f"- `{path}`" for path in claim.evidence_paths)
                if claim.evidence_paths
                else (
                    f"- **{claim.claim_id}:** No repository evidence was supplied; "
                    "this claim remains unverified."
                )
            )
            for claim in request.claims
        )
        if any(claim.evidence_paths for claim in request.claims):
            provenance_statement = (
                "Its source is unverified recall; treat only the cited repository evidence as "
                "support for the claims below. Claims marked unverified have no cited repository "
                "evidence."
            )
        else:
            provenance_statement = (
                "No repository evidence was supplied, so every promotion claim remains unverified."
            )
    completed_scaffold = (
        scaffold.replace("Owner: <Owner>", "Owner: memory promotion")
        .replace(
            "<when a future agent should pull this up>", "reviewing evidence-bound memory promotion"
        )
        .replace(
            "<comma-separated keywords, error strings, component names>",
            "private memory, promotion, unverified",
        )
        .replace(
            "<comma-separated keywords, component names, feature names>",
            "private memory, promotion, unverified",
        )
    )
    anchor_relative_path = posixpath.relpath(
        request.anchor_path, start=rendered_path.parent.as_posix()
    )
    completed_scaffold = completed_scaffold.replace(
        _CANONICAL_RELATES_PLACEHOLDER,
        f"- **Relates to:** [{request.anchor_path}]({anchor_relative_path})",
    )
    provenance = (
        "\n## Promotion provenance\n\n"
        f"This document was generated from scoped private memory. {provenance_statement}\n\n"
        "## Promotion claims\n\n"
        f"{claim_lines}\n\n"
        "## Promotion evidence\n\n"
        f"{evidence_section}\n\n"
        "## Source fingerprint\n\n"
        f"`{_hash_text(source_text)}`\n"
    )
    return completed_scaffold.rstrip() + provenance


def _collect_evidence(
    repo: Path, claims: Sequence[PromotionClaim]
) -> tuple[PromotionEvidence, ...]:
    paths = [path for claim in claims for path in claim.evidence_paths]
    if len(paths) != len(set(paths)):
        raise MemoryPromotionError("promotion evidence paths must be unique across claims")
    return tuple(
        PromotionEvidence(path, _hash_file(_safe_existing_file(repo, path, "promotion evidence")))
        for path in paths
    )


def _validate_approval(
    path: Path,
    output_hash: str,
    claims: Sequence[PromotionClaim],
    evidence: Sequence[PromotionEvidence],
) -> str:
    approval_bytes = _read_regular_file(path, "promotion approval")
    try:
        approval_text = approval_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MemoryPromotionError("promotion approval is not valid UTF-8") from exc
    parsed = parse_markdown(approval_text)
    metadata_status = None if parsed.metadata is None else parsed.metadata.get("status")
    agent_status = None if parsed.agent_index is None else parsed.agent_index.get("status")
    if metadata_status != "active" or agent_status != "active":
        raise MemoryPromotionError("promotion approval must be a declared active governed artifact")
    record = _approval_record(approval_text)
    if record.get("proposed_output_sha256") != output_hash:
        raise MemoryPromotionError("promotion approval output hash does not match the plan")
    approver = record.get("approver")
    expires_at = record.get("expires_at")
    if not isinstance(approver, str) or not approver.strip() or not isinstance(expires_at, str):
        raise MemoryPromotionError("promotion approval lacks approver identity or expiry")
    expiry = _parse_expiry(expires_at)
    if expiry is None or expiry <= datetime.now(timezone.utc):
        raise MemoryPromotionError("promotion approval is expired or has an unknown expiry")
    approval_claims = record.get("claims")
    if not _is_object_list(approval_claims):
        raise MemoryPromotionError("promotion approval claims must be a list")
    expected = {claim.claim_id: set(claim.evidence_paths) for claim in claims}
    observed: dict[str, set[str]] = {}
    evidence_hashes = {item.path: item.sha256 for item in evidence}
    for item in approval_claims:
        proof_claim = _string_key_mapping(item, "promotion approval claim")
        if proof_claim is None or set(proof_claim) != {"id", "evidence"}:
            raise MemoryPromotionError("promotion approval claim is malformed")
        claim_id = proof_claim.get("id")
        claim_evidence = proof_claim.get("evidence")
        if (
            not isinstance(claim_id, str)
            or claim_id in observed
            or not _is_object_list(claim_evidence)
        ):
            raise MemoryPromotionError("promotion approval claims must be unique and structured")
        seen: set[str] = set()
        for proof in claim_evidence:
            proof_binding = _string_key_mapping(proof, "promotion approval evidence")
            if proof_binding is None or set(proof_binding) != {
                "path",
                "sha256",
                "method",
                "result",
            }:
                raise MemoryPromotionError("promotion approval evidence is malformed")
            evidence_path = proof_binding.get("path")
            method = proof_binding.get("method")
            result = proof_binding.get("result")
            if (
                not isinstance(evidence_path, str)
                or proof_binding.get("sha256") != evidence_hashes.get(evidence_path)
                or not isinstance(method, str)
                or not isinstance(result, str)
                or not method.strip()
                or not result.strip()
            ):
                raise MemoryPromotionError("promotion approval evidence binding is invalid")
            seen.add(evidence_path)
        observed[claim_id] = seen
    if observed != expected:
        raise MemoryPromotionError("promotion approval does not bind every claim and evidence path")
    return hashlib.sha256(approval_bytes).hexdigest()


def _approval_record(text: str) -> Mapping[str, object]:
    if not text.startswith("---\n"):
        raise MemoryPromotionError("promotion approval requires YAML frontmatter")
    closing = text.find("\n---", 4)
    if closing < 0:
        raise MemoryPromotionError("promotion approval frontmatter is malformed")
    frontmatter = text[4:closing]
    _reject_approval_aliases(frontmatter)
    _reject_duplicate_approval_keys(frontmatter)
    raw: object = yaml.safe_load(frontmatter)
    normalized = _normalize_approval_yaml(raw)
    mapping = _string_key_mapping(normalized, "promotion approval frontmatter")
    if mapping is None:
        raise MemoryPromotionError("promotion approval frontmatter must be a mapping")
    record = _string_key_mapping(mapping.get("promotion_approval"), "promotion approval record")
    if record is None:
        raise MemoryPromotionError("promotion approval record is missing")
    if set(record) != {"proposed_output_sha256", "approver", "expires_at", "claims"}:
        raise MemoryPromotionError("promotion approval record has unsupported fields")
    return record


def _string_key_mapping(value: object, label: str) -> dict[str, object] | None:
    """Convert an untyped decoder boundary only after validating string keys."""
    if not is_json_object(value):
        return None
    return {key: item for key, item in value.items()}


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    """Narrow an external decoder's sequence boundary before consuming it."""
    return isinstance(value, list)


def _is_object_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, MappingABC)


def _normalize_approval_yaml(value: object) -> object:
    """Accept YAML's date scalars while rejecting non-JSON approval values."""
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if _is_object_list(value):
        return [_normalize_approval_yaml(item) for item in value]
    if _is_object_mapping(value):
        result: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise MemoryPromotionError("promotion approval mapping keys must be strings")
            result[key] = _normalize_approval_yaml(item)
        return result
    raise MemoryPromotionError("promotion approval includes an unsupported YAML value")


def _reject_approval_aliases(frontmatter: str) -> None:
    """Keep approval binding trees finite and literal before safe YAML loading."""
    loader: object = yaml.SafeLoader(frontmatter)
    try:
        while _loader_has_token(loader):
            token = _loader_next_token(loader)
            if isinstance(token, AliasToken):
                raise MemoryPromotionError("promotion approval YAML aliases are not supported")
    except yaml.YAMLError as exc:
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML") from exc
    finally:
        _loader_dispose(loader)


def _reject_duplicate_approval_keys(frontmatter: str) -> None:
    """Reject ambiguous YAML mappings before safe loading collapses duplicate keys."""
    loader: object = yaml.SafeLoader(frontmatter)
    try:
        document = _loader_single_node(loader)
    except yaml.YAMLError as exc:
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML") from exc
    finally:
        _loader_dispose(loader)
    if document is None or not isinstance(document, Node):
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML")
    _reject_duplicate_mapping_keys(document)


def _reject_duplicate_mapping_keys(node: Node) -> None:
    if isinstance(node, MappingNode):
        keys: set[str] = set()
        for key, value in node.value:
            if not isinstance(key, ScalarNode):
                raise MemoryPromotionError("promotion approval mapping keys must be scalars")
            if key.value in keys:
                raise MemoryPromotionError("promotion approval YAML has duplicate mapping keys")
            keys.add(key.value)
            _reject_duplicate_mapping_keys(value)
        return
    if isinstance(node, SequenceNode):
        for item in node.value:
            _reject_duplicate_mapping_keys(item)


def _loader_has_token(loader: object) -> bool:
    candidate = getattr(loader, "check_token", None)
    if not callable(candidate):
        raise MemoryPromotionError("promotion approval YAML scanner is unavailable")
    checked: object = candidate()
    if not isinstance(checked, bool):
        raise MemoryPromotionError("promotion approval YAML scanner is malformed")
    return checked


def _loader_next_token(loader: object) -> object:
    candidate = getattr(loader, "get_token", None)
    if not callable(candidate):
        raise MemoryPromotionError("promotion approval YAML scanner is unavailable")
    return candidate()


def _loader_single_node(loader: object) -> object:
    candidate = getattr(loader, "get_single_node", None)
    if not callable(candidate):
        raise MemoryPromotionError("promotion approval YAML parser is unavailable")
    return candidate()


def _loader_dispose(loader: object) -> None:
    candidate = getattr(loader, "dispose", None)
    if callable(candidate):
        candidate()


def _parse_expiry(value: str) -> datetime | None:
    if len(value) == 10:
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            return None
        return datetime.combine(parsed_date, datetime.min.time(), timezone.utc)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _safe_existing_file(repo: Path, relative: str, label: str) -> Path:
    candidate = _safe_destination(repo, relative)
    _read_regular_file(candidate, label)
    return candidate


def _safe_governed_file(repo: Path, relative: str, label: str) -> Path:
    """Require an existing regular file that discovery includes as a governed document."""
    candidate = _safe_existing_file(repo, relative, label)
    config = load_config(repo)
    discovered = {
        (repo / path).resolve()
        for path in discover_docs(
            repo,
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        )
    }
    if candidate not in discovered:
        raise MemoryPromotionError(f"{label} is not a governed document in the configured roots")
    return candidate


def _require_governed_destination(repo: Path, destination: Path) -> None:
    """Require a generated document path beneath an explicitly configured document root."""
    config = load_config(repo)
    try:
        relative = destination.relative_to(repo)
    except ValueError as exc:
        raise MemoryPromotionError("promotion destination escapes the repository") from exc
    if not any(relative == Path(root) or Path(root) in relative.parents for root in config.roots):
        raise MemoryPromotionError("promotion destination is outside configured governed roots")


def _safe_destination(repo: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or any(part in {"", ".", ".."} for part in candidate.parts):
        raise MemoryPromotionError("promotion path must be a safe repository-relative path")
    root = repo.absolute()
    result = root / candidate
    try:
        parent_descriptor = _open_directory_chain(result.parent, "promotion path")
    except MemoryPromotionError:
        raise
    try:
        final = os.stat(result.name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return result
    except OSError as exc:
        raise MemoryPromotionError("promotion destination cannot be inspected") from exc
    finally:
        os.close(parent_descriptor)
    if stat.S_ISLNK(final.st_mode):
        raise MemoryPromotionError("promotion path final component is a symlink")
    return result


def _anchor_mentions_destination(
    repo: Path, anchor: Path, destination: Path, anchor_text: str
) -> bool:
    """Require an actual non-external Markdown link to the new document path."""
    parsed = parse_markdown(anchor_text)
    for link in parsed.links:
        if link.is_external or not link.target:
            continue
        target = (anchor.parent / link.target).resolve(strict=False)
        if target == destination and (repo == target.parent or repo in target.parents):
            return True
    return False


def _slug_from_destination(destination: str) -> str:
    stem = Path(destination).stem
    return stem[11:] if len(stem) > 11 else stem


def _date_from_destination(destination: str) -> str:
    """Recover the canonical template date retained in a dated output filename."""
    name = Path(destination).name
    if len(name) < 12:
        raise MemoryPromotionError("promotion destination does not include a canonical date")
    rendered_date = name[:10]
    try:
        date.fromisoformat(rendered_date)
    except ValueError as exc:
        raise MemoryPromotionError(
            "promotion destination does not include a canonical date"
        ) from exc
    return rendered_date


def _hash_file(path: Path) -> str:
    return hashlib.sha256(_read_regular_file(path, "hashed promotion input")).hexdigest()


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _hash_json(value: object) -> str:
    return _hash_text(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def _directory_identity(path: Path) -> str:
    result = path.stat()
    return f"{result.st_dev}:{result.st_ino}"


def _operation_paths(
    repo: Path, state: MemoryStatePaths, operation_id: str, destination: Path
) -> _OperationPaths:
    locator_dir = repo / ".agent-practice-docs" / "memory-promotion-state" / "locators"
    staging_dir = destination.parent / ".agent-practice-docs-memory-promotion-staging"
    journal_dir = state.directory / "promotion-journal"
    for directory in (locator_dir, staging_dir, journal_dir):
        _ensure_operation_directory(directory)
    return _OperationPaths(
        locator_dir / f"{operation_id}.json",
        journal_dir / f"{operation_id}.json",
        staging_dir / f"{operation_id}.stage",
    )


def _open_directory_chain(path: Path, label: str) -> int:
    """Open each absolute ancestor through a no-follow directory descriptor."""
    absolute = path.absolute()
    try:
        descriptor = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise MemoryPromotionError(f"{label} root cannot be opened safely") from exc
    try:
        for part in absolute.parts[1:]:
            try:
                next_descriptor = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=descriptor,
                )
            except OSError as exc:
                raise MemoryPromotionError(
                    f"{label} contains an inaccessible or symlinked component"
                ) from exc
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _read_regular_file(path: Path, label: str) -> bytes:
    """Read exact bytes only when path, descriptor, and inode stay regular and identical."""
    try:
        parent_descriptor = _open_directory_chain(path.parent, label)
        before = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise MemoryPromotionError(f"{label} does not exist") from exc
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise MemoryPromotionError(f"{label} must be a regular non-symlink file")
    try:
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_descriptor)
    except OSError as exc:
        os.close(parent_descriptor)
        raise MemoryPromotionError(f"{label} cannot be opened safely") from exc
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_dev != before.st_dev
            or opened.st_ino != before.st_ino
        ):
            raise MemoryPromotionError(f"{label} changed while it was opened")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if after.st_dev != before.st_dev or after.st_ino != before.st_ino:
            raise MemoryPromotionError(f"{label} changed while it was read")
        return b"".join(chunks)
    except OSError as exc:
        raise MemoryPromotionError(f"{label} cannot be read safely") from exc
    finally:
        os.close(descriptor)
        os.close(parent_descriptor)


def _read_regular_text_with_hash(path: Path, label: str) -> tuple[str, str]:
    content = _read_regular_file(path, label)
    try:
        return content.decode("utf-8"), hashlib.sha256(content).hexdigest()
    except UnicodeDecodeError as exc:
        raise MemoryPromotionError(f"{label} is not valid UTF-8") from exc


def _link_stage(stage: Path, destination: Path) -> None:
    """Publish only through a verified parent directory descriptor."""
    stage_parent = _open_directory_chain(stage.parent, "promotion staging")
    try:
        destination_parent = _open_directory_chain(destination.parent, "promotion destination")
    except Exception:
        os.close(stage_parent)
        raise
    try:
        os.link(
            stage.name, destination.name, src_dir_fd=stage_parent, dst_dir_fd=destination_parent
        )
    finally:
        os.close(stage_parent)
        os.close(destination_parent)


def _ensure_operation_directory(path: Path) -> None:
    """Create or validate one private directory through no-follow descriptors."""
    absolute = path.absolute()
    descriptor = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for position, part in enumerate(absolute.parts[1:], start=1):
            final = position == len(absolute.parts) - 1
            created = False
            try:
                next_descriptor = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=descriptor,
                )
            except FileNotFoundError:
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                    created = True
                    next_descriptor = os.open(
                        part,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=descriptor,
                    )
                except OSError as exc:
                    raise MemoryPromotionRecoveryRequiredError(
                        "promotion state component cannot be created safely"
                    ) from exc
            except OSError as exc:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion state component is unsafe"
                ) from exc
            os.close(descriptor)
            descriptor = next_descriptor
            if final:
                result = os.fstat(descriptor)
                if (
                    not stat.S_ISDIR(result.st_mode)
                    or result.st_uid != os.geteuid()
                    or stat.S_IMODE(result.st_mode) != 0o700
                ):
                    raise MemoryPromotionRecoveryRequiredError(
                        "promotion state component is not private"
                    )
                if created:
                    os.fchmod(descriptor, 0o700)
        try:
            marker = os.open(
                ".nobackup",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=descriptor,
            )
        except FileExistsError:
            marker = os.open(".nobackup", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=descriptor)
            created_marker = False
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError("promotion backup marker is unsafe") from exc
        else:
            created_marker = True
        try:
            marker_stat = os.fstat(marker)
            if (
                not stat.S_ISREG(marker_stat.st_mode)
                or marker_stat.st_uid != os.geteuid()
                or marker_stat.st_nlink != 1
                or stat.S_IMODE(marker_stat.st_mode) != 0o600
            ):
                raise MemoryPromotionRecoveryRequiredError("promotion backup marker is unsafe")
            if created_marker:
                os.fchmod(marker, 0o600)
        finally:
            os.close(marker)
    finally:
        os.close(descriptor)


def _validate_non_symlink_components(path: Path) -> None:
    """Reject symlink substitution in every existing component of a recovery path."""
    absolute = path.absolute()
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        try:
            result = current.lstat()
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError(
                "promotion recovery path component cannot be inspected"
            ) from exc
        if stat.S_ISLNK(result.st_mode):
            raise MemoryPromotionRecoveryRequiredError(
                "promotion recovery path contains a symlink component"
            )


def _write_locator(
    repo: Path, config_path: Path, paths: _OperationPaths, plan: PromotionPlan
) -> None:
    _atomic_json(
        paths.locator,
        {
            "operation_id": paths.locator.stem,
            "profile": plan.profile,
            "repo": str(repo),
            "journal_path": str(paths.journal),
            "profile_directory": str(paths.journal.parent.parent),
            "database": str(paths.journal.parent.parent / "index.sqlite"),
            "lock": str(paths.journal.parent.parent / "index.lock"),
            "config_path": str(config_path),
            "plan_digest": plan.plan_digest,
            "source_hash": plan.source_hash,
            "config_hash": plan.config_hash,
            "anchor_hash": plan.anchor_hash,
            "evidence_hash": _hash_json([asdict(item) for item in plan.evidence]),
            "approval_hash": plan.approval_hash,
            "parent_identity": plan.parent_identity,
        },
    )


def _write_journal(path: Path, journal: _Journal) -> None:
    _atomic_json(path, asdict(journal))


def _write_stage(path: Path, output: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(output)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        if path.exists() or path.is_symlink():
            path.unlink()
        raise
    os.chmod(path, 0o600)
    _fsync_directory(path.parent)


def _validate_stage(path: Path, journal: _Journal) -> None:
    """Prove a removable stage path still names this operation's output inode."""
    try:
        result = path.lstat()
    except OSError as exc:
        raise MemoryPromotionRecoveryRequiredError("promotion staging file is unavailable") from exc
    if (
        stat.S_ISLNK(result.st_mode)
        or not stat.S_ISREG(result.st_mode)
        or result.st_dev != journal.stage_device
        or result.st_ino != journal.stage_inode
        or _hash_file(path) != journal.output_hash
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion staging file identity changed")


def _atomic_json(path: Path, value: object) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
        _fsync_directory(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def _read_json_object(path: Path, label: str) -> Mapping[str, object]:
    parent_descriptor = _open_directory_chain(path.parent, label)
    try:
        before = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if (
            stat.S_ISLNK(before.st_mode)
            or not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_nlink != 1
        ):
            raise MemoryPromotionRecoveryRequiredError(f"{label} is unsafe")
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_descriptor)
    except OSError as exc:
        os.close(parent_descriptor)
        raise MemoryPromotionRecoveryRequiredError(f"cannot read {label}") from exc
    try:
        opened = os.fstat(descriptor)
        if opened.st_dev != before.st_dev or opened.st_ino != before.st_ino:
            raise MemoryPromotionRecoveryRequiredError(f"{label} changed while it was opened")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if after.st_dev != before.st_dev or after.st_ino != before.st_ino:
            raise MemoryPromotionRecoveryRequiredError(f"{label} changed while it was read")
        decoded: object = json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MemoryPromotionRecoveryRequiredError(f"cannot read {label}") from exc
    finally:
        os.close(descriptor)
        os.close(parent_descriptor)
    mapping = _string_key_mapping(decoded, label)
    if mapping is None:
        raise MemoryPromotionRecoveryRequiredError(f"{label} is malformed")
    return mapping


def _read_journal(path: Path) -> _Journal:
    data = _read_json_object(path, "promotion journal")
    version = data.get("schema_version")
    if version != 1:
        raise MemoryPromotionRecoveryRequiredError(
            "promotion journal has an unsupported or missing schema version"
        )
    fields = (
        "operation_id",
        "plan_digest",
        "destination",
        "output_hash",
        "stage_path",
        "phase",
        "profile",
        "repo_id",
        "source_hash",
        "config_hash",
        "anchor_hash",
        "evidence_hash",
        "parent_identity",
        "physical_repo",
    )
    values = tuple(data.get(field) for field in fields)
    device = data.get("stage_device")
    inode = data.get("stage_inode")
    if (
        not all(isinstance(value, str) for value in values)
        or not isinstance(device, int)
        or not isinstance(inode, int)
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion journal is malformed")
    (
        operation_id,
        plan_digest,
        destination,
        output_hash,
        stage_path,
        phase,
        profile,
        repo_id,
        source_hash,
        config_hash,
        anchor_hash,
        evidence_hash,
        parent_identity,
        physical_repo,
    ) = values
    if not (
        isinstance(operation_id, str)
        and isinstance(plan_digest, str)
        and isinstance(destination, str)
        and isinstance(output_hash, str)
        and isinstance(stage_path, str)
        and isinstance(phase, str)
        and isinstance(profile, str)
        and isinstance(repo_id, str)
        and isinstance(source_hash, str)
        and isinstance(config_hash, str)
        and isinstance(anchor_hash, str)
        and isinstance(evidence_hash, str)
        and isinstance(parent_identity, str)
        and isinstance(physical_repo, str)
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion journal is malformed")
    if phase not in {
        "prepared",
        "file_created",
        "checked",
        "receipt_committed",
        "committed",
        "rolled_back",
        "recovery_required",
    }:
        raise MemoryPromotionRecoveryRequiredError("promotion journal has an unsupported phase")
    approval_hash = data.get("approval_hash")
    check_result = data.get("check_result")
    receipt_id = data.get("receipt_id")
    recovery_error = data.get("recovery_error")
    if (
        approval_hash is not None
        and not isinstance(approval_hash, str)
        or check_result is not None
        and not isinstance(check_result, str)
        or receipt_id is not None
        and not isinstance(receipt_id, str)
        or recovery_error is not None
        and not isinstance(recovery_error, str)
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion journal is malformed")
    if phase == "checked" and (not isinstance(check_result, str) or not check_result):
        raise MemoryPromotionRecoveryRequiredError(
            "checked promotion journal has no strict-check result"
        )
    if phase in {"receipt_committed", "committed"} and (
        not isinstance(check_result, str)
        or not check_result
        or not isinstance(receipt_id, str)
        or not receipt_id
    ):
        raise MemoryPromotionRecoveryRequiredError(
            "receipted promotion journal has incomplete receipt bindings"
        )
    if phase == "recovery_required" and (not isinstance(recovery_error, str) or not recovery_error):
        raise MemoryPromotionRecoveryRequiredError(
            "recovery-required promotion journal has no recovery error"
        )
    return _Journal(
        operation_id,
        plan_digest,
        destination,
        output_hash,
        stage_path,
        device,
        inode,
        phase,
        profile,
        repo_id,
        source_hash,
        config_hash,
        anchor_hash,
        evidence_hash,
        approval_hash,
        parent_identity,
        check_result,
        receipt_id,
        physical_repo,
        recovery_error,
        1,
    )


def _receipt_from_json(value: str) -> PromotionReceipt:
    raw: object = json.loads(value)
    mapping = _string_key_mapping(raw, "promotion receipt")
    if mapping is None:
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    evidence_raw = mapping.get("evidence")
    if not _is_object_list(evidence_raw):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt evidence is malformed")
    evidence: list[PromotionEvidence] = []
    for item in evidence_raw:
        evidence_item = _string_key_mapping(item, "promotion receipt evidence")
        if evidence_item is None:
            raise MemoryPromotionRecoveryRequiredError("promotion receipt evidence is malformed")
        path = evidence_item.get("path")
        sha256 = evidence_item.get("sha256")
        if not isinstance(path, str) or not isinstance(sha256, str):
            raise MemoryPromotionRecoveryRequiredError("promotion receipt evidence is malformed")
        evidence.append(PromotionEvidence(path, sha256))
    required_strings = (
        "receipt_id",
        "plan_digest",
        "destination",
        "output_hash",
        "source_hash",
        "check_result",
    )
    if any(not isinstance(mapping.get(key), str) for key in required_strings) or not isinstance(
        mapping.get("committed_ns"), int
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    approval_hash = mapping.get("approval_hash")
    if approval_hash is not None and not isinstance(approval_hash, str):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    receipt_id = mapping.get("receipt_id")
    plan_digest = mapping.get("plan_digest")
    destination = mapping.get("destination")
    output_hash = mapping.get("output_hash")
    source_hash = mapping.get("source_hash")
    check_result = mapping.get("check_result")
    committed_ns = mapping.get("committed_ns")
    if not (
        isinstance(receipt_id, str)
        and isinstance(plan_digest, str)
        and isinstance(destination, str)
        and isinstance(output_hash, str)
        and isinstance(source_hash, str)
        and isinstance(check_result, str)
        and isinstance(committed_ns, int)
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    return PromotionReceipt(
        receipt_id,
        plan_digest,
        destination,
        output_hash,
        source_hash,
        tuple(evidence),
        approval_hash,
        check_result,
        committed_ns,
    )


@contextmanager
def _worktree_lock(repo: Path) -> Generator[None]:
    directory = _open_worktree_agent_practice_docs_directory(repo)
    try:
        descriptor = os.open(
            "memory-promotion.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
    except OSError as exc:
        os.close(directory)
        raise MemoryPromotionRecoveryRequiredError("promotion worktree lock is unsafe") from exc
    try:
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_nlink != 1
            or stat.S_IMODE(metadata.st_mode) != 0o600
        ):
            raise MemoryPromotionRecoveryRequiredError("promotion worktree lock is unsafe")
        deadline = time.monotonic() + 5.0
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise MemoryPromotionError("memory promotion worktree lock is busy") from exc
                time.sleep(0.05)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
        os.close(directory)


def _open_worktree_agent_practice_docs_directory(repo: Path) -> int:
    """Open or create the repository control directory without following a substitution."""
    repository = _open_directory_chain(repo, "promotion repository")
    try:
        try:
            return os.open(
                ".agent-practice-docs",
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=repository,
            )
        except FileNotFoundError:
            try:
                os.mkdir(".agent-practice-docs", 0o755, dir_fd=repository)
                return os.open(
                    ".agent-practice-docs",
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=repository,
                )
            except OSError as exc:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion worktree control directory is unsafe"
                ) from exc
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError(
                "promotion worktree control directory is unsafe"
            ) from exc
    finally:
        os.close(repository)


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
