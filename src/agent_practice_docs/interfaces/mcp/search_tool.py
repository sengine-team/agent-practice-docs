"""The MCP search tool: one search per repository at a time, each inside a deadline."""

from __future__ import annotations

import asyncio
import functools
import logging
import threading
import time
from typing import TYPE_CHECKING

from agent_practice_docs.core.search_budget import (
    SearchBudget,
    SearchDeadlineExceeded,
    use_search_budget,
)
from agent_practice_docs.interfaces.mcp import search_deadline
from agent_practice_docs.interfaces.mcp.markdown_state import MarkdownStateMcpError
from agent_practice_docs.interfaces.mcp.tool_contract import (
    KindFilter,
    LevelFilter,
    McpObject,
    SearchView,
    StatusFilter,
    as_mcp_object,
)
from agent_practice_docs.retrieval.search import SearchOptions

if TYPE_CHECKING:
    from collections.abc import Sequence
    from enum import Enum

    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.lazy_tools import LazyTools
    from agent_practice_docs.interfaces.mcp.state import Tools

logger = logging.getLogger(__name__)


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the search tool on ``mcp``."""
    admissions: dict[str, asyncio.Lock] = {}

    @mcp.tool()
    async def agent_practice_docs_search(
        query: str,
        limit: int = 10,
        kinds: KindFilter | None = None,
        levels: LevelFilter | None = None,
        statuses: StatusFilter | None = None,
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
        options = SearchOptions(
            kinds=_values(kinds),
            levels=_values(levels),
            statuses=_values(statuses),
            audiences=audiences,
            limit=limit,
            view=view,
            max_snippet_chars=max_snippet_chars,
        )
        search = _BoundedSearch(lazy_tools, repo, query, options)
        ws = lazy_tools.resolve(repo)
        admission = admissions.setdefault(f"{ws.docs_root}\0{ws.app_root}", asyncio.Lock())
        return await search.run(admission)

    if not callable(agent_practice_docs_search):
        raise RuntimeError("MCP tool registration failed")


def _values(members: Sequence[Enum] | None) -> list[str] | None:
    return None if members is None else [str(member.value) for member in members]


class _BoundedSearch:
    """One search whose deadline starts when this object is created."""

    def __init__(
        self, lazy_tools: LazyTools, repo: str | None, query: str, options: SearchOptions
    ) -> None:
        self._lazy_tools = lazy_tools
        self._repo = repo
        self._query = query
        self._options = options
        self._cancelled = threading.Event()
        limit = search_deadline.MCP_SEARCH_DEADLINE_SEC
        deadline = time.monotonic() + limit
        self._budget = SearchBudget(deadline, self._cancelled)
        # Keep time for the lexical fallback, at most half the limit, so a slow runner can
        # still return fresh lexical rows before the outer timeout fires.
        reserve = search_deadline.MCP_SEARCH_LEXICAL_RESERVE_SEC
        if reserve >= limit:
            reserve = limit * 0.5
        self._semantic_budget = SearchBudget(deadline - reserve, self._cancelled)

    async def run(self, admission: asyncio.Lock) -> McpObject:
        """Search in a worker thread while holding the repository's *admission* lock.

        A worker that outlives the deadline, or a cancelled call, keeps the lock until it ends,
        so slow searches of one repository cannot pile up.
        """
        try:
            async with asyncio.timeout(self._budget.remaining_timeout()):
                await admission.acquire()
        except TimeoutError:
            return _refresh_incomplete("semantic refresh still in progress")
        worker = asyncio.create_task(asyncio.to_thread(self._search))
        abandoned = False
        try:
            async with asyncio.timeout(self._budget.remaining_timeout()):
                return await asyncio.shield(worker)
        except TimeoutError:
            if worker.done() and not worker.cancelled():
                return worker.result()
            abandoned = True
            return _refresh_incomplete("semantic refresh still in progress")
        except asyncio.CancelledError:
            abandoned = True
            raise
        except MarkdownStateMcpError as exc:
            return exc.payload
        finally:
            if abandoned:
                self._cancelled.set()
                worker.add_done_callback(functools.partial(_release_after_worker, admission))
            else:
                admission.release()

    def _search(self) -> McpObject:
        """Search with vectors; when that takes too long, serve lexical rows instead."""
        tools: Tools | None = None
        try:
            with use_search_budget(self._semantic_budget):
                tools = self._lazy_tools.get(self._repo)
                return tools.find_docs(self._query, self._options)
        except SearchDeadlineExceeded:
            if self._cancelled.is_set():
                raise
        if tools is None:
            return _refresh_incomplete("semantic refresh did not complete")
        try:
            with use_search_budget(self._budget):
                return tools.find_docs_lexical(self._query, self._options)
        except SearchDeadlineExceeded:
            return _refresh_incomplete("semantic refresh did not complete")


def _refresh_incomplete(reason: str) -> McpObject:
    return as_mcp_object(
        {
            "retrieval": {"backend": "lexical", "degraded": True, "degraded_reason": reason},
            "results": [],
            "refresh_incomplete": True,
        }
    )


def _release_after_worker(admission: asyncio.Lock, worker: asyncio.Task[McpObject]) -> None:
    try:
        worker.result()
    except asyncio.CancelledError:
        logger.debug("cancelled MCP search worker finished")
    except SearchDeadlineExceeded:
        logger.debug("cancelled MCP search worker observed its budget")
    except Exception:
        logger.exception("MCP search worker failed after deadline")
    admission.release()
