"""Decode the JSON promotion request and plan that CLI and MCP callers supply."""

from __future__ import annotations

import json

from agent_practice_docs.workflows.promotion.fields import (
    choices,
    claim_from_object,
    evidence_from_object,
    optional_strings,
    present_strings,
    required_string,
)
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    PromotionPlan,
    PromotionRequest,
    plan_digest_input,
)
from agent_practice_docs.workflows.promotion.values import (
    hash_json,
    is_object_list,
    string_key_mapping,
)

_PLAN_STRINGS = (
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
_PLAN_STRUCTURED = (
    "scope",
    "kind",
    "status",
    "claims",
    "evidence",
    "approval_path",
    "approval_hash",
)
_REQUEST_STRINGS = ("entry_id", "slug", "anchor_path")


def promotion_request_from_json(value: str) -> PromotionRequest:
    """Decode the explicit JSON request accepted by CLI and MCP promotion planning."""
    raw: object = json.loads(value)
    mapping = string_key_mapping(raw, "promotion request")
    if mapping is None:
        raise MemoryPromotionError("promotion request must be a JSON object")
    required = ("entry_id", "scope", "kind", "status", "slug", "anchor_path", "claims")
    if set(mapping) - {*required, "repo_id", "approval_path"} or any(
        key not in mapping for key in required
    ):
        raise MemoryPromotionError("promotion request has unsupported or missing fields")
    chosen = choices(mapping)
    optional = optional_strings(mapping, ("repo_id", "approval_path"))
    strings = present_strings(mapping, _REQUEST_STRINGS)
    claims_value = mapping.get("claims")
    if (
        chosen is None
        or optional is None
        or len(strings) != len(_REQUEST_STRINGS)
        or not is_object_list(claims_value)
    ):
        raise MemoryPromotionError("promotion request field types are invalid")
    scope, kind, status = chosen
    return PromotionRequest(
        **strings,
        scope=scope,
        kind=kind,
        status=status,
        repo_id=optional["repo_id"],
        claims=tuple(claim_from_object(item) for item in claims_value),
        approval_path=optional["approval_path"],
    )


def promotion_plan_from_json(value: str) -> PromotionPlan:
    """Decode and validate a plan returned by :func:`promotion_plan_to_json`."""
    raw: object = json.loads(value)
    mapping = string_key_mapping(raw, "promotion plan")
    if mapping is None:
        raise MemoryPromotionError("promotion plan must be a JSON object")
    if set(mapping) != {*_PLAN_STRINGS, *_PLAN_STRUCTURED}:
        raise MemoryPromotionError("promotion plan has unsupported or missing fields")
    strings = {field: required_string(mapping, field, "promotion plan") for field in _PLAN_STRINGS}
    chosen = choices(mapping)
    optional = optional_strings(mapping, ("approval_path", "approval_hash"))
    claims_value = mapping.get("claims")
    evidence_value = mapping.get("evidence")
    if (
        chosen is None
        or optional is None
        or not is_object_list(claims_value)
        or not is_object_list(evidence_value)
    ):
        raise MemoryPromotionError("promotion plan structured fields are invalid")
    scope, kind, status = chosen
    claims = tuple(claim_from_object(item) for item in claims_value)
    evidence = tuple(evidence_from_object(item) for item in evidence_value)
    plan = PromotionPlan(
        **strings,
        scope=scope,
        kind=kind,
        status=status,
        claims=claims,
        evidence=evidence,
        approval_path=optional["approval_path"],
        approval_hash=optional["approval_hash"],
    )
    if hash_json(plan_digest_input(plan)) != plan.plan_digest:
        raise MemoryPromotionError("promotion plan digest does not match its contents")
    return plan
