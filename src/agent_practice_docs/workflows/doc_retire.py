from __future__ import annotations

import json
import re
import shutil
import subprocess
import unicodedata
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path
from typing import cast

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.parse import ParsedDoc, metadata_span, parse_markdown
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_operations_dir,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.core.type_defs import JsonObject, JsonValue
from agent_practice_docs.index.db_baseline import DbBaseline
from agent_practice_docs.index.indexer import build_index, resolve_evidence_target
from agent_practice_docs.index.infer import infer_attrs
from agent_practice_docs.index.operation_txn import (
    InverseOperation,
    ManifestOperation,
    OperationTransactionManifest,
    capture_manifest_operation,
)
from agent_practice_docs.workflows.checks import has_blocking, list_issues
from agent_practice_docs.workflows.index_health import build_index_health
from agent_practice_docs.workflows.plan_identity import (
    WriteSetFingerprint,
    compute_config_fingerprint,
    compute_plan_id,
    current_git_head,
    fingerprint_write_set,
)
from agent_practice_docs.workflows.refactor_refs import scan_references

_DEAD_STATUSES = {"retired", "superseded", "abandoned", "obsolete-or-exploratory"}
_RETIREMENT_SIGNALS = _DEAD_STATUSES | {"implemented"}
# Kinds that retire through the promote-to-architecture-then-tombstone profile:
# a fully-implemented spec OR plan promotes its durable content into a
# replacement architecture doc before tombstoning. Plan handling is additive;
# the spec branch is preserved byte-for-byte.
_PROMOTION_KINDS = frozenset({"spec", "plan"})
_BROAD_REFERENCE_INCLUDE = ["*.md", "**/*.md"]
_STATUS_ROW_RE = re.compile(
    r"^(?P<prefix>[ \t]*[-*][ \t]+\*\*Status:\*\*[ \t]*)(?P<status>.+?)(?P<suffix>[ \t]*)$",
    re.IGNORECASE | re.MULTILINE,
)
_FRONTMATTER_STATUS_ROW_RE = re.compile(
    r"^(?P<prefix>[ \t]*status:[ \t]*)(?P<status>.+?)(?P<suffix>[ \t]*)$",
    re.IGNORECASE | re.MULTILINE,
)
_HEADING_RE = re.compile(r"^(?P<marks>#{1,6})[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$")
_LINK_TARGET_RE = re.compile(r"\[[^\]]+\]\((?P<target>[^)\s]+)(?:\s+['\"][^)]*['\"])?\)")
_EXTERNAL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)


class DocRetireError(RuntimeError):
    pass


class ApplyConfirmationError(DocRetireError):
    pass


class StrictCheckFailed(DocRetireError):
    pass


class PlanChangedError(DocRetireError):
    def __init__(self, reasons: Sequence[str]) -> None:
        self.reasons = tuple(reasons)
        super().__init__(f"plan identity inputs changed: {', '.join(self.reasons)}")


class RetentionAction(str, Enum):
    KEEP_CURRENT = "keep_current"
    MOVE_ONLY = "move_only"
    RETIRE_KEEP_FILE = "retire_keep_file"
    RETIRE_WITH_DECISION = "retire_with_decision"
    DELETE_AFTER_RETIREMENT = "delete_after_retirement"
    DEFER = "defer"
    REQUIRES_OWNER_DECISION = "requires_owner_decision"


_APPLYABLE_ACTIONS = frozenset(
    {
        RetentionAction.MOVE_ONLY,
        RetentionAction.RETIRE_KEEP_FILE,
        RetentionAction.RETIRE_WITH_DECISION,
        RetentionAction.DELETE_AFTER_RETIREMENT,
    }
)

# Keep-file retirements leave the source resolvable at its original path
# forever (only tombstoned in place), so no inbound reference to it ever needs
# rewriting -- doing so would only make otherwise-accurate prose, including
# historical prose, read false. All of a keep-file item's inbound references
# are therefore report-only. Move and delete retire the path itself, so their
# references genuinely need rewriting to avoid dangling links.
_KEEP_FILE_ACTIONS = frozenset(
    {
        RetentionAction.RETIRE_KEEP_FILE,
        RetentionAction.RETIRE_WITH_DECISION,
    }
)
# Automated retirement never rewrites these context docs on a keep-file
# action: they are point-in-time, human-curated records, and mechanically
# splicing them is exactly what "automated" should not do. Move and delete
# retire the target path itself, so these docs' inbound references to it are
# rewritten like any other source -- only the keep-file exclusion above (which
# already covers every source, these three included) applies to them.
_NO_AUTOMATED_REWRITE_CONTEXT_DOCS = frozenset(
    {
        "docs/context/decisions.md",
        "docs/context/intent-map.md",
        "docs/context/current-state.md",
    }
)
# Archived docs are frozen history: this repo's own discovery config excludes
# them from indexing, and apply must not silently mutate them either, no
# matter which action retires their link target.
_ARCHIVE_PREFIX = "docs/_archive/"


@dataclass(frozen=True)
class WorktreeState:
    clean: bool
    isolated: bool
    detail: str


@dataclass(frozen=True)
class RetirementRequest:
    path: str
    target_status: str | None = None
    replacement: str | None = None
    delete: bool = False
    move_to: str | None = None
    decision: str | None = None
    residual_intent: str | None = None


class RetirementRequestError(DocRetireError):
    """A JSON candidate object could not be parsed into a RetirementRequest.

    Raised by both the CLI (``--candidates-file``) and the MCP
    ``agent_practice_docs_doc_retirer_plan``/``agent_practice_docs_doc_retirer_apply`` tools, so a
    mistyped or unknown field name fails loudly with the same message on
    either surface instead of being silently dropped.
    """


# Every field RetirementRequest accepts. Any other key in a candidate object
# is a mistyped field name, not an extension point -- reject it rather than
# silently ignoring it (that silent drop is exactly the bug this guards).
_RETIREMENT_REQUEST_FIELDS = frozenset(
    {"path", "target_status", "replacement", "delete", "move_to", "decision", "residual_intent"}
)


