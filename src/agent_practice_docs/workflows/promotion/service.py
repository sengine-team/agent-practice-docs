"""Shared command and MCP service for scoped private memory."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Literal, Required, TypedDict

from agent_practice_docs.memory.config import load_memory_config, select_memory_profile
from agent_practice_docs.memory.identity import (
    MemoryIdentityError,
    resolve_memory_repo_identity,
)
from agent_practice_docs.memory.search.retrieval import (
    MemoryRetrieval,
    MemoryScopeRequest,
    MemorySearchScope,
)
from agent_practice_docs.memory.search.store import DefaultMemoryEmbeddingTransport, MemoryIndex
from agent_practice_docs.memory.search.wakeup import build_wakeup_packet
from agent_practice_docs.workflows.promotion.models import (
    promotion_plan_from_json,
    promotion_request_from_json,
)
from agent_practice_docs.workflows.promotion.promoter import MemoryPromotionService

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.memory.identity import MemoryRepoIdentity

MemoryOperation = Literal[
    "status",
    "reindex",
    "search",
    "show",
    "wakeup",
    "promote-plan",
    "promote-apply",
]
_OPERATIONS: tuple[MemoryOperation, ...] = (
    "status",
    "reindex",
    "search",
    "show",
    "wakeup",
    "promote-plan",
    "promote-apply",
)
_SCOPES: tuple[MemorySearchScope, ...] = ("repo", "user", "all")


class MemorySuccessEnvelope(TypedDict, total=False):
    """The shared success envelope emitted by CLI and MCP memory operations."""

    ok: Required[Literal[True]]
    operation: Required[MemoryOperation]
    status: object
    repo_identity: object
    result: object
    results: object
    packet: object
    report: object


class MemoryErrorEnvelope(TypedDict):
    """The shared failure envelope emitted by CLI and MCP memory operations."""

    ok: Literal[False]
    operation: str
    error: str
    message: str


MemoryEnvelope = MemorySuccessEnvelope | MemoryErrorEnvelope


def memory_service(
    operation: str,
    *,
    repo: Path,
    profile_name: str | None,
    config_path: Path | None,
    scope: str = "repo",
    repo_id: str | None = None,
    query: str | None = None,
    entry_id: str | None = None,
    limit: int | None = None,
    max_characters: int = 6_000,
    promotion_request_json: str | None = None,
    promotion_plan_json: str | None = None,
    confirmation_digest: str | None = None,
) -> MemoryEnvelope:
    """Perform one memory operation and return its surface-neutral JSON envelope."""
    try:
        selected_operation = _parse_operation(operation)
        config = load_memory_config(config_path)
        profile = select_memory_profile(config, profile_name)
        index = MemoryIndex(config, profile)
        if selected_operation == "status":
            status = index.status()
            response: MemorySuccessEnvelope = {
                "ok": True,
                "operation": selected_operation,
                "status": asdict(status),
            }
            try:
                identity = resolve_memory_repo_identity(repo)
            except MemoryIdentityError:
                return response
            response["repo_identity"] = _repo_identity_payload(identity)
            return response
        if selected_operation == "reindex":
            result = index.reindex(DefaultMemoryEmbeddingTransport())
            return {"ok": True, "operation": selected_operation, "result": asdict(result)}
        if selected_operation == "promote-plan":
            if promotion_request_json is None:
                raise ValueError("memory promote-plan requires promotion_request_json")
            current_repo_id = _require_current_repo_id(repo)
            plan = MemoryPromotionService(
                repo=repo, index=index, current_repo_id=current_repo_id
            ).plan(promotion_request_from_json(promotion_request_json))
            return {"ok": True, "operation": selected_operation, "result": asdict(plan)}
        if selected_operation == "promote-apply":
            if promotion_plan_json is None or confirmation_digest is None:
                raise ValueError("memory promote-apply requires plan and exact confirmation digest")
            current_repo_id = _require_current_repo_id(repo)
            receipt = MemoryPromotionService(
                repo=repo, index=index, current_repo_id=current_repo_id
            ).apply(
                promotion_plan_from_json(promotion_plan_json),
                confirmation_digest=confirmation_digest,
            )
            return {"ok": True, "operation": selected_operation, "result": asdict(receipt)}
        retrieval = MemoryRetrieval(index)
        request = MemoryScopeRequest(_parse_scope(scope), repo_id)
        current_repo_id = _current_repo_id(repo, request)
        if selected_operation == "search":
            if query is None:
                raise ValueError("memory search requires a query")
            search_limit = 10 if limit is None else limit
            result = retrieval.search(
                query, request=request, current_repo_id=current_repo_id, limit=search_limit
            )
            return {"ok": True, "operation": selected_operation, "results": asdict(result)}
        if selected_operation == "wakeup":
            wakeup_limit = 8 if limit is None else limit
            packet = build_wakeup_packet(
                retrieval,
                request=request,
                current_repo_id=current_repo_id,
                limit=wakeup_limit,
                max_characters=max_characters,
            )
            return {
                "ok": True,
                "operation": selected_operation,
                "packet": asdict(packet),
                "report": asdict(retrieval.serving_report()),
            }
        if entry_id is None:
            raise ValueError("memory show requires an entry id")
        result = retrieval.show(entry_id, request=request, current_repo_id=current_repo_id)
        return {
            "ok": True,
            "operation": selected_operation,
            "result": asdict(result) if result else None,
            "report": asdict(retrieval.serving_report()),
        }
    except Exception as exc:
        return {
            "ok": False,
            "operation": operation,
            "error": exc.__class__.__name__,
            "message": str(exc),
        }


def _parse_operation(operation: str) -> MemoryOperation:
    for candidate in _OPERATIONS:
        if candidate == operation:
            return candidate
    raise ValueError(f"unsupported memory operation: {operation}")


def _parse_scope(scope: str) -> MemorySearchScope:
    for candidate in _SCOPES:
        if candidate == scope:
            return candidate
    raise ValueError("memory scope must be repo, user, or all")


def _current_repo_id(repo: Path, request: MemoryScopeRequest) -> str | None:
    """Resolve local repository identity only for an implicit repository namespace."""
    if request.scope == "user" or request.repo_id is not None:
        return None
    return _require_current_repo_id(repo)


def _require_current_repo_id(repo: Path) -> str:
    """Resolve the local repository namespace for an operation that requires it."""
    return resolve_memory_repo_identity(repo).repo_id


def _repo_identity_payload(identity: MemoryRepoIdentity) -> dict[str, str | bool]:
    """Describe a resolved repository namespace without exposing remote details."""
    return {
        "repo_id": identity.repo_id,
        "path_dependent": identity.path_dependent,
        "method": identity.method,
        "explanation": (
            "repository identity uses its local Git common-directory path; "
            "set [memory].repo_id in agent-practice-docs.toml to make it portable"
            if identity.path_dependent
            else "repository identity derives from configured repository identity inputs"
        ),
    }
