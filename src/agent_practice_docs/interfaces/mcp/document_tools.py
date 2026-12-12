from __future__ import annotations

import asyncio
import threading
import time
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.model import (  # noqa: TC001  # FastMCP evaluates enum annotations at runtime
    EdgeKind,
    Kind,
    Level,
    Status,
)
from agent_practice_docs.core.repo import resolve_repo
from agent_practice_docs.core.search_budget import (
    SearchBudget,
    SearchDeadlineExceeded,
    use_search_budget,
)
from agent_practice_docs.interfaces.mcp import helpers
from agent_practice_docs.interfaces.mcp.helpers import (
    BodyMode,
    GraphFormat,
    MarkdownStateMcpError,
    McpObject,
    NeighborDirection,
    SearchView,
    doctor_markdown_state,
    logger,
    markdown_state_preflight_payload,
    repo_parts,
    run_index_tool_in_thread,
)
from agent_practice_docs.interfaces.mcp.state import (
    DEFAULT_GRAPH_LIMIT,
    DEFAULT_NEIGHBORS_LIMIT,
    BaselineUpdate,
    CheckRequest,
    SearchQuery,
)
from agent_practice_docs.workflows.documents import scaffold
from agent_practice_docs.workflows.maintenance.index_health import build_index_health

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.state import (
        LazyTools,
        Tools,
    )


def _context_init_directories(resolved_repo: Path, *, apply: bool) -> list[McpObject]:
    directories: list[McpObject] = []
    for name in scaffold.directories():
        path = resolved_repo / name
        existed = path.exists() or path.is_symlink()
        if apply:
            path.mkdir(parents=True, exist_ok=True)
        directories.append({"path": name, "exists": existed, "created": apply and not existed})
    return directories