def _retirement_request_optional_str(value: object, *, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RetirementRequestError(f"retirement request field {field!r} must be a string")
    return value


def retirement_request_from_json(raw: Mapping[str, object]) -> RetirementRequest:
    """Parse one candidate JSON object into a RetirementRequest.

    Shared by the CLI's ``--candidates-file`` and the MCP tools' ``candidates``
    argument, so both surfaces validate and error identically.
    """
    unknown_fields = sorted(set(raw) - _RETIREMENT_REQUEST_FIELDS)
    if unknown_fields:
        raise RetirementRequestError(
            f"retirement request has unknown field(s): {', '.join(unknown_fields)}"
        )
    path = raw.get("path")
    if not isinstance(path, str) or not path:
        raise RetirementRequestError("retirement request requires path")
    delete = raw.get("delete", False)
    if not isinstance(delete, bool):
        raise RetirementRequestError("retirement request field 'delete' must be a boolean")
    return RetirementRequest(
        path=path,
        target_status=_retirement_request_optional_str(
            raw.get("target_status"), field="target_status"
        ),
        replacement=_retirement_request_optional_str(raw.get("replacement"), field="replacement"),
        delete=delete,
        move_to=_retirement_request_optional_str(raw.get("move_to"), field="move_to"),
        decision=_retirement_request_optional_str(raw.get("decision"), field="decision"),
        residual_intent=_retirement_request_optional_str(
            raw.get("residual_intent"), field="residual_intent"
        ),
    )


def retirement_requests_from_json(
    candidates: Sequence[Mapping[str, object]] | None,
) -> list[RetirementRequest]:
    """Parse a list of candidate JSON objects into RetirementRequests."""
    if candidates is None:
        return []
    return [retirement_request_from_json(candidate) for candidate in candidates]


@dataclass(frozen=True)
class IndexHealthSnapshot:
    db_baseline: DbBaseline
    missing_db_only_docs: tuple[str, ...]
    checked_before_rebuild: bool = True


@dataclass(frozen=True)
class RetainedKnowledge:
    title: str | None
    kind: str | None
    status: str | None
    owner: str | None
    search_terms: tuple[str, ...]
    evidence_paths: tuple[str, ...]
    replacement: str | None
    residual_intent: str | None
    sections: Mapping[str, str]
    headings: tuple[str, ...]


@dataclass(frozen=True)
class InboundReference:
    source_path: str
    byte_start: int
    byte_end: int
    raw_target: str
    resolved_repo_path: str
    target_kind: str
    replacement_text: str | None
    rewrite_target_exists: bool


@dataclass(frozen=True)
class ReportOnlyDoc:
    path: str
    reason: str


@dataclass(frozen=True)
class ReportOnlyReference:
    source_path: str
    target_path: str
    source_line: int
    reason: str


@dataclass(frozen=True)
class PlanItem:
    path: str
    action: RetentionAction
    request: RetirementRequest
    retained_knowledge: RetainedKnowledge
    inbound_references: tuple[InboundReference, ...]
    blockers: tuple[str, ...]
    owner_decision_reasons: tuple[str, ...]


@dataclass(frozen=True)
class RetirementPlan:
    plan_id: str
    repo_root: str
    git_head: str
    config_fingerprint: str
    db_baseline: DbBaseline
    index_health: IndexHealthSnapshot
    candidate_filters: JsonObject
    operations: tuple[JsonObject, ...]
    destinations: tuple[str, ...]
    write_set_paths: tuple[str, ...]
    write_set: tuple[WriteSetFingerprint, ...]
    items: tuple[PlanItem, ...]
    report_only: tuple[ReportOnlyDoc, ...]
    report_only_references: tuple[ReportOnlyReference, ...]


@dataclass(frozen=True)
class ApplyResult:
    plan_id: str
    manifest: OperationTransactionManifest
    reindexed: bool
    strict_checked: bool


@dataclass(frozen=True)
class _DocSnapshot:
    path: str
    text: str
    parsed: ParsedDoc
    title: str | None
    kind: str | None
    status: str | None
    owner: str | None
    search_terms: tuple[str, ...]
    evidence_paths: tuple[str, ...]


@dataclass(frozen=True)
class _FileBackup:
    rel_path: str
    existed: bool
    data: bytes | None


class _FileTransaction:
    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._transaction_id = f"doc-retire-{uuid.uuid4().hex}"
        ensure_agent_practice_docs_dir(repo_root)
        self._operations_dir = validate_operations_dir(repo_root)
        self._tx_dir = self._operations_dir / self._transaction_id
        self._backups: dict[str, _FileBackup] = {}
        self._manifest_operations: list[ManifestOperation] = []

    @property
    def transaction_id(self) -> str:
        return self._transaction_id

    def write_text(self, rel_path: str, text: str, *, action: str) -> None:
        self._snapshot(rel_path, action=action)
        _atomic_write_bytes(self._repo_root, rel_path, text.encode("utf-8"))

    def delete(self, rel_path: str) -> None:
        self._snapshot(rel_path, action="delete")
        destination = validate_destination_path(self._repo_root, rel_path)
        if destination.exists():
            destination.unlink()

    def move(self, source: str, destination: str) -> None:
        self._snapshot(source, action="move")
        self._snapshot(destination, action="move")
        source_path = validate_source_path(self._repo_root, source)
        destination_path = validate_destination_path(self._repo_root, destination)
        if destination_path.exists():
            raise ApplyConfirmationError(f"move destination already exists: {destination}")
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source_path), str(destination_path))

    def rollback(self) -> None:
        for backup in reversed(tuple(self._backups.values())):
            destination = validate_destination_path(self._repo_root, backup.rel_path)
            if backup.existed:
                if backup.data is None:
                    raise DocRetireError(f"missing rollback data for {backup.rel_path}")
                _atomic_write_bytes(self._repo_root, backup.rel_path, backup.data)
            elif destination.exists():
                destination.unlink()

    def manifest(
        self, phase: str, *, rollback_result: str | None = None
    ) -> OperationTransactionManifest:
        return OperationTransactionManifest(
            transaction_id=self._transaction_id,
            phase=phase,
            operations=tuple(self._manifest_operations),
            rollback_result=rollback_result,
            manual_recovery_note=(
                "Restore backup paths listed in operations before retrying."
                if rollback_result not in {None, "not_needed"}
                else None
            ),
        )

    def write_manifest(
        self,
        phase: str,
        *,
        rollback_result: str | None = None,
    ) -> OperationTransactionManifest:
        manifest = self.manifest(phase, rollback_result=rollback_result)
        manifest_rel = f".agent-practice-docs/operations/{self._transaction_id}/manifest.json"
        _atomic_write_bytes(
            self._repo_root,
            manifest_rel,
            json.dumps(manifest.to_dict(), indent=2, sort_keys=True).encode("utf-8"),
        )
        return manifest

    def _snapshot(self, rel_path: str, *, action: str) -> None:
        normalized = validate_repo_relative_path(rel_path)
        if normalized in self._backups:
            return

        destination = validate_destination_path(self._repo_root, normalized)
        existed = destination.exists()
        data = destination.read_bytes() if existed and destination.is_file() else None
        self._backups[normalized] = _FileBackup(
            rel_path=normalized,
            existed=existed,
            data=data,
        )

        backup_rel: str | None = None
        if data is not None:
            backup_rel = f".agent-practice-docs/operations/{self._transaction_id}/{normalized}"
            _atomic_write_bytes(self._repo_root, backup_rel, data)

        self._manifest_operations.append(
            capture_manifest_operation(
                repo_root=self._repo_root,
                action=action,
                source=normalized,
                destination=normalized,
                inverse=InverseOperation(
                    action="restore" if existed else "remove",
                    source=backup_rel,
                    destination=normalized,
                ),
                backup_path=backup_rel,
                preimage_path="destination",
            )
        )


