"""Validate promotion requests, evidence and approval artifacts."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping as MappingABC
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, TypeGuard

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from yaml.tokens import AliasToken

from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    PromotionClaim,
    PromotionEvidence,
    PromotionRequest,
)
from agent_practice_docs.workflows.promotion.transaction.files import (
    hash_file,
    read_regular_file,
    safe_existing_file,
)
from agent_practice_docs.workflows.promotion.values import is_object_list, string_key_mapping

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

_PROOF_FIELDS = frozenset({"path", "sha256", "method", "result"})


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
    record = _approval_record(approval_text)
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


def _approval_record(text: str) -> Mapping[str, object]:
    if not text.startswith("---\n"):
        raise MemoryPromotionError("promotion approval requires YAML frontmatter")
    closing = text.find("\n---", 4)
    if closing < 0:
        raise MemoryPromotionError("promotion approval frontmatter is malformed")
    frontmatter = text[4:closing]
    _reject_approval_aliases(frontmatter)
    _reject_duplicate_approval_keys(frontmatter)
    raw: object = yaml.safe_load(frontmatter)
    normalized = _normalize_approval_yaml(raw)
    mapping = string_key_mapping(normalized, "promotion approval frontmatter")
    if mapping is None:
        raise MemoryPromotionError("promotion approval frontmatter must be a mapping")
    record = string_key_mapping(mapping.get("promotion_approval"), "promotion approval record")
    if record is None:
        raise MemoryPromotionError("promotion approval record is missing")
    if set(record) != {"proposed_output_sha256", "approver", "expires_at", "claims"}:
        raise MemoryPromotionError("promotion approval record has unsupported fields")
    return record


def _is_object_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, MappingABC)


def _normalize_approval_yaml(value: object) -> object:
    """Accept YAML's date scalars while rejecting non-JSON approval values."""
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if is_object_list(value):
        return [_normalize_approval_yaml(item) for item in value]
    if _is_object_mapping(value):
        result: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise MemoryPromotionError("promotion approval mapping keys must be strings")
            result[key] = _normalize_approval_yaml(item)
        return result
    raise MemoryPromotionError("promotion approval includes an unsupported YAML value")


def _reject_approval_aliases(frontmatter: str) -> None:
    """Keep approval binding trees finite and literal before safe YAML loading."""
    loader: object = yaml.SafeLoader(frontmatter)
    try:
        while _loader_has_token(loader):
            token = _loader_call(loader, "get_token", "scanner")
            if isinstance(token, AliasToken):
                raise MemoryPromotionError("promotion approval YAML aliases are not supported")
    except yaml.YAMLError as exc:
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML") from exc
    finally:
        _loader_dispose(loader)


def _reject_duplicate_approval_keys(frontmatter: str) -> None:
    """Reject ambiguous YAML mappings before safe loading collapses duplicate keys."""
    loader: object = yaml.SafeLoader(frontmatter)
    try:
        document = _loader_call(loader, "get_single_node", "parser")
    except yaml.YAMLError as exc:
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML") from exc
    finally:
        _loader_dispose(loader)
    if document is None or not isinstance(document, Node):
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML")
    _reject_duplicate_mapping_keys(document)


def _reject_duplicate_mapping_keys(node: Node) -> None:
    if isinstance(node, MappingNode):
        keys: set[str] = set()
        for key, value in node.value:
            if not isinstance(key, ScalarNode):
                raise MemoryPromotionError("promotion approval mapping keys must be scalars")
            if key.value in keys:
                raise MemoryPromotionError("promotion approval YAML has duplicate mapping keys")
            keys.add(key.value)
            _reject_duplicate_mapping_keys(value)
        return
    if isinstance(node, SequenceNode):
        for item in node.value:
            _reject_duplicate_mapping_keys(item)


def _loader_has_token(loader: object) -> bool:
    candidate = getattr(loader, "check_token", None)
    if not callable(candidate):
        raise MemoryPromotionError("promotion approval YAML scanner is unavailable")
    checked: object = candidate()
    if not isinstance(checked, bool):
        raise MemoryPromotionError("promotion approval YAML scanner is malformed")
    return checked


def _loader_call(loader: object, method: str, role: str) -> object:
    candidate = getattr(loader, method, None)
    if not callable(candidate):
        raise MemoryPromotionError(f"promotion approval YAML {role} is unavailable")
    return candidate()


def _loader_dispose(loader: object) -> None:
    candidate = getattr(loader, "dispose", None)
    if callable(candidate):
        candidate()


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
