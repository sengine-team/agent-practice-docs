"""Promotion errors, request, plan and receipt models, and their JSON conversion."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.workflows.promotion.values import (
    hash_json,
    is_object_list,
    string_key_mapping,
)

if TYPE_CHECKING:
    from collections.abc import Mapping


PromotionKind = Literal["research", "spec"]


PromotionStatus = Literal["draft", "active"]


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
    mapping = string_key_mapping(raw, "promotion request")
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
        and is_object_list(claims_value)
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
    mapping = string_key_mapping(raw, "promotion plan")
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
        and is_object_list(claims_value)
        and is_object_list(evidence_value)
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
    if hash_json(plan_digest_input(plan)) != plan.plan_digest:
        raise MemoryPromotionError("promotion plan digest does not match its contents")
    return plan


def _claim_from_object(value: object) -> PromotionClaim:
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
    mapping = string_key_mapping(value, "promotion evidence")
    if mapping is None or set(mapping) != {"path", "sha256"}:
        raise MemoryPromotionError("promotion evidence has unsupported or missing fields")
    path = mapping.get("path")
    sha256 = mapping.get("sha256")
    if not isinstance(path, str) or not isinstance(sha256, str):
        raise MemoryPromotionError("promotion evidence fields are invalid")
    return PromotionEvidence(path, sha256)


def plan_digest_input(plan: PromotionPlan) -> dict[str, object]:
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


def receipt_from_json(value: str) -> PromotionReceipt:
    raw: object = json.loads(value)
    mapping = string_key_mapping(raw, "promotion receipt")
    if mapping is None:
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    evidence_raw = mapping.get("evidence")
    if not is_object_list(evidence_raw):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt evidence is malformed")
    evidence: list[PromotionEvidence] = []
    for item in evidence_raw:
        evidence_item = string_key_mapping(item, "promotion receipt evidence")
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