class DocRetireService:
    def __init__(
        self,
        *,
        repo_root: Path,
        db_path: Path | None = None,
        config_loader: Callable[[Path], Config] = load_config,
        index_health_fn: Callable[[Path, Config, Path], IndexHealthSnapshot] | None = None,
        reindex_fn: Callable[[Path, Path], None] | None = None,
        strict_check_fn: Callable[[Path], None] | None = None,
        worktree_state_fn: Callable[[Path], WorktreeState] | None = None,
        git_head_fn: Callable[[Path], str] = current_git_head,
    ) -> None:
        self.repo_root = repo_root.resolve()
        self.db_path = _normalize_db_path(self.repo_root, db_path)
        self._config_loader = config_loader
        self._index_health_fn = index_health_fn or _default_index_health
        self._reindex_fn = reindex_fn
        self._strict_check_fn = strict_check_fn
        self._worktree_state_fn = worktree_state_fn or _default_worktree_state
        self._git_head_fn = git_head_fn

    def plan(
        self,
        *,
        candidates: Sequence[RetirementRequest] | None = None,
        include_stale: bool = False,
    ) -> RetirementPlan:
        config = self._config_loader(self.repo_root)
        health = self._index_health_fn(self.repo_root, config, self.db_path)
        docs = self._read_docs(config)
        reference_source_paths = self._reference_source_paths(config)
        worktree = self._worktree_state_fn(self.repo_root)
        report_only: list[ReportOnlyDoc] = []
        requested_candidates = tuple(_normalize_request(request) for request in candidates or ())
        requests = list(requested_candidates)
        requested_paths = {request.path for request in requests}

        stale_paths = sorted(
            path
            for path, snapshot in docs.items()
            if snapshot.status == "stale" and path not in requested_paths
        )
        if include_stale:
            requests.extend(
                RetirementRequest(path=path, target_status="stale", delete=False)
                for path in stale_paths
            )
        else:
            report_only.extend(ReportOnlyDoc(path=path, reason="stale") for path in stale_paths)

        items = tuple(
            self._plan_item(
                request=request,
                docs=docs,
                reference_source_paths=reference_source_paths,
                worktree=worktree,
            )
            for request in requests
        )
        operations = _plan_operations(items)
        destinations = _plan_destinations(items)
        write_set_paths = _plan_write_set_paths(items)
        report_only_references = self._report_only_references(items)
        candidate_filters = _candidate_filters_payload(
            include_stale=include_stale,
            requested_candidates=requested_candidates,
            expanded_candidates=requests,
        )
        head = self._git_head_fn(self.repo_root)
        write_set = fingerprint_write_set(self.repo_root, write_set_paths)
        plan_id = compute_plan_id(
            repo_root=self.repo_root,
            config=config,
            db_baseline=health.db_baseline,
            candidate_filters=candidate_filters,
            operations=operations,
            destinations=destinations,
            write_set_paths=write_set_paths,
            git_head=head,
        )

        return RetirementPlan(
            plan_id=plan_id,
            repo_root=str(self.repo_root),
            git_head=head,
            config_fingerprint=compute_config_fingerprint(config),
            db_baseline=health.db_baseline,
            index_health=health,
            candidate_filters=candidate_filters,
            operations=operations,
            destinations=destinations,
            write_set_paths=write_set_paths,
            write_set=write_set,
            items=items,
            report_only=tuple(report_only),
            report_only_references=report_only_references,
        )

    def apply(
        self,
        plan: RetirementPlan,
        *,
        apply: bool,
        confirm: bool,
        reviewed_plan_id: str,
    ) -> ApplyResult:
        if not apply:
            raise ApplyConfirmationError("apply=True is required")
        if not confirm:
            raise ApplyConfirmationError("confirm=True is required")
        if reviewed_plan_id != plan.plan_id:
            raise ApplyConfirmationError("reviewed_plan_id must match plan.plan_id")
        self._assert_plan_current(plan)
        unresolved = [
            item.path
            for item in plan.items
            if item.action in {RetentionAction.DEFER, RetentionAction.REQUIRES_OWNER_DECISION}
        ]
        if unresolved:
            raise ApplyConfirmationError(
                "plan contains unresolved items: " + ", ".join(sorted(unresolved))
            )

        tx = _FileTransaction(self.repo_root)
        manifest = tx.manifest("initialized")
        try:
            for item in plan.items:
                if item.action not in _APPLYABLE_ACTIONS:
                    continue
                if item.action is RetentionAction.MOVE_ONLY:
                    self._apply_reference_updates(tx, item)
                    self._apply_move(tx, item)
                    continue
                self._apply_reference_updates(tx, item)
                if item.action is RetentionAction.DELETE_AFTER_RETIREMENT:
                    self._append_decision(tx, item, plan.plan_id)
                    tx.delete(item.path)
                else:
                    self._apply_retired_tombstone(tx, item, plan.plan_id)
                if item.action is RetentionAction.RETIRE_WITH_DECISION:
                    self._append_decision(tx, item, plan.plan_id)

            tx.write_manifest("prepared")
            self._run_reindex()
            self._run_strict_check()
            manifest = tx.write_manifest("committed", rollback_result="not_needed")
        except Exception as exc:
            rollback_error: Exception | None = None
            try:
                tx.rollback()
                self._run_reindex()
            except Exception as rollback_exc:
                rollback_error = rollback_exc

            if rollback_error is None:
                tx.write_manifest("rolled_back", rollback_result="success")
            else:
                tx.write_manifest("rollback_failed", rollback_result="failed")

            if rollback_error is not None:
                raise DocRetireError(f"{exc}; rollback reindex failed: {rollback_error}") from exc
            raise
        return ApplyResult(
            plan_id=plan.plan_id,
            manifest=manifest,
            reindexed=True,
            strict_checked=True,
        )

    def _read_docs(self, config: Config) -> dict[str, _DocSnapshot]:
        docs: dict[str, _DocSnapshot] = {}
        for rel_path in discover_docs(
            self.repo_root,
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        ):
            rel = rel_path.as_posix()
            path = validate_source_path(self.repo_root, rel)
            text = path.read_text(encoding="utf-8", errors="replace")
            parsed = parse_markdown(text)
            docs[rel] = _snapshot_from_parsed(
                repo_root=self.repo_root,
                rel_path=rel,
                text=text,
                parsed=parsed,
                config=config,
            )
        return docs

    def _reference_source_paths(self, config: Config) -> tuple[str, ...]:
        rel_paths = discover_docs(
            self.repo_root,
            ["."],
            config.mode,
            include=_BROAD_REFERENCE_INCLUDE,
            include_untracked=True,
            exclude=[],
        )
        return tuple(path.as_posix() for path in rel_paths)

    def _plan_item(
        self,
        *,
        request: RetirementRequest,
        docs: Mapping[str, _DocSnapshot],
        reference_source_paths: Sequence[str],
        worktree: WorktreeState,
    ) -> PlanItem:
        snapshot = docs.get(request.path)
        if snapshot is None:
            retained = RetainedKnowledge(
                title=None,
                kind=None,
                status=None,
                owner=None,
                search_terms=(),
                evidence_paths=(),
                replacement=request.replacement,
                residual_intent=request.residual_intent,
                sections={},
                headings=(),
            )
            return PlanItem(
                path=request.path,
                action=RetentionAction.DEFER,
                request=request,
                retained_knowledge=retained,
                inbound_references=self._scan_inbound_references(
                    reference_source_paths,
                    target_path=request.path,
                    replacement=_reference_rewrite_target(request, None),
                ),
                blockers=("source_missing",),
                owner_decision_reasons=(),
            )

        retained = _retained_knowledge(snapshot, request)
        inbound = self._scan_inbound_references(
            reference_source_paths,
            target_path=request.path,
            replacement=_reference_rewrite_target(request, snapshot),
        )
        blockers = list(_reference_blockers(request, inbound))
        owner_reasons: list[str] = []

        if _replacement_missing(self.repo_root, request, snapshot):
            blockers.append("replacement_missing")
        if _deletion_lacks_retained_evidence(request, snapshot):
            blockers.append("missing_retained_evidence")

        if snapshot.status == "stale" and request.target_status == "stale":
            owner_reasons.append("stale_requires_owner_review")

        if snapshot.kind in _PROMOTION_KINDS and _is_retirement_signal(request, snapshot):
            blockers.extend(_promotion_blockers(snapshot, worktree))
            if (
                request.target_status == "implemented"
                and request.replacement is None
                and not snapshot.evidence_paths
            ):
                owner_reasons.append("missing_replacement_evidence")

        action = _retention_action(
            request=request,
            snapshot=snapshot,
            blockers=blockers,
            owner_decision_reasons=owner_reasons,
        )
        return PlanItem(
            path=request.path,
            action=action,
            request=request,
            retained_knowledge=retained,
            inbound_references=inbound,
            blockers=tuple(dict.fromkeys(blockers)),
            owner_decision_reasons=tuple(dict.fromkeys(owner_reasons)),
        )

    def _scan_inbound_references(
        self,
        source_paths: Sequence[str],
        *,
        target_path: str,
        replacement: str | None,
    ) -> tuple[InboundReference, ...]:
        replacements = {target_path: replacement} if replacement is not None else {}
        rewrite_target_exists = (
            replacement is not None
            and validate_destination_path(self.repo_root, replacement).is_file()
        )
        inbound: list[InboundReference] = []
        for source_path in sorted(set(source_paths)):
            if source_path == target_path:
                continue
            # The replacement doc commonly links the doc it supersedes; rewriting
            # that link would turn it into a self-link pointing at the replacement.
            if replacement is not None and source_path == replacement:
                continue
            occurrences = scan_references(
                self.repo_root,
                source_path,
                replacements=replacements,
            )
            for occurrence in occurrences:
                if occurrence.resolved_repo_path != target_path:
                    continue
                inbound.append(
                    InboundReference(
                        source_path=occurrence.source_path,
                        byte_start=occurrence.byte_start,
                        byte_end=occurrence.byte_end,
                        raw_target=occurrence.raw_target,
                        resolved_repo_path=target_path,
                        target_kind=occurrence.target_kind,
                        replacement_text=occurrence.replacement_text,
                        rewrite_target_exists=rewrite_target_exists,
                    )
                )
        return tuple(inbound)

    def _report_only_references(self, items: Sequence[PlanItem]) -> tuple[ReportOnlyReference, ...]:
        references: list[ReportOnlyReference] = []
        for item in items:
            excluded = _excluded_reference_sources(item)
            for reference in item.inbound_references:
                if reference.source_path not in excluded:
                    continue
                references.append(
                    ReportOnlyReference(
                        source_path=reference.source_path,
                        target_path=reference.resolved_repo_path,
                        source_line=self._source_line_for_byte(
                            reference.source_path,
                            reference.byte_start,
                        ),
                        reason=_exclusion_reason(item, reference.source_path),
                    )
                )
        return tuple(references)

    def _source_line_for_byte(self, source_path: str, byte_start: int) -> int:
        path = validate_source_path(self.repo_root, source_path)
        data = path.read_bytes()
        return data[:byte_start].count(b"\n") + 1

    def _assert_plan_current(self, plan: RetirementPlan) -> None:
        reasons: list[str] = []
        config = self._config_loader(self.repo_root)
        db_baseline = self._index_health_fn(self.repo_root, config, self.db_path).db_baseline
        write_set = fingerprint_write_set(self.repo_root, plan.write_set_paths)
        expected_operations = _plan_operations(plan.items)
        expected_destinations = _plan_destinations(plan.items)
        expected_write_set_paths = _plan_write_set_paths(plan.items)
        current_write_set_paths = expected_write_set_paths
        requested_candidates: tuple[RetirementRequest, ...] = ()
        include_stale = False
        try:
            include_stale, requested_candidates = _candidate_filters_inputs(plan.candidate_filters)
            expected_candidate_filters = _candidate_filters_payload(
                include_stale=include_stale,
                requested_candidates=requested_candidates,
                expanded_candidates=tuple(item.request for item in plan.items),
            )
            if expected_candidate_filters != plan.candidate_filters:
                reasons.append("plan_payload")
        except ValueError:
            reasons.append("plan_payload")
        if (
            expected_operations != plan.operations
            or expected_destinations != plan.destinations
            or expected_write_set_paths != plan.write_set_paths
        ):
            reasons.append("plan_payload")
        submitted_plan_id = compute_plan_id(
            repo_root=self.repo_root,
            config=config,
            db_baseline=plan.db_baseline,
            candidate_filters=plan.candidate_filters,
            operations=plan.operations,
            destinations=plan.destinations,
            write_set_paths=plan.write_set_paths,
            git_head=plan.git_head,
        )
        if submitted_plan_id != plan.plan_id:
            reasons.append("plan_id")
        if self._git_head_fn(self.repo_root) != plan.git_head:
            reasons.append("git_head")
        if compute_config_fingerprint(config) != plan.config_fingerprint:
            reasons.append("config")
        if db_baseline.identity_payload() != plan.db_baseline.identity_payload():
            reasons.append("db_baseline")
        if tuple(item.to_json() for item in write_set) != tuple(
            item.to_json() for item in plan.write_set
        ):
            reasons.append("write_set")
        if requested_candidates or include_stale:
            current_plan = self.plan(
                candidates=requested_candidates,
                include_stale=include_stale,
            )
            current_write_set_paths = current_plan.write_set_paths
            if current_plan.plan_id != plan.plan_id:
                reasons.append("current_plan")
        if _dirty_write_set(self.repo_root, current_write_set_paths):
            reasons.append("dirty_write_set")
        if reasons:
            raise PlanChangedError(tuple(dict.fromkeys(reasons)))

    def _current_items_for_requests(
        self,
        *,
        requests: Sequence[RetirementRequest],
        config: Config,
    ) -> tuple[PlanItem, ...]:
        docs = self._read_docs(config)
        reference_source_paths = self._reference_source_paths(config)
        worktree = self._worktree_state_fn(self.repo_root)
        return tuple(
            self._plan_item(
                request=request,
                docs=docs,
                reference_source_paths=reference_source_paths,
                worktree=worktree,
            )
            for request in requests
        )

    def _apply_reference_updates(self, tx: _FileTransaction, item: PlanItem) -> None:
        excluded = _excluded_reference_sources(item)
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
        replacements = (
            {item.request.path: replacement_target} if replacement_target is not None else {}
        )

        for source_path in source_paths:
            occurrences = [
                occurrence
                for occurrence in scan_references(
                    self.repo_root, source_path, replacements=replacements
                )
                if occurrence.resolved_repo_path == item.request.path
            ]
            if not occurrences:
                continue
            path = validate_source_path(self.repo_root, source_path)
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

    def _apply_move(self, tx: _FileTransaction, item: PlanItem) -> None:
        if item.request.move_to is None:
            raise ApplyConfirmationError(f"move destination is required for {item.path}")
        tx.move(item.path, item.request.move_to)

    def _apply_retired_tombstone(
        self,
        tx: _FileTransaction,
        item: PlanItem,
        plan_id: str,
    ) -> None:
        source = validate_source_path(self.repo_root, item.path)
        text = source.read_text(encoding="utf-8", errors="replace")
        tx.write_text(
            item.path,
            _with_retired_status_and_tombstone(text, item, plan_id),
            action="write_tombstone",
        )

    def _append_decision(self, tx: _FileTransaction, item: PlanItem, plan_id: str) -> None:
        decisions_rel = "docs/context/decisions.md"
        decisions_path = validate_destination_path(self.repo_root, decisions_rel)
        existing = ""
        if decisions_path.exists():
            existing = decisions_path.read_text(encoding="utf-8", errors="replace")
        prefix = existing if existing else "# Decisions\n\n"
        entry = _decision_entry(item, plan_id)
        separator = "" if prefix.endswith("\n\n") else "\n\n"
        tx.write_text(
            decisions_rel,
            f"{prefix}{separator}{entry}",
            action="append_decision",
        )

    def _run_reindex(self) -> None:
        if self._reindex_fn is not None:
            self._reindex_fn(self.repo_root, self.db_path)
            return
        config = _post_apply_config(self._config_loader(self.repo_root))
        index = build_index(self.repo_root, config, self.db_path, semantic=False)
        _close_backend(index.backend)

    def _run_strict_check(self) -> None:
        if self._strict_check_fn is not None:
            self._strict_check_fn(self.repo_root)
            return
        config = _post_apply_config(self._config_loader(self.repo_root))
        index = build_index(self.repo_root, config, self.db_path, semantic=False)
        try:
            issues = list_issues(index)
            if has_blocking(issues):
                details = ", ".join(f"{issue.type}:{issue.path}" for issue in issues)
                raise StrictCheckFailed(f"strict check failed: {details}")
        finally:
            _close_backend(index.backend)