def _context_init_files(resolved_repo: Path, *, apply: bool) -> list[McpObject]:
    files: list[McpObject] = []
    for name, content in scaffold.files().items():
        path = resolved_repo / name
        existed = path.exists() or path.is_symlink()
        if apply and not existed:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        files.append({"path": name, "exists": existed, "created": apply and not existed})
    for name, target in scaffold.links().items():
        path = resolved_repo / name
        existed = path.exists() or path.is_symlink()
        if apply and not existed:
            path.symlink_to(target)
        files.append(
            {
                "path": name,
                "exists": existed,
                "created": apply and not existed,
                "symlink_target": target,
            }
        )
    return files


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the document tools on ``mcp``."""
    search_admissions: dict[str, asyncio.Lock] = {}

    @mcp.tool()
    async def agent_practice_docs_search(
        query: str,
        limit: int = 10,
        kinds: list[Kind] | None = None,
        levels: list[Level] | None = None,
        statuses: list[Status] | None = None,
        audiences: list[str] | None = None,
        view: SearchView = "snippet",
        max_snippet_chars: int = 160,
        repo: str | None = None,
    ) -> McpObject:
        """Lifecycle-aware search over the repo's markdown.

        ``compact`` drops the snippet; ``agent_index`` adds the Agent Index map
        + headings instead of prose. ``max_snippet_chars`` caps the snippet
        window (snippet view only; 0 = unlimited). Returns an envelope of
        ``{"retrieval": {"backend", "degraded", "degraded_reason?"}, "results": [...]}``.
        Healthy retrieval has ``degraded: false`` and omits ``degraded_reason``. A fallback has
        ``degraded: true`` with a concrete reason.
        ``refresh_incomplete: true`` means the current lexical refresh could not
        finish before the request deadline; its empty ``results`` are not proof
        that no matching document exists, so callers should retry.
        """
        cancelled = threading.Event()
        deadline = time.monotonic() + helpers.MCP_SEARCH_DEADLINE_SEC
        budget = SearchBudget(deadline, cancelled)
        # Reserve MCP_SEARCH_LEXICAL_RESERVE_SEC (or half the deadline when the
        # deadline is not larger) for the lexical fallback so a slow runner can
        # still return fresh lexical rows before the outer timeout fires.
        lexical_reserve = (
            helpers.MCP_SEARCH_LEXICAL_RESERVE_SEC
            if helpers.MCP_SEARCH_LEXICAL_RESERVE_SEC < helpers.MCP_SEARCH_DEADLINE_SEC
            else helpers.MCP_SEARCH_DEADLINE_SEC * 0.5
        )
        semantic_budget = SearchBudget(deadline - lexical_reserve, cancelled)
        repo_key = str(resolve_repo(repo, default=lazy_tools.repo))
        admission = search_admissions.setdefault(repo_key, asyncio.Lock())

        def release_after_worker(task: asyncio.Task[McpObject]) -> None:
            try:
                task.result()
            except asyncio.CancelledError:
                logger.debug("cancelled MCP search worker finished")
            except SearchDeadlineExceeded:
                logger.debug("cancelled MCP search worker observed its budget")
            except Exception:
                logger.exception("MCP search worker failed after deadline")
            admission.release()

        def search() -> McpObject:
            kind_values = [k.value for k in kinds] if kinds is not None else None
            level_values = [lv.value for lv in levels] if levels is not None else None
            status_values = [s.value for s in statuses] if statuses is not None else None
            tools: Tools | None = None
            try:
                with use_search_budget(semantic_budget):
                    tools = lazy_tools.get(repo)
                    return tools.find_docs(
                        query,
                        limit,
                        kinds=kind_values,
                        levels=level_values,
                        statuses=status_values,
                        audiences=audiences,
                        view=view,
                        max_snippet_chars=max_snippet_chars,
                    )
            except SearchDeadlineExceeded:
                if cancelled.is_set():
                    raise
                if tools is None:
                    return {
                        "retrieval": {
                            "backend": "lexical",
                            "degraded": True,
                            "degraded_reason": "semantic refresh did not complete",
                        },
                        "results": [],
                        "refresh_incomplete": True,
                    }
                try:
                    with use_search_budget(budget):
                        return tools.find_docs_lexical(
                            SearchQuery(
                                query=query,
                                limit=limit,
                                kinds=kind_values,
                                levels=level_values,
                                statuses=status_values,
                                audiences=audiences,
                                view=view,
                                max_snippet_chars=max_snippet_chars,
                            )
                        )
                except SearchDeadlineExceeded:
                    return {
                        "retrieval": {
                            "backend": "lexical",
                            "degraded": True,
                            "degraded_reason": "semantic refresh did not complete",
                        },
                        "results": [],
                        "refresh_incomplete": True,
                    }

        acquired = False
        worker: asyncio.Task[McpObject] | None = None
        try:
            async with asyncio.timeout(budget.remaining_timeout()):
                await admission.acquire()
            acquired = True
            worker = asyncio.create_task(asyncio.to_thread(search))
            async with asyncio.timeout(budget.remaining_timeout()):
                return await asyncio.shield(worker)
        except TimeoutError:
            if worker is not None and worker.done() and not worker.cancelled():
                return worker.result()
            cancelled.set()
            if worker is not None:
                worker.add_done_callback(release_after_worker)
                acquired = False
            return {
                "retrieval": {
                    "backend": "lexical",
                    "degraded": True,
                    "degraded_reason": "semantic refresh still in progress",
                },
                "results": [],
                "refresh_incomplete": True,
            }
        except asyncio.CancelledError:
            cancelled.set()
            if worker is not None:
                worker.add_done_callback(release_after_worker)
                acquired = False
            raise
        except MarkdownStateMcpError as exc:
            return exc.payload
        finally:
            if acquired:
                admission.release()

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_neighbors(
        path: str,
        depth: int = 1,
        edge_kinds: list[EdgeKind] | None = None,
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
                depth,
                edge_kinds=[k.value for k in edge_kinds] if edge_kinds is not None else None,
                direction=direction,
                limit=limit,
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
                include_body,
                body_mode=body_mode,
                heading=heading,
                start_line=start_line,
                end_line=end_line,
                max_chars=max_chars,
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
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        try:
            ready_tools, initializing = lazy_tools.get_or_initializing(resolved_repo)
            if initializing:
                return {
                    "initializing": True,
                    "operation_in_progress": True,
                    "repo": str(resolved_repo),
                }
            if ready_tools is None:
                raise RuntimeError("cold status initialization did not publish tools")
            return ready_tools.status()
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    def agent_practice_docs_doctor_md(repo: str | None = None) -> McpObject:
        """Read-only Markdown state diagnostics for Git-mode indexing."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        return doctor_markdown_state(resolved_repo, cfg)

    @mcp.tool()
    def agent_practice_docs_context_init(
        repo: str | None = None,
        apply: bool = False,
        confirm: bool = False,
    ) -> McpObject:
        """Dry-run or create agent-practice-docs bootstrap files."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        if apply and not confirm:
            raise ValueError("context-init apply requires confirm=True")
        return {
            "ok": True,
            "applied": apply,
            "repo": str(resolved_repo),
            "directories": _context_init_directories(resolved_repo, apply=apply),
            "files": _context_init_files(resolved_repo, apply=apply),
        }

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_reindex(
        repo: str | None = None,
        semantic: bool = False,
        health: bool = False,
    ) -> McpObject:
        """Rebuild the index from disk; lexical unless semantic=True."""
        resolved_repo, cfg, db = repo_parts(repo, default=lazy_tools.repo, create_db_parent=False)
        blocked = markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        health_report = build_index_health(resolved_repo, cfg, db).to_json() if health else None
        try:
            result = lazy_tools.get(resolved_repo).reindex(semantic=semantic)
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
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        try:
            return lazy_tools.get(resolved_repo).check(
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
            agent_practice_docs_search,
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
