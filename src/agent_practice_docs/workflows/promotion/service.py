"""Shared command and MCP service for scoped private memory."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Literal, Required, TypedDict

from agent_practice_docs.memory.config import load_memory_config, select_memory_profile
from agent_practice_docs.memory.identity import (
    MemoryIdentityError,
    resolve_memory_repo_identity,
)
from agent_practice_docs.memory.search import (
    DefaultMemoryEmbeddingTransport,
    MemoryDatabaseError,
    MemoryIndex,
    MemoryRetrieval,
    MemoryScopeRequest,
    MemorySearchScope,
    MemoryWakeupLimits,
    build_wakeup_packet,
)
from agent_practice_docs.workflows.promotion.decoding import (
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
logger = logging.getLogger(__name__)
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


@dataclass(frozen=True)
class MemoryOptions:
    """The operation-specific inputs of one memory call; each operation reads its own."""

    scope: str = "repo"
    repo_id: str | None = None
    query: str | None = None
    entry_id: str | None = None
    limit: int | None = None
    max_characters: int = 6_000
    promotion_request_json: str | None = None
    promotion_plan_json: str | None = None
    confirmation_digest: str | None = None


@dataclass(frozen=True)
class _MemoryCall:
    repo: Path
    index: MemoryIndex
    options: MemoryOptions


def memory_service(
    operation: str,
    *,
    repo: Path,
    profile_name: str | None,
    config_path: Path | None,
    options: MemoryOptions | None = None,
) -> MemoryEnvelope:
    """Perform one memory operation and return its surface-neutral JSON envelope."""
    try:
        selected_operation = _parse_operation(operation)
        config = load_memory_config(config_path)
        profile = select_memory_profile(config, profile_name)
        call = _MemoryCall(repo, MemoryIndex(config, profile), options or MemoryOptions())
        return _run(selected_operation, call)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError, MemoryDatabaseError) as exc:
        return _error_envelope(operation, exc)
    except Exception as exc:
        logger.exception("memory %s failed unexpectedly", operation)
        return _error_envelope(operation, exc)


def _error_envelope(operation: str, exc: Exception) -> MemoryErrorEnvelope:
    return {
        "ok": False,
        "operation": operation,
        "error": exc.__class__.__name__,
        "message": str(exc),
    }


def _run(operation: MemoryOperation, call: _MemoryCall) -> MemorySuccessEnvelope:
    match operation:
        case "status":
            return _status(call)
        case "reindex":
            result = call.index.reindex(DefaultMemoryEmbeddingTransport())
            return {"ok": True, "operation": operation, "result": asdict(result)}
        case "promote-plan":
            return _promote_plan(call)
        case "promote-apply":
            return _promote_apply(call)
        case "search" | "show" | "wakeup":
            return _read(operation, call)


def _status(call: _MemoryCall) -> MemorySuccessEnvelope:
    response: MemorySuccessEnvelope = {
        "ok": True,
        "operation": "status",
        "status": asdict(call.index.status()),
    }
    try:
        identity = resolve_memory_repo_identity(call.repo)
    except MemoryIdentityError:
        return response
    response["repo_identity"] = _repo_identity_payload(identity)
    return response


def _promotion_service(call: _MemoryCall) -> MemoryPromotionService:
    return MemoryPromotionService(
        repo=call.repo, index=call.index, current_repo_id=_require_current_repo_id(call.repo)
    )


def _promote_plan(call: _MemoryCall) -> MemorySuccessEnvelope:
    request_json = call.options.promotion_request_json
    if request_json is None:
        raise ValueError("memory promote-plan requires promotion_request_json")
    plan = _promotion_service(call).plan(promotion_request_from_json(request_json))
    return {"ok": True, "operation": "promote-plan", "result": asdict(plan)}


def _promote_apply(call: _MemoryCall) -> MemorySuccessEnvelope:
    plan_json = call.options.promotion_plan_json
    digest = call.options.confirmation_digest
    if plan_json is None or digest is None:
        raise ValueError("memory promote-apply requires plan and exact confirmation digest")
    receipt = _promotion_service(call).apply(
        promotion_plan_from_json(plan_json), confirmation_digest=digest
    )
    return {"ok": True, "operation": "promote-apply", "result": asdict(receipt)}


def _read(
    operation: Literal["search", "show", "wakeup"], call: _MemoryCall
) -> MemorySuccessEnvelope:
    options = call.options
    retrieval = MemoryRetrieval(call.index)
    request = MemoryScopeRequest(_parse_scope(options.scope), options.repo_id)
    current_repo_id = _current_repo_id(call.repo, request)
    if operation == "search":
        if options.query is None:
            raise ValueError("memory search requires a query")
        hits = retrieval.search(
            options.query,
            request=request,
            current_repo_id=current_repo_id,
            limit=10 if options.limit is None else options.limit,
        )
        return {"ok": True, "operation": operation, "results": asdict(hits)}
    if operation == "wakeup":
        packet = build_wakeup_packet(
            retrieval,
            request=request,
            current_repo_id=current_repo_id,
            limits=MemoryWakeupLimits(
                limit=8 if options.limit is None else options.limit,
                max_characters=options.max_characters,
            ),
        )
        return {
            "ok": True,
            "operation": operation,
            "packet": asdict(packet),
            "report": asdict(retrieval.serving_report()),
        }
    if options.entry_id is None:
        raise ValueError("memory show requires an entry id")
    entry = retrieval.show(options.entry_id, request=request, current_repo_id=current_repo_id)
    return {
        "ok": True,
        "operation": operation,
        "result": asdict(entry) if entry else None,
        "report": asdict(retrieval.serving_report()),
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