def _normalize_request(request: RetirementRequest) -> RetirementRequest:
    return RetirementRequest(
        path=_normalize_retirement_path(request.path),
        target_status=request.target_status,
        replacement=(
            _normalize_retirement_path(request.replacement)
            if request.replacement is not None
            else None
        ),
        delete=request.delete,
        move_to=_normalize_retirement_path(request.move_to)
        if request.move_to is not None
        else None,
        decision=request.decision,
        residual_intent=request.residual_intent,
    )


def _normalize_retirement_path(value: str) -> str:
    """Validate a request path that may be rendered into a Markdown decision entry."""
    normalized = validate_repo_relative_path(value)
    if any(unicodedata.category(char) in {"Cc", "Zl", "Zp"} for char in normalized):
        raise RetirementRequestError(
            "retirement request paths must not contain control or line-separator characters"
        )
    return normalized


def _candidate_filters_payload(
    *,
    include_stale: bool,
    requested_candidates: Sequence[RetirementRequest],
    expanded_candidates: Sequence[RetirementRequest],
) -> JsonObject:
    return {
        "include_stale": include_stale,
        "requested_candidates": cast(
            JsonValue,
            [_request_payload(request) for request in requested_candidates],
        ),
        "candidate_paths": cast(
            JsonValue,
            [request.path for request in expanded_candidates],
        ),
    }


