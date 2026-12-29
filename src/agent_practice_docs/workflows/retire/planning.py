from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.path_safety import (
    validate_destination_path,
    validate_repo_relative_path,
)
from agent_practice_docs.workflows.retire.documents import (
    retained_knowledge,
)
from agent_practice_docs.workflows.retire.models import (
    DocSnapshot,
    InboundReference,
    PlanItem,
    RetentionAction,
    RetirementRequest,
    RetirementRequestError,
    WorktreeState,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject, JsonValue

_DEAD_STATUSES = {"retired", "superseded", "abandoned", "obsolete-or-exploratory"}
_RETIREMENT_SIGNALS = _DEAD_STATUSES | {"implemented"}
# Kinds that retire through the promote-to-architecture-then-tombstone profile:
# a fully-implemented spec OR plan promotes its durable content into a
# replacement architecture doc before tombstoning. Plan handling is additive;
# the spec branch is preserved byte-for-byte.
PROMOTION_KINDS = frozenset({"spec", "plan"})

APPLYABLE_ACTIONS = frozenset(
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


def normalize_request(request: RetirementRequest) -> RetirementRequest:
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


def candidate_filters_payload(
    *,
    include_stale: bool,
    requested_candidates: Sequence[RetirementRequest],
    expanded_candidates: Sequence[RetirementRequest],
) -> JsonObject:
    return {
        "include_stale": include_stale,
        "requested_candidates": cast(
            "JsonValue",
            [_request_payload(request) for request in requested_candidates],
        ),
        "candidate_paths": cast(
            "JsonValue",
            [request.path for request in expanded_candidates],
        ),
    }


def candidate_filters_inputs(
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
    raw = cast("dict[str, JsonValue]", payload)
    path = raw.get("path")
    delete = raw.get("delete")
    if not isinstance(path, str):
        raise ValueError("candidate request path must be a string")
    if not isinstance(delete, bool):
        raise ValueError("candidate request delete must be a boolean")
    return normalize_request(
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


def reference_rewrite_target(
    request: RetirementRequest,
    snapshot: DocSnapshot | None,
) -> str | None:
    if request.move_to is not None and (
        snapshot is None or not is_retirement_signal(request, snapshot)
    ):
        return request.move_to
    return request.replacement


def replacement_missing(
    repo_root: Path,
    request: RetirementRequest,
    snapshot: DocSnapshot,
) -> bool:
    if request.replacement is None:
        return False
    if not request.delete and snapshot.kind not in PROMOTION_KINDS:
        return False
    if not is_retirement_signal(request, snapshot):
        return False
    return not validate_destination_path(repo_root, request.replacement).is_file()


def deletion_lacks_retained_evidence(
    request: RetirementRequest,
    snapshot: DocSnapshot,
) -> bool:
    if not request.delete or not is_retirement_signal(request, snapshot):
        return False
    if request.replacement is not None:
        return False
    return not (snapshot.evidence_paths or request.residual_intent or request.decision)


def reference_blockers(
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


def promotion_blockers(snapshot: DocSnapshot, worktree: WorktreeState) -> tuple[str, ...]:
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
        not in retained_knowledge(
            snapshot,
            RetirementRequest(path=snapshot.path),
        ).sections
    ):
        blockers.append("missing_adversarial_review")
    return tuple(blockers)


def is_retirement_signal(request: RetirementRequest, snapshot: DocSnapshot) -> bool:
    status = request.target_status or snapshot.status
    return status in _RETIREMENT_SIGNALS


def retention_action(
    *,
    request: RetirementRequest,
    snapshot: DocSnapshot,
    blockers: Sequence[str],
    owner_decision_reasons: Sequence[str],
) -> RetentionAction:
    if blockers:
        return RetentionAction.DEFER
    if owner_decision_reasons:
        return RetentionAction.REQUIRES_OWNER_DECISION
    signalled = is_retirement_signal(request, snapshot)
    if request.move_to is not None and not signalled:
        return RetentionAction.MOVE_ONLY
    if request.target_status == "stale":
        return RetentionAction.REQUIRES_OWNER_DECISION
    return _retirement_outcome(request, signalled=signalled)


def _retirement_outcome(request: RetirementRequest, *, signalled: bool) -> RetentionAction:
    if request.decision:
        return RetentionAction.RETIRE_WITH_DECISION
    if not signalled:
        return RetentionAction.KEEP_CURRENT
    if request.delete:
        return RetentionAction.DELETE_AFTER_RETIREMENT
    return RetentionAction.RETIRE_KEEP_FILE


def plan_operations(items: Sequence[PlanItem]) -> tuple[JsonObject, ...]:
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


def plan_destinations(items: Sequence[PlanItem]) -> tuple[str, ...]:
    destinations: set[str] = set()
    for item in items:
        if item.request.replacement is not None:
            destinations.add(item.request.replacement)
        if item.request.move_to is not None:
            destinations.add(item.request.move_to)
    return tuple(sorted(destinations))


def excluded_reference_sources(item: PlanItem) -> frozenset[str]:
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


def exclusion_reason(item: PlanItem, source_path: str) -> str:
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


def plan_write_set_paths(items: Sequence[PlanItem]) -> tuple[str, ...]:
    paths: set[str] = set()
    for item in items:
        if item.action not in APPLYABLE_ACTIONS:
            continue
        excluded = excluded_reference_sources(item)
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
