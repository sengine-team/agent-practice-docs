"""MCP status while search or reindex holds the repository, and cold initialization."""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from tests.conftest import make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)
from tests.interfaces.mcp.server_support import (
    seed_vectors as _seed_vectors,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.indexer import Index
    from agent_practice_docs.index.store.backend import RetrievalReport
    from agent_practice_docs.interfaces.mcp.helpers import McpObject
    from agent_practice_docs.interfaces.mcp.state import Tools
    from agent_practice_docs.retrieval.search import SearchHit


def test_agent_practice_docs_search_does_not_block_the_mcp_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow search leaves the event loop free for an independent status request."""
    import asyncio
    import time

    from agent_practice_docs.interfaces.mcp import build_server
    from agent_practice_docs.interfaces.mcp.state import Tools

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    original_find_docs = Tools.find_docs

    def slow_find_docs(
        self: Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> McpObject:
        time.sleep(0.2)
        return original_find_docs(
            self,
            query,
            limit,
            kinds=kinds,
            levels=levels,
            statuses=statuses,
            audiences=audiences,
            view=view,
            max_snippet_chars=max_snippet_chars,
        )

    monkeypatch.setattr(Tools, "find_docs", slow_find_docs)

    async def call_tools() -> object:
        started = time.monotonic()
        search_task = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.sleep(0.02)
        status_task = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)})
        )
        graph_task = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_graph", {"repo": str(repo)})
        )
        await asyncio.sleep(0.02)
        assert time.monotonic() - started < 0.1
        status = await status_task
        await graph_task
        await search_task
        return status

    status = asyncio.run(call_tools())

    assert _mcp_object(status)["node_count"] == 1


def test_agent_practice_docs_status_returns_snapshot_while_search_holds_repository_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status does not wait for a warm search that is executing its query under the lock."""
    import asyncio
    import time

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    entered = threading.Event()
    lexical_index = server_state.build_tools(repo).index
    original_build_index = server_state.build_index
    original_search = server_state.search_docs_with_report

    def bind_semantic_build(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        if semantic:
            return lexical_index
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    def slow_search(
        index: Index,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
        include_stale: bool = True,
    ) -> tuple[list[SearchHit], RetrievalReport]:
        entered.set()
        time.sleep(0.2)
        return original_search(
            index,
            query,
            kinds=kinds,
            levels=levels,
            statuses=statuses,
            audiences=audiences,
            view=view,
            max_snippet_chars=max_snippet_chars,
            include_stale=include_stale,
            limit=limit,
        )

    monkeypatch.setattr(server_state, "build_index", bind_semantic_build)
    monkeypatch.setattr(server_state, "search_docs_with_report", slow_search)

    async def search_then_status() -> tuple[object, float]:
        search = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.wait_for(asyncio.to_thread(entered.wait), timeout=0.5)
        started = time.monotonic()
        status = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)})
        elapsed = time.monotonic() - started
        await search
        return status, elapsed

    status, elapsed = asyncio.run(search_then_status())

    assert elapsed < 0.1
    assert _mcp_object(status)["operation_in_progress"] is True