def _candidate_filters_inputs(
    candidate_filters: JsonObject,
) -> tuple[bool, tuple[RetirementRequest, ...]]:
    include_stale = candidate_filters.get("include_stale")
    if not isinstance(include_stale, bool):
        raise ValueError("candidate_filters.include_stale must be a boolean")

    requested_candidates = candidate_filters.get("requested_candidates")
    if not isinstance(requested_candidates, list):
        raise ValueError("candidate_filters.requested_candidates must be a list")
    return include_stale, tuple(
        _request_from_payload(candidate) for candidate in requested_candidates
    )


def _request_payload(request: RetirementRequest) -> JsonObject:
    return {
        "path": request.path,
        "target_status": request.target_status,
        "replacement": request.replacement,
        "delete": request.delete,
        "move_to": request.move_to,
        "decision": request.decision,
        "residual_intent": request.residual_intent,
    }


def _request_from_payload(payload: JsonValue) -> RetirementRequest:
    if not isinstance(payload, dict):
        raise ValueError("candidate request must be an object")
    raw = cast(dict[str, JsonValue], payload)
    path = raw.get("path")
    delete = raw.get("delete")
    if not isinstance(path, str):
        raise ValueError("candidate request path must be a string")
    if not isinstance(delete, bool):
        raise ValueError("candidate request delete must be a boolean")
    return _normalize_request(
        RetirementRequest(
            path=path,
            target_status=_optional_string(raw, "target_status"),
            replacement=_optional_string(raw, "replacement"),
            delete=delete,
            move_to=_optional_string(raw, "move_to"),
            decision=_optional_string(raw, "decision"),
            residual_intent=_optional_string(raw, "residual_intent"),
        )
    )


