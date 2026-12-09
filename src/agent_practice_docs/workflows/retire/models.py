from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.parse import ParsedDoc
    from agent_practice_docs.core.type_defs import JsonObject
    from agent_practice_docs.index.operation_txn import (
        OperationTransactionManifest,
    )
    from agent_practice_docs.index.store.db_baseline import DbBaseline
    from agent_practice_docs.workflows.maintenance.plan_identity import (
        WriteSetFingerprint,
    )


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


class RetentionAction(StrEnum):
    KEEP_CURRENT = "keep_current"
    MOVE_ONLY = "move_only"
    RETIRE_KEEP_FILE = "retire_keep_file"
    RETIRE_WITH_DECISION = "retire_with_decision"
    DELETE_AFTER_RETIREMENT = "delete_after_retirement"
    DEFER = "defer"
    REQUIRES_OWNER_DECISION = "requires_owner_decision"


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
class DocSnapshot:
    path: str
    text: str
    parsed: ParsedDoc
    title: str | None
    kind: str | None
    status: str | None
    owner: str | None
    search_terms: tuple[str, ...]
    evidence_paths: tuple[str, ...]