def test_status_keeps_published_vector_health_during_reindex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status never combines the prior graph with a partially rewritten vector table."""
    import sqlite3

    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    initial_tools = server_state.build_tools(repo)
    _seed_vectors(initial_tools.db, 2)
    tools = server_state.build_tools(repo)
    original_build_index = server_state.build_index
    partial_vectors_written = threading.Event()
    finish_reindex = threading.Event()
    status_done = threading.Event()
    statuses: list[dict[str, object]] = []

    def slow_reindex(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        con = sqlite3.connect(db_path)
        try:
            con.execute("DELETE FROM chunk_meta")
            con.executemany(
                "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?, NULL, ?)",
                [(f"partial-{number}.md", "partial") for number in range(7)],
            )
            con.commit()
        finally:
            con.close()
        partial_vectors_written.set()
        assert finish_reindex.wait(timeout=1.0)
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    def collect_status() -> None:
        statuses.append(tools.status())
        status_done.set()

    monkeypatch.setattr(server_state, "build_index", slow_reindex)
    reindex_thread = threading.Thread(target=tools.reindex)
    reindex_thread.start()
    assert partial_vectors_written.wait(timeout=1.0)
    status_thread = threading.Thread(target=collect_status)
    status_thread.start()
    try:
        assert status_done.wait(timeout=0.1)
    finally:
        finish_reindex.set()
        reindex_thread.join(timeout=1.0)
        status_thread.join(timeout=1.0)

    assert not reindex_thread.is_alive()
    assert not status_thread.is_alive()
    assert statuses[0]["vector_count"] == 2
    assert statuses[0]["refresh_in_progress"] is True


def test_status_snapshot_is_not_torn_after_index_assignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status keeps the old index and health together until one snapshot is published."""
    import sqlite3

    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    first_tools = server_state.build_tools(repo)
    _seed_vectors(first_tools.db, 2)
    tools = server_state.build_tools(repo)
    (repo / "docs" / "b.md").write_text("# Beta\n\nnew document\n")
    rebuilt = server_state.build_index(repo, tools.index.config, tools.db, semantic=False)
    con = sqlite3.connect(tools.db)
    try:
        con.execute("DELETE FROM chunk_meta")
        con.executemany(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?, NULL, ?)",
            [(f"partial-{number}.md", "partial") for number in range(7)],
        )
        con.commit()
    finally:
        con.close()

    # This is the publication interleaving: a rebuild has assigned the new
    # Index but has not yet assigned its one immutable status snapshot.
    tools.index = rebuilt
    original_build_index = server_state.build_index
    entered_refresh = threading.Event()
    finish_refresh = threading.Event()

    def pause_reindex(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        entered_refresh.set()
        assert finish_refresh.wait(timeout=1.0)
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    monkeypatch.setattr(server_state, "build_index", pause_reindex)
    reindex_thread = threading.Thread(target=tools.reindex)
    reindex_thread.start()
    assert entered_refresh.wait(timeout=1.0)
    status = tools.status()
    finish_refresh.set()
    reindex_thread.join(timeout=1.0)

    assert not reindex_thread.is_alive()
    assert status["node_count"] == 1
    assert status["vector_count"] == 2


def test_cold_status_returns_initializing_while_search_builds_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concurrent cold status responds instead of waiting for another tool's initialization."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    original_build_tools = server_state.build_tools
    initialization_started = threading.Event()
    finish_initialization = threading.Event()

    def slow_build_tools(repo_path: Path, *, semantic: bool = False) -> server_state.Tools:
        initialization_started.set()
        assert finish_initialization.wait(timeout=1.0)
        return original_build_tools(repo_path, semantic=semantic)

    monkeypatch.setattr(server_state, "build_tools", slow_build_tools)

    async def search_then_status() -> tuple[object, float]:
        search = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.wait_for(asyncio.to_thread(initialization_started.wait), timeout=0.5)
        started = time.monotonic()
        status = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)})
        elapsed = time.monotonic() - started
        finish_initialization.set()
        await search
        return status, elapsed

    status, elapsed = asyncio.run(search_then_status())

    assert elapsed < 0.1
    assert _mcp_object(status) == {
        "initializing": True,
        "operation_in_progress": True,
        "repo": str(repo),
    }


def test_cold_initialization_is_scoped_to_its_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cold build in one repository does not mark another repository as initializing."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state

    repo_a_path = tmp_path / "repo-a"
    repo_b_path = tmp_path / "repo-b"
    repo_a_path.mkdir()
    repo_b_path.mkdir()
    (repo_a_path / ".nobackup").touch()
    (repo_b_path / ".nobackup").touch()
    repo_a = make_git_repo(repo_a_path, {"docs/a.md": "# Alpha\n\nalpha\n"})
    repo_b = make_git_repo(repo_b_path, {"docs/b.md": "# Beta\n\nbeta\n"})
    mcp = server.build_server(repo_a)
    original_build_tools = server_state.build_tools
    initialization_started = threading.Event()
    finish_initialization = threading.Event()

    def slow_repo_a_build(repo_path: Path, *, semantic: bool = False) -> server_state.Tools:
        if repo_path == repo_a:
            initialization_started.set()
            assert finish_initialization.wait(timeout=1.0)
        return original_build_tools(repo_path, semantic=semantic)

    monkeypatch.setattr(server_state, "build_tools", slow_repo_a_build)

    async def initialize_a_and_check_b() -> tuple[object, object]:
        search_a = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo_a), "query": "alpha"})
        )
        await asyncio.wait_for(asyncio.to_thread(initialization_started.wait), timeout=0.5)
        status_a = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo_a)})
        status_b = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo_b)})
        finish_initialization.set()
        await search_a
        return status_a, status_b

    status_a, status_b = asyncio.run(initialize_a_and_check_b())

    assert _mcp_object(status_a)["initializing"] is True
    assert _mcp_object(status_b)["node_count"] == 1