def _optional_string(payload: Mapping[str, JsonValue], key: str) -> str | None:
    value = payload.get(key)
    if value is None or isinstance(value, str):
        return value
    raise ValueError(f"candidate request {key} must be a string or null")


def _reference_rewrite_target(
    request: RetirementRequest,
    snapshot: _DocSnapshot | None,
) -> str | None:
    if request.move_to is not None and (
        snapshot is None or not _is_retirement_signal(request, snapshot)
    ):
        return request.move_to
    return request.replacement


def _replacement_missing(
    repo_root: Path,
    request: RetirementRequest,
    snapshot: _DocSnapshot,
) -> bool:
    if request.replacement is None:
        return False
    if not request.delete and snapshot.kind not in _PROMOTION_KINDS:
        return False
    if not _is_retirement_signal(request, snapshot):
        return False
    return not validate_destination_path(repo_root, request.replacement).is_file()


def _deletion_lacks_retained_evidence(
    request: RetirementRequest,
    snapshot: _DocSnapshot,
) -> bool:
    if not request.delete or not _is_retirement_signal(request, snapshot):
        return False
    if request.replacement is not None:
        return False
    return not (snapshot.evidence_paths or request.residual_intent or request.decision)


def _post_apply_config(config: Config) -> Config:
    return config.model_copy(update={"mode": "filesystem"})


def _atomic_write_bytes(repo_root: Path, rel_path: str, data: bytes) -> None:
    destination = validate_destination_path(repo_root, rel_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_name(f".{destination.name}.tmp-{uuid.uuid4().hex}")
    try:
        with temp_path.open("wb") as handle:
            handle.write(data)
        temp_path.replace(destination)
    except Exception:
        if temp_path.exists() or temp_path.is_symlink():
            temp_path.unlink()
        raise


def _dirty_write_set(repo_root: Path, write_set_paths: Sequence[str]) -> tuple[str, ...]:
    if not write_set_paths:
        return ()
    result = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain", "--", *write_set_paths],
        check=True,
        capture_output=True,
        text=True,
    )
    return tuple(line for line in result.stdout.splitlines() if line.strip())


def _normalize_db_path(repo_root: Path, db_path: Path | None) -> Path:
    root = repo_root.resolve()
    candidate = db_path if db_path is not None else root / ".agent-practice-docs" / "index.db"
    path = Path(candidate)
    if path.is_absolute():
        try:
            rel_path = path.resolve().relative_to(root).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"db_path escapes repo root: {path}") from exc
    else:
        rel_path = validate_repo_relative_path(path)
    return validate_destination_path(root, rel_path)


def _default_index_health(repo_root: Path, config: Config, db_path: Path) -> IndexHealthSnapshot:
    report = build_index_health(repo_root, config, db_path)
    missing = tuple(
        sorted(finding.path for finding in report.findings if finding.type == "missing_from_files")
    )
    baseline = DbBaseline(
        available=report.db_baseline.available,
        db_path=report.db_baseline.db_path,
        db_identity=report.db_baseline.db_identity,
        doc_paths=missing,
        reason=report.db_baseline.reason,
    )
    return IndexHealthSnapshot(
        db_baseline=baseline,
        missing_db_only_docs=missing,
        checked_before_rebuild=True,
    )


def _default_worktree_state(repo_root: Path) -> WorktreeState:
    try:
        git_dir = _git_stdout(repo_root, "rev-parse", "--git-dir")
        git_common = _git_stdout(repo_root, "rev-parse", "--git-common-dir")
        superproject = _git_stdout(
            repo_root,
            "rev-parse",
            "--show-superproject-working-tree",
            check=False,
        )
        status = _git_stdout(repo_root, "status", "--porcelain")
    except subprocess.CalledProcessError as exc:
        return WorktreeState(
            clean=False,
            isolated=False,
            detail=f"git state unavailable: {exc}",
        )
    isolated = (repo_root / git_dir).resolve() != (
        repo_root / git_common
    ).resolve() and not superproject
    clean = status.strip() == ""
    return WorktreeState(
        clean=clean,
        isolated=isolated,
        detail=f"clean={clean} isolated={isolated}",
    )


