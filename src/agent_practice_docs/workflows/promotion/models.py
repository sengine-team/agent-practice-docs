"""Promotion errors, request, plan and receipt models, and their JSON conversion."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Literal

PromotionKind = Literal["research", "spec"]


PromotionScope = Literal["repo", "user", "all"]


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
    scope: PromotionScope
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
    scope: PromotionScope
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


def promotion_plan_to_json(plan: PromotionPlan) -> str:
    """Encode a complete, confirmation-ready plan without changing its digest."""
    return json.dumps(asdict(plan), sort_keys=True, separators=(",", ":"))


def plan_digest_input(plan: PromotionPlan) -> dict[str, object]:
    """Every plan field except the digest itself and the output, which output_hash binds."""
    fields: dict[str, object] = asdict(plan)
    return {key: value for key, value in fields.items() if key not in {"plan_digest", "output"}}
