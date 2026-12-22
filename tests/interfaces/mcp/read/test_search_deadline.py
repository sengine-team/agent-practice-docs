"""MCP search deadlines, cancellation, repository admission and concurrent reads."""

from __future__ import annotations

import threading
import time
import unittest.mock as mock
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.interfaces.mcp.state import build_tools
from agent_practice_docs.semantic.embedding import embed
from tests.conftest import json_list, json_object
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.indexer import Index


def test_agent_practice_docs_search_deadline_returns_current_lexical_filtered_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow semantic refresh reports lexical results from the edited document."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.helpers as server_helpers
    import agent_practice_docs.interfaces.mcp.state as server_state
    from agent_practice_docs.core.search_budget import sleep as sleep_search_budget

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    (repo / "docs" / "a.md").write_text(
        "# Alpha\n\n## Agent Index\n- **Kind:** spec\n\ncurrent deadline reader state\n"
    )
    original_build_index = server_state.build_index

    def slow_semantic_build(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        if semantic:
            sleep_search_budget(10.0)
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    monkeypatch.setattr(server_helpers, "MCP_SEARCH_DEADLINE_SEC", 6.0)
    monkeypatch.setattr(server_helpers, "MCP_SEARCH_LEXICAL_RESERVE_SEC", 5.5)
    monkeypatch.setattr(server_state, "build_index", slow_semantic_build)

    started = time.monotonic()
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_search",
            {"repo": str(repo), "query": "current deadline", "kinds": ["spec"]},
        )
    )
    envelope = _mcp_object(raw)
    retrieval = json_object(envelope["retrieval"])
    rows = json_list(envelope["results"])

    assert retrieval == {
        "backend": "lexical",
        "degraded": True,
        "degraded_reason": "semantic search deadline exceeded; served fresh lexical results",
    }
    assert [json_object(row)["path"] for row in rows] == ["docs/a.md"]
    assert time.monotonic() - started < 6.0


def test_cancelled_search_releases_repository_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancelling one request does not strand the next search behind its worker."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state
    from agent_practice_docs.core.search_budget import sleep as sleep_search_budget

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    calls = 0
    entered = threading.Event()

    def controlled_find_docs(
        self: server_state.Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> dict[str, object]:
        del self, query, limit, kinds, levels, statuses, audiences, view, max_snippet_chars
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            sleep_search_budget(1.0)
        return {
            "retrieval": {"backend": "lexical", "degraded": False},
            "results": [],
        }

    monkeypatch.setattr(server_state.Tools, "find_docs", controlled_find_docs)

    async def cancel_then_retry() -> object:
        first = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.wait_for(asyncio.to_thread(entered.wait), timeout=0.5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        return await mcp.call_tool(
            "agent_practice_docs_search", {"repo": str(repo), "query": "reader"}
        )

    result = asyncio.run(cancel_then_retry())

    envelope = _mcp_object(result)
    assert "refresh_incomplete" not in envelope
    assert json_object(envelope["retrieval"]) == {"backend": "lexical", "degraded": False}
    assert calls == 2


def test_uncooperative_search_returns_deadline_and_holds_repository_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One non-cooperative worker cannot delay or multiply same-repository searches."""
    import asyncio
    import time

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.helpers as server_helpers
    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    calls = 0

    def uncooperative_find_docs(
        self: server_state.Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> dict[str, object]:
        del self, query, limit, kinds, levels, statuses, audiences, view, max_snippet_chars
        nonlocal calls
        calls += 1
        time.sleep(0.2)
        return {"retrieval": {"backend": "hybrid", "degraded": False}, "results": []}

    monkeypatch.setattr(server_helpers, "MCP_SEARCH_DEADLINE_SEC", 0.05)
    monkeypatch.setattr(server_state.Tools, "find_docs", uncooperative_find_docs)

    async def search_twice() -> tuple[object, object, float]:
        started = time.monotonic()
        first = await mcp.call_tool(
            "agent_practice_docs_search", {"repo": str(repo), "query": "reader"}
        )
        second = await mcp.call_tool(
            "agent_practice_docs_search", {"repo": str(repo), "query": "reader"}
        )
        return first, second, time.monotonic() - started

    first, second, elapsed = asyncio.run(search_twice())

    for raw in (first, second):
        envelope = _mcp_object(raw)
        assert envelope["refresh_incomplete"] is True
        assert json_object(envelope["retrieval"])["degraded_reason"] == (
            "semantic refresh still in progress"
        )
    assert calls == 1
    assert elapsed < 0.18


def test_same_mcp_instance_recovers_after_deadline_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A semantic deadline does not poison a later healthy search on that server."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.helpers as server_helpers
    import agent_practice_docs.interfaces.mcp.state as server_state
    from agent_practice_docs.core.search_budget import sleep as sleep_search_budget

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    calls = 0

    def slow_then_healthy_find_docs(
        self: server_state.Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> dict[str, object]:
        del self, query, limit, kinds, levels, statuses, audiences, view, max_snippet_chars
        nonlocal calls
        calls += 1
        if calls == 1:
            sleep_search_budget(2.0)
        return {"retrieval": {"backend": "hybrid", "degraded": False}, "results": []}

    monkeypatch.setattr(server_helpers, "MCP_SEARCH_DEADLINE_SEC", 0.1)
    monkeypatch.setattr(server_state.Tools, "find_docs", slow_then_healthy_find_docs)

    first = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
    )
    second = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
    )

    assert json_object(first["retrieval"])["degraded"] is True
    assert json_object(second["retrieval"]) == {"backend": "hybrid", "degraded": False}
    assert calls == 2


def test_ensure_fresh_lock_limits_rebuilds(tmp_path: Path) -> None:
    """Concurrent calls after a file change should trigger ≤1 build_index (D-2)."""
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    tools = build_tools(repo)

    build_count: dict[str, int] = {"n": 0}
    original_build = _srv_state.build_index

    def counting_build(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        build_count["n"] += 1
        return original_build(repo_root, config, db_path, semantic=semantic)

    # Trigger staleness by writing a new file
    (repo / "docs" / "new.md").write_text("# New\n\nfresh content\n")

    errors: list[Exception] = []
    with mock.patch.object(_srv_state, "build_index", counting_build):
        # Also patch current_mtimes on the tools' index so first fast-path always misses
        barrier = threading.Barrier(8)

        def worker() -> None:
            try:
                barrier.wait()  # all threads start simultaneously
                tools.ensure_fresh()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert not errors, f"Thread errors: {errors}"
    assert build_count["n"] <= 1, (
        f"Expected ≤1 build_index call under concurrent load; got {build_count['n']}"
    )


def test_concurrent_find_docs_reads_do_not_trip_sqlite_thread_affinity(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    errors: list[Exception] = []

    with mock.patch.object(embed, "is_available", return_value=False):
        tools = build_tools(repo)

        def worker() -> None:
            try:
                tools.find_docs("reader state")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    assert not errors, f"Thread errors: {errors}"