def _git_stdout(repo_root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=check,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _snapshot_from_parsed(
    *,
    repo_root: Path,
    rel_path: str,
    text: str,
    parsed: ParsedDoc,
    config: Config,
) -> _DocSnapshot:
    block = parsed.agent_index
    metadata = parsed.metadata
    inferred = infer_attrs(rel_path, config.infer_map)
    kind = _first_attr("kind", block, metadata, inferred)
    status = _first_attr("status", block, metadata, inferred)
    owner = _first_attr("owner", block, metadata, inferred)
    search_terms = tuple(_split_csv(_first_attr("search_terms", block, metadata, inferred)))
    evidence_paths = tuple(
        _extract_evidence_paths(
            repo_root=repo_root,
            source_path=rel_path,
            raw=_first_attr("evidence", block, metadata, inferred),
        )
    )
    return _DocSnapshot(
        path=rel_path,
        text=text,
        parsed=parsed,
        title=parsed.title,
        kind=kind,
        status=status,
        owner=owner,
        search_terms=search_terms,
        evidence_paths=evidence_paths,
    )


def _first_attr(
    field: str,
    agent_index: Mapping[str, str] | None,
    metadata: Mapping[str, str] | None,
    inferred: Mapping[str, str],
) -> str | None:
    if agent_index is not None and field in agent_index:
        return agent_index[field]
    if metadata is not None and field in metadata:
        return metadata[field]
    return inferred.get(field)


def _split_csv(raw: str | None) -> list[str]:
    if raw is None:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _extract_evidence_paths(*, repo_root: Path, source_path: str, raw: str | None) -> list[str]:
    if raw is None:
        return []
    targets = [match.group("target") for match in _LINK_TARGET_RE.finditer(raw)]
    if not targets:
        targets = [part.strip() for part in raw.split(";") if part.strip()]
    out: list[str] = []
    for target in targets:
        resolved = _resolve_doc_reference(repo_root, source_path, target)
        if resolved is not None:
            out.append(resolved)
    return out


def _resolve_doc_reference(repo_root: Path, source_path: str, target: str) -> str | None:
    raw = target.strip().strip("`")
    if _EXTERNAL_RE.match(raw):
        return None
    path_part = raw.split("#", 1)[0].split("?", 1)[0]
    if not path_part:
        return None
    # Reuse the indexer's shape-based evidence resolution so a bare token
    # (e.g. "src/pkg/mod.py") resolves repo-root-first, matching the
    # `evidence`/`supersedes`/`promotes` field-edge invariant: both `../`
    # relative and repo-root-relative forms must reach the same node.
    dst, resolved = resolve_evidence_target(repo_root, source_path, path_part)
    if not resolved:
        return None
    try:
        rel = validate_repo_relative_path(dst)
    except ValueError:
        return None
    validate_destination_path(repo_root, rel)
    return rel


def _retained_knowledge(snapshot: _DocSnapshot, request: RetirementRequest) -> RetainedKnowledge:
    sections: dict[str, str] = {}
    adversarial_review = _extract_section(snapshot.text, "Adversarial Review")
    if adversarial_review:
        sections["adversarial_review"] = adversarial_review
    evidence = list(snapshot.evidence_paths)
    if request.replacement is not None and request.replacement not in evidence:
        evidence.append(request.replacement)
    return RetainedKnowledge(
        title=snapshot.title,
        kind=snapshot.kind,
        status=snapshot.status,
        owner=snapshot.owner,
        search_terms=snapshot.search_terms,
        evidence_paths=tuple(evidence),
        replacement=request.replacement,
        residual_intent=request.residual_intent,
        sections=sections,
        headings=tuple(snapshot.parsed.heading_slugs),
    )


def _extract_section(text: str, heading_title: str) -> str | None:
    wanted = _normalize_heading(heading_title)
    lines = text.splitlines()
    start_index: int | None = None
    start_level: int | None = None
    for index, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if match is None:
            continue
        if _normalize_heading(match.group("title")) == wanted:
            start_index = index + 1
            start_level = len(match.group("marks"))
            break
    if start_index is None or start_level is None:
        return None

    collected: list[str] = []
    for line in lines[start_index:]:
        match = _HEADING_RE.match(line)
        if match is not None and len(match.group("marks")) <= start_level:
            break
        collected.append(line)
    content = "\n".join(collected).strip()
    return content or None


def _normalize_heading(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _reference_blockers(
    request: RetirementRequest,
    inbound: Sequence[InboundReference],
) -> tuple[str, ...]:
    if not request.delete or not inbound:
        return ()
    blockers: list[str] = []
    if request.replacement is None:
        blockers.append("unrewritable_references")
    if any(reference.replacement_text is None for reference in inbound):
        blockers.append("unrewritable_references")
    if any(not reference.rewrite_target_exists for reference in inbound):
        blockers.append("rewrite_target_missing")
    return tuple(dict.fromkeys(blockers))


def _promotion_blockers(snapshot: _DocSnapshot, worktree: WorktreeState) -> tuple[str, ...]:
    """Blockers shared by the spec and plan promote-to-architecture profile.

    Specs and plans share the metadata + clean/isolated-worktree gates. The
    ``## Adversarial Review`` requirement is spec-only: a plan is an execution
    projection and does not carry its own adversarial review, so requiring one
    would wrongly block every plan retirement.
    """
    blockers: list[str] = []
    if snapshot.parsed.agent_index is None and snapshot.parsed.metadata is None:
        blockers.append("missing_metadata")
    if not worktree.isolated:
        blockers.append("worktree_not_isolated")
    if not worktree.clean:
        blockers.append("worktree_not_clean")
    if snapshot.kind == "spec" and (
        "adversarial_review"
        not in _retained_knowledge(
            snapshot,
            RetirementRequest(path=snapshot.path),
        ).sections
    ):
        blockers.append("missing_adversarial_review")
    return tuple(blockers)


def _is_retirement_signal(request: RetirementRequest, snapshot: _DocSnapshot) -> bool:
    status = request.target_status or snapshot.status
    return status in _RETIREMENT_SIGNALS


def _retention_action(
    *,
    request: RetirementRequest,
    snapshot: _DocSnapshot,
    blockers: Sequence[str],
    owner_decision_reasons: Sequence[str],
) -> RetentionAction:
    if blockers:
        return RetentionAction.DEFER
    if owner_decision_reasons:
        return RetentionAction.REQUIRES_OWNER_DECISION
    if request.move_to is not None and not _is_retirement_signal(request, snapshot):
        return RetentionAction.MOVE_ONLY
    if request.target_status == "stale":
        return RetentionAction.REQUIRES_OWNER_DECISION
    if request.decision:
        return RetentionAction.RETIRE_WITH_DECISION
    if request.delete and _is_retirement_signal(request, snapshot):
        return RetentionAction.DELETE_AFTER_RETIREMENT
    if _is_retirement_signal(request, snapshot):
        return RetentionAction.RETIRE_KEEP_FILE
    return RetentionAction.KEEP_CURRENT


def _plan_operations(items: Sequence[PlanItem]) -> tuple[JsonObject, ...]:
    operations: list[JsonObject] = []
    for item in items:
        operation: JsonObject = {
            "action": item.action.value,
            "path": item.path,
            "target_status": item.request.target_status,
            "replacement": item.request.replacement,
            "delete": item.request.delete,
            "move_to": item.request.move_to,
            "decision": item.request.decision,
            "residual_intent": item.request.residual_intent,
            "blockers": list(item.blockers),
            "owner_decision_reasons": list(item.owner_decision_reasons),
        }
        operations.append(operation)
    return tuple(operations)


def _plan_destinations(items: Sequence[PlanItem]) -> tuple[str, ...]:
    destinations: set[str] = set()
    for item in items:
        if item.request.replacement is not None:
            destinations.add(item.request.replacement)
        if item.request.move_to is not None:
            destinations.add(item.request.move_to)
    return tuple(sorted(destinations))


def _excluded_reference_sources(item: PlanItem) -> frozenset[str]:
    """Inbound reference sources that must not be rewritten for *item*.

    Keep-file retirements leave the retired doc resolvable at its original
    path, so every inbound reference is report-only rather than rewritten.
    Move and delete retire the path itself, so their references genuinely need
    rewriting to avoid dangling links -- except archived history, which apply
    never mutates regardless of action.
    """
    if item.action in _KEEP_FILE_ACTIONS:
        return frozenset(reference.source_path for reference in item.inbound_references)
    return frozenset(
        reference.source_path
        for reference in item.inbound_references
        if reference.source_path.startswith(_ARCHIVE_PREFIX)
    )


def _exclusion_reason(item: PlanItem, source_path: str) -> str:
    """Why *source_path* is report-only rather than rewritten for *item*.

    Checked most-specific first: a doc on the permanent no-automated-rewrite
    list is reported as such even though, for a keep-file item, the blanket
    keep-in-place reason below would also apply to it.
    """
    if source_path in _NO_AUTOMATED_REWRITE_CONTEXT_DOCS:
        return "no_automated_rewrite_context_doc"
    if source_path.startswith(_ARCHIVE_PREFIX):
        return "archive_history"
    if item.action in _KEEP_FILE_ACTIONS:
        return "keep_in_place_retirement"
    return "unrewritable_reference"


def _plan_write_set_paths(items: Sequence[PlanItem]) -> tuple[str, ...]:
    paths: set[str] = set()
    for item in items:
        if item.action not in _APPLYABLE_ACTIONS:
            continue
        excluded = _excluded_reference_sources(item)
        paths.add(item.path)
        for reference in item.inbound_references:
            if reference.source_path in excluded:
                continue
            paths.add(reference.source_path)
        if item.action in {
            RetentionAction.RETIRE_WITH_DECISION,
            RetentionAction.DELETE_AFTER_RETIREMENT,
        }:
            paths.add("docs/context/decisions.md")
        if item.action is RetentionAction.MOVE_ONLY and item.request.move_to is not None:
            paths.add(item.request.move_to)
    return tuple(sorted(paths))


def _with_retired_status_and_tombstone(text: str, item: PlanItem, plan_id: str) -> str:
    if _STATUS_ROW_RE.search(text):
        updated = _STATUS_ROW_RE.sub(r"\g<prefix>retired\g<suffix>", text, count=1)
    else:
        updated = text.rstrip() + "\n\n## Agent Index\n\n- **Status:** retired\n"
    updated = _with_frontmatter_status(updated, "retired")
    tombstone = _tombstone(item, plan_id)
    if "<!-- agent-practice-docs-retired" in updated:
        return updated
    return updated.rstrip() + "\n\n" + tombstone


def _with_frontmatter_status(text: str, status: str) -> str:
    """Flip the YAML frontmatter `Status:` row to *status*, if one exists.

    The Agent Index bullet and the frontmatter field are two independent
    sources `detect_field_conflicts` compares; retirement must flip both in
    the same write or it manufactures the exact status `field_conflict` the
    conflict engine exists to catch. A doc with no frontmatter fence, or a
    fence with no `Status:` row, is left unchanged -- there is nothing to
    desync in that case.
    """
    span = metadata_span(text)
    if span is None:
        return text
    start_line, end_line = span
    lines = text.splitlines(keepends=True)
    body = "".join(lines[start_line : end_line - 1])
    if not _FRONTMATTER_STATUS_ROW_RE.search(body):
        return text
    updated_body = _FRONTMATTER_STATUS_ROW_RE.sub(rf"\g<prefix>{status}\g<suffix>", body, count=1)
    return "".join(lines[:start_line]) + updated_body + "".join(lines[end_line - 1 :])


def _tombstone(item: PlanItem, plan_id: str) -> str:
    lines = [
        "<!-- agent-practice-docs-retired",
        f"plan_id: {plan_id}",
        f"path: {item.path}",
        f"action: {item.action.value}",
    ]
    if item.request.replacement is not None:
        lines.append(f"replacement: {item.request.replacement}")
    if item.request.residual_intent is not None:
        lines.append(f"residual_intent: {item.request.residual_intent}")
    if item.retained_knowledge.evidence_paths:
        lines.append("evidence: " + ", ".join(item.retained_knowledge.evidence_paths))
    lines.append("-->\n")
    return "\n".join(lines)


def _decision_entry(item: PlanItem, plan_id: str) -> str:
    lines = [
        f"### {date.today().isoformat()} Retired: {item.path}",
        "",
        f"- Plan ID: `{plan_id}`",
        f"- Retired: `{item.path}`",
        f"- Action: `{item.action.value}`",
    ]
    if item.request.replacement is not None:
        lines.append(f"- Replacement: `{item.request.replacement}`")
    if item.request.decision is not None:
        lines.append(f"- Decision: {item.request.decision}")
    if item.request.residual_intent is not None:
        lines.append(f"- Residual intent: {item.request.residual_intent}")
    if item.retained_knowledge.evidence_paths:
        evidence = ", ".join(f"`{path}`" for path in item.retained_knowledge.evidence_paths)
        lines.append(f"- Retained evidence: {evidence}")
    return "\n".join(lines) + "\n"


def _close_backend(backend: object) -> None:
    connection = getattr(backend, "con", None)
    close = getattr(connection, "close", None)
    if callable(close):
        close()
