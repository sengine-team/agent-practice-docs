"""Validate a promotion request and hash the evidence its claims cite."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    PromotionEvidence,
)
from agent_practice_docs.workflows.promotion.transaction.files import hash_file, safe_existing_file

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.workflows.promotion.models import PromotionClaim, PromotionRequest


def _validate_request_claims(request: PromotionRequest) -> None:
    if not request.claims:
        raise MemoryPromotionError("promotion requires at least one claim")
    claim_ids = [claim.claim_id for claim in request.claims]
    if len(claim_ids) != len(set(claim_ids)) or any(not claim_id for claim_id in claim_ids):
        raise MemoryPromotionError("promotion claim ids must be nonempty and unique")
    if any(not claim.text.strip() for claim in request.claims):
        raise MemoryPromotionError("every promotion claim requires text")
    if request.status == "active" and any(not claim.evidence_paths for claim in request.claims):
        raise MemoryPromotionError("every active promotion claim requires evidence")


def validate_request(request: PromotionRequest) -> None:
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
    _validate_request_claims(request)


def collect_evidence(repo: Path, claims: Sequence[PromotionClaim]) -> tuple[PromotionEvidence, ...]:
    paths = [path for claim in claims for path in claim.evidence_paths]
    if len(paths) != len(set(paths)):
        raise MemoryPromotionError("promotion evidence paths must be unique across claims")
    return tuple(
        PromotionEvidence(path, hash_file(safe_existing_file(repo, path, "promotion evidence")))
        for path in paths
    )
