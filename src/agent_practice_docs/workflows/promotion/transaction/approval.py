"""Validate that an approval artifact binds a promotion's output, claims and evidence."""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    PromotionClaim,
    PromotionEvidence,
)
from agent_practice_docs.workflows.promotion.transaction.approval_record import approval_record
from agent_practice_docs.workflows.promotion.transaction.files import (
    read_regular_file,
)
from agent_practice_docs.workflows.promotion.values import is_object_list, string_key_mapping

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

_PROOF_FIELDS = frozenset({"path", "sha256", "method", "result"})


def _validate_proof_binding(proof: object, evidence_hashes: Mapping[str, str]) -> str:
    proof_binding = string_key_mapping(proof, "promotion approval evidence")
    if proof_binding is None or frozenset(proof_binding) != _PROOF_FIELDS:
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
    return evidence_path


def _validate_approval_claim(
    item: object,
    observed: dict[str, set[str]],
    evidence_hashes: Mapping[str, str],
) -> None:
    proof_claim = string_key_mapping(item, "promotion approval claim")
    if proof_claim is None or set(proof_claim) != {"id", "evidence"}:
        raise MemoryPromotionError("promotion approval claim is malformed")
    claim_id = proof_claim.get("id")
    claim_evidence = proof_claim.get("evidence")
    if not isinstance(claim_id, str) or claim_id in observed or not is_object_list(claim_evidence):
        raise MemoryPromotionError("promotion approval claims must be unique and structured")
    observed[claim_id] = {
        _validate_proof_binding(proof, evidence_hashes) for proof in claim_evidence
    }


def _validate_approval_claims(
    approval_claims: object,
    claims: Sequence[PromotionClaim],
    evidence: Sequence[PromotionEvidence],
) -> None:
    if not is_object_list(approval_claims):
        raise MemoryPromotionError("promotion approval claims must be a list")
    expected = {claim.claim_id: set(claim.evidence_paths) for claim in claims}
    observed: dict[str, set[str]] = {}
    evidence_hashes = {item.path: item.sha256 for item in evidence}
    for item in approval_claims:
        _validate_approval_claim(item, observed, evidence_hashes)
    if observed != expected:
        raise MemoryPromotionError("promotion approval does not bind every claim and evidence path")


def validate_approval(
    path: Path,
    output_hash: str,
    claims: Sequence[PromotionClaim],
    evidence: Sequence[PromotionEvidence],
) -> str:
    approval_bytes = read_regular_file(path, "promotion approval")
    try:
        approval_text = approval_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MemoryPromotionError("promotion approval is not valid UTF-8") from exc
    parsed = parse_markdown(approval_text)
    metadata_status = None if parsed.metadata is None else parsed.metadata.get("status")
    agent_status = None if parsed.agent_index is None else parsed.agent_index.get("status")
    if metadata_status != "active" or agent_status != "active":
        raise MemoryPromotionError("promotion approval must be a declared active governed artifact")
    record = approval_record(approval_text)
    if record.get("proposed_output_sha256") != output_hash:
        raise MemoryPromotionError("promotion approval output hash does not match the plan")
    approver = record.get("approver")
    expires_at = record.get("expires_at")
    if not isinstance(approver, str) or not approver.strip() or not isinstance(expires_at, str):
        raise MemoryPromotionError("promotion approval lacks approver identity or expiry")
    expiry = _parse_expiry(expires_at)
    if expiry is None or expiry <= datetime.now(UTC):
        raise MemoryPromotionError("promotion approval is expired or has an unknown expiry")
    _validate_approval_claims(record.get("claims"), claims, evidence)
    return hashlib.sha256(approval_bytes).hexdigest()


def _parse_expiry(value: str) -> datetime | None:
    if len(value) == 10:
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            return None
        return datetime.combine(parsed_date, datetime.min.time(), UTC)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)
