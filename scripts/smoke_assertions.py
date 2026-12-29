"""Build the smoke test's tool calls and judge what the MCP server answered."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from scripts.smoke_manifest import json_object

if TYPE_CHECKING:
    from pathlib import Path


def find_docs_tool_args(query: str, limit: int, repo: Path | None) -> dict[str, object]:
    args: dict[str, object] = {"query": query, "limit": limit}
    if repo is not None:
        args["repo"] = str(repo)
    return args


def status_tool_args(repo: Path | None) -> dict[str, object]:
    if repo is None:
        return {}
    return {"repo": str(repo)}


def status_backend(result: dict[str, object]) -> tuple[str | None, bool]:
    structured = json_object(result.get("structuredContent"), "status structuredContent")
    status = json_object(structured.get("result"), "status result")
    backend = status.get("backend")
    embeddings_available = status.get("embeddings_available") is True
    return (backend if isinstance(backend, str) else None, embeddings_available)


def assert_find_hits(result: dict[str, object], expected_paths: list[str]) -> None:
    structured = json_object(result.get("structuredContent"), "call_tool structuredContent")
    envelope = json_object(structured.get("result"), "find_docs structured result")
    _assert_retrieval(envelope.get("retrieval"))
    hits = envelope.get("results")
    if not isinstance(hits, list):
        raise TypeError("find_docs envelope must carry a 'results' list")
    if not expected_paths:
        return
    hit_items = cast("list[object]", hits)
    paths = {
        item.get("path") for item in (json_object(item, "find_docs hit") for item in hit_items)
    }
    missing = set(expected_paths) - paths
    if missing:
        raise RuntimeError(
            f"find_docs did not return expected paths {sorted(missing)}; got {paths}"
        )


def _assert_retrieval(value: object) -> None:
    retrieval = json_object(value, "find_docs retrieval")
    backend = retrieval.get("backend")
    if backend not in {"hybrid", "lexical"}:
        raise TypeError("find_docs retrieval must carry a backend of 'hybrid' or 'lexical'")
    degraded = retrieval.get("degraded")
    if not isinstance(degraded, bool):
        raise TypeError("find_docs retrieval must carry a boolean 'degraded'")
    has_reason = "degraded_reason" in retrieval
    reason = retrieval.get("degraded_reason")
    if degraded:
        if not isinstance(reason, str) or not reason.strip():
            raise RuntimeError(
                "degraded find_docs retrieval must carry a concrete 'degraded_reason'"
            )
    elif has_reason:
        raise RuntimeError("healthy find_docs retrieval must omit 'degraded_reason'")


def assert_status(result: dict[str, object], expected_backend: str) -> None:
    structured = json_object(result.get("structuredContent"), "status structuredContent")
    status = json_object(structured.get("result"), "status result")
    backend = status.get("backend")
    if backend != expected_backend:
        raise RuntimeError(f"expected backend {expected_backend!r}; got {backend!r}")
    if expected_backend == "hybrid" and status.get("embeddings_available") is not True:
        raise RuntimeError("expected hybrid backend with embeddings_available=true")
