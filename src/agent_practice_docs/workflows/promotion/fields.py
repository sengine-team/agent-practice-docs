"""Narrow the fields of a decoded promotion request or plan."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    PromotionClaim,
    PromotionEvidence,
)
from agent_practice_docs.workflows.promotion.values import is_object_list, string_key_mapping

if TYPE_CHECKING:
    from collections.abc import Mapping

    from agent_practice_docs.workflows.promotion.models import (
        PromotionKind,
        PromotionScope,
        PromotionStatus,
    )

_SCOPES: tuple[PromotionScope, ...] = ("repo", "user", "all")
_KINDS: tuple[PromotionKind, ...] = ("research", "spec")
_STATUSES: tuple[PromotionStatus, ...] = ("draft", "active")


def claim_from_object(value: object) -> PromotionClaim:
    mapping = string_key_mapping(value, "promotion claim")
    if mapping is None or set(mapping) != {"claim_id", "text", "evidence_paths"}:
        raise MemoryPromotionError("promotion claim has unsupported or missing fields")
    claim_id = mapping.get("claim_id")
    text = mapping.get("text")
    evidence_paths = mapping.get("evidence_paths")
    if (
        not isinstance(claim_id, str)
        or not isinstance(text, str)
        or not is_object_list(evidence_paths)
    ):
        raise MemoryPromotionError("promotion claim fields are invalid")
    typed_paths: list[str] = []
    for path in evidence_paths:
        if not isinstance(path, str):
            raise MemoryPromotionError("promotion evidence paths must be strings")
        typed_paths.append(path)
    return PromotionClaim(claim_id, text, tuple(typed_paths))


def required_string(mapping: Mapping[str, object], field: str, label: str) -> str:
    value = mapping.get(field)
    if not isinstance(value, str):
        raise MemoryPromotionError(f"{label} {field} must be a string")
    return value


def choices(
    mapping: Mapping[str, object],
) -> tuple[PromotionScope, PromotionKind, PromotionStatus] | None:
    scope = _scope_from_object(mapping.get("scope"))
    kind = _kind_from_object(mapping.get("kind"))
    status = _status_from_object(mapping.get("status"))
    if scope is None or kind is None or status is None:
        return None
    return scope, kind, status


def present_strings(mapping: Mapping[str, object], fields: tuple[str, ...]) -> dict[str, str]:
    return {field: value for field in fields if isinstance(value := mapping.get(field), str)}


def optional_strings(
    mapping: Mapping[str, object], fields: tuple[str, ...]
) -> dict[str, str | None] | None:
    """Read fields that may be absent or null; ``None`` when one has another type."""
    present = present_strings(mapping, fields)
    if any(mapping.get(field) is not None and field not in present for field in fields):
        return None
    return {field: present.get(field) for field in fields}


def _scope_from_object(value: object) -> PromotionScope | None:
    return next((scope for scope in _SCOPES if scope == value), None)


def _kind_from_object(value: object) -> PromotionKind | None:
    return next((kind for kind in _KINDS if kind == value), None)


def _status_from_object(value: object) -> PromotionStatus | None:
    return next((status for status in _STATUSES if status == value), None)


def evidence_from_object(value: object) -> PromotionEvidence:
    mapping = string_key_mapping(value, "promotion evidence")
    if mapping is None or set(mapping) != {"path", "sha256"}:
        raise MemoryPromotionError("promotion evidence has unsupported or missing fields")
    path = mapping.get("path")
    sha256 = mapping.get("sha256")
    if not isinstance(path, str) or not isinstance(sha256, str):
        raise MemoryPromotionError("promotion evidence fields are invalid")
    return PromotionEvidence(path, sha256)
