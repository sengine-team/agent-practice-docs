"""Normalize retirement requests and round-trip them through plan filters."""

from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.path_safety import validate_repo_relative_path
from agent_practice_docs.workflows.retire.models import RetirementRequest, RetirementRequestError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.type_defs import JsonObject, JsonValue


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
