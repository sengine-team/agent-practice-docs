"""The MCP tools that read, check and re-index a repository's documents."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.index.export import DEFAULT_GRAPH_LIMIT, DEFAULT_NEIGHBORS_LIMIT
from agent_practice_docs.interfaces.mcp.document_check import BaselineUpdate, CheckRequest
from agent_practice_docs.interfaces.mcp.document_neighbors import NeighborRequest
from agent_practice_docs.interfaces.mcp.markdown_state import (
    MarkdownStateMcpError,
    doctor_markdown_state,
    markdown_state_preflight_payload,
)
from agent_practice_docs.interfaces.mcp.repo_paths import repo_parts
from agent_practice_docs.interfaces.mcp.tool_contract import (
    BodyMode,
    EdgeKindFilter,
    GraphFormat,
    McpObject,
    NeighborDirection,
    run_index_tool_in_thread,
)
from agent_practice_docs.retrieval.payload import DocBodyRequest
from agent_practice_docs.workflows.documents import scaffold
from agent_practice_docs.workflows.maintenance.index_health import build_index_health

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.lazy_tools import LazyTools


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the document tools on ``mcp``."""

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_neighbors(
        path: str,
        depth: int = 1,
        edge_kinds: EdgeKindFilter | None = None,
        direction: NeighborDirection = "both",
        limit: int = DEFAULT_NEIGHBORS_LIMIT,
        repo: str | None = None,
    ) -> McpObject:
        """Graph neighbors (links + backlinks + convention edges) of a doc.

        Returns at most ``limit`` edges by default (0 = unlimited; negative is rejected).
        """
        try:
            return lazy_tools.get(repo).doc_neighbors(
                path,
                NeighborRequest(
                    depth=depth,
                    edge_kinds=[k.value for k in edge_kinds] if edge_kinds is not None else None,
                    direction=direction,
                    limit=limit,
                ),
            )
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_show(
        path: str,
        body_mode: BodyMode = "none",
        heading: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        max_chars: int = 0,
        include_body: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Fetch a doc's attributes and optionally a body view.

        ``section`` requires ``heading``; ``range`` requires ``start_line``/
        ``end_line`` (1-indexed, inclusive). ``max_chars`` caps section/range
        bodies (0 = unlimited; negative is rejected). ``include_body=True`` is
        equivalent to ``body_mode="full"`` (back-compat). Node-gating +
        path-escape safety run before any body work.
        """
        try:
            return lazy_tools.get(repo).get_doc(
                path,
                DocBodyRequest(
                    body_mode=body_mode,
                    heading=heading,
                    start_line=start_line,
                    end_line=end_line,
                    max_chars=max_chars,
                    include_body=include_body,
                ),
            )
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_graph(
        format: GraphFormat = "json",
        limit: int = DEFAULT_GRAPH_LIMIT,
        repo: str | None = None,
    ) -> McpObject:
        """Return the doc graph; JSON format returns structured nodes/edges.

        Bounds nodes and edges to ``limit`` by default (0 = unlimited; negative is rejected).
        """
        try:
            return lazy_tools.get(repo).graph(format=format, limit=limit)
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_status(repo: str | None = None) -> McpObject:
        """Health summary with backend, embedding health, and configured search intent.

        ``semantic_search_configured``, ``semantic_search_backend``, ``semantic_mode``,
        ``semantic_connect_only``, and ``semantic_device_policy`` are configuration.
        ``semantic_error`` is runtime health, not configured intent or proof a search
        completed semantically. ``last_query_backend`` is the backend that actually
        served the most recent search on this process's ``Tools`` instance for this
        repo (``None`` before any search has run).
        """
        ws = lazy_tools.resolve(repo)
        cfg = load_config(ws.docs_root)
        blocked = markdown_state_preflight_payload(ws.docs_root, cfg, is_sidecar=ws.is_sidecar)
        if blocked is not None:
            return blocked
        try:
            ready_tools, initializing = lazy_tools.get_or_initializing(repo)
            if initializing:
                return {
                    "initializing": True,
                    "operation_in_progress": True,
                    "repo": str(ws.docs_root),
                }
            if ready_tools is None:
                raise RuntimeError("cold status initialization did not publish tools")
            return ready_tools.status()
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    def agent_practice_docs_doctor_md(repo: str | None = None) -> McpObject:
        """Read-only Markdown state diagnostics for Git-mode indexing."""
        ws = lazy_tools.resolve(repo)
        cfg = load_config(ws.docs_root)
        return doctor_markdown_state(ws.docs_root, cfg, is_sidecar=ws.is_sidecar)

    @mcp.tool()
    def agent_practice_docs_context_init(
        repo: str | None = None,
        apply: bool = False,
        confirm: bool = False,
    ) -> McpObject:
        """Dry-run or create agent-practice-docs bootstrap files."""
        # An explicit repo must be a git root itself; never fall back to the server's repo.
        ws = (
            lazy_tools.resolve(None)
            if repo is None
            else scaffold.resolve_target(Path(repo), sidecar=lazy_tools.sidecar)
        )
        if apply and not confirm:
            raise ValueError("context-init apply requires confirm=True")
        dirs, files = scaffold.bootstrap_context(ws.docs_root, apply=apply)
        return {
            "ok": True,
            "applied": apply,
            "repo": str(ws.docs_root),
            "directories": [item.to_json() for item in dirs],
            "files": [item.to_json() for item in files],
        }

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_reindex(
        repo: str | None = None,
        semantic: bool = False,
        health: bool = False,
    ) -> McpObject:
        """Rebuild the index from disk; lexical unless semantic=True."""
        ws = lazy_tools.resolve(repo)
        resolved_repo, cfg, db = repo_parts(
            repo, default=lazy_tools.repo, sidecar=lazy_tools.sidecar, create_db_parent=False
        )
        blocked = markdown_state_preflight_payload(resolved_repo, cfg, is_sidecar=ws.is_sidecar)
        if blocked is not None:
            return blocked
        health_report = build_index_health(resolved_repo, cfg, db).to_json() if health else None
        try:
            result = lazy_tools.get(repo).reindex(semantic=semantic)
        except MarkdownStateMcpError as exc:
            return exc.payload
        if result.get("ok") is False:
            return result
        if health_report is not None:
            result["health"] = health_report
        return result

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_check(
        strict: bool = False,
        advisory: bool = False,
        summary: bool = False,
        types: list[str] | None = None,
        limit: int | None = None,
        baseline: str | None = None,
        apply: bool = False,
        confirm: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Lifecycle/link issues with optional .agent-practice-docs baseline handling."""
        ws = lazy_tools.resolve(repo)
        cfg = load_config(ws.docs_root)
        blocked = markdown_state_preflight_payload(ws.docs_root, cfg, is_sidecar=ws.is_sidecar)
        if blocked is not None:
            return blocked
        try:
            return lazy_tools.get(repo).check(
                CheckRequest(
                    types=types,
                    limit=limit,
                    strict=strict,
                    advisory=advisory,
                    summary=summary,
                    baseline=BaselineUpdate(path=baseline, apply=apply, confirm=confirm),
                )
            )
        except MarkdownStateMcpError as exc:
            return exc.payload

    if not all(
        callable(tool)
        for tool in (
            agent_practice_docs_neighbors,
            agent_practice_docs_show,
            agent_practice_docs_graph,
            agent_practice_docs_status,
            agent_practice_docs_doctor_md,
            agent_practice_docs_context_init,
            agent_practice_docs_reindex,
            agent_practice_docs_check,
        )
    ):
        raise RuntimeError("MCP tool registration failed")
