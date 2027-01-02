"""MCP server construction, tool registration and repository resolution."""

from __future__ import annotations

import threading
import unittest.mock as mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from agent_practice_docs.core.repo import RepoResolutionError, resolve_repo
from agent_practice_docs.interfaces.mcp import lazy_tools as server_lazy_tools
from agent_practice_docs.semantic.embedding import embed
from tests.conftest import make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)

if TYPE_CHECKING:
    import agent_practice_docs.interfaces.mcp.state as _srv_state

CANONICAL_MCP_TOOLS = {
    "agent_practice_docs_memory_status",
    "agent_practice_docs_memory_reindex",
    "agent_practice_docs_memory_search",
    "agent_practice_docs_memory_show",
    "agent_practice_docs_memory_wakeup",
    "agent_practice_docs_memory_promote_plan",
    "agent_practice_docs_memory_promote_apply",
    "agent_practice_docs_search",
    "agent_practice_docs_neighbors",
    "agent_practice_docs_show",
    "agent_practice_docs_graph",
    "agent_practice_docs_status",
    "agent_practice_docs_doctor_md",
    "agent_practice_docs_context_init",
    "agent_practice_docs_reindex",
    "agent_practice_docs_check",
    "agent_practice_docs_migrate_plan",
    "agent_practice_docs_index_health",
    "agent_practice_docs_cleanup",
    "agent_practice_docs_doc_retirer_plan",
    "agent_practice_docs_doc_retirer_apply",
    "agent_practice_docs_semantic_daemon_status",
    "agent_practice_docs_semantic_daemon_ensure",
    "agent_practice_docs_semantic_daemon_stop",
    "agent_practice_docs_semantic_daemon_kill",
    "agent_practice_docs_handoff_name",
    "agent_practice_docs_handoff_active",
    "agent_practice_docs_handoff_list",
    "agent_practice_docs_handoff_check_pointers",
    "agent_practice_docs_handoff_scan",
    "agent_practice_docs_handoff_retire",
    "agent_practice_docs_handoff_prune",
    "agent_practice_docs_list_issues",
    "agent_practice_docs_writing_standard",
    "agent_practice_docs_writing_frozen_regions",
    "agent_practice_docs_writing_check",
}


def test_mcp_tools_accept_explicit_repo_when_server_cwd_is_not_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(
        repo_root,
        {
            "docs/a.md": "# Alpha\n\nrolling reader state\n",
            "docs/b.md": "# Beta\n\nstatus: active\n",
        },
    )
    host = tmp_path / "host"
    host.mkdir()

    monkeypatch.chdir(host)

    mcp = _srv.build_server(Path())
    status_result = asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    issues_result = asyncio.run(mcp.call_tool("agent_practice_docs_check", {"repo": str(repo)}))

    status = _mcp_object(status_result)
    assert status["node_count"] == 2

    issues = _mcp_object(issues_result)
    assert isinstance(issues.get("issues"), list)


def test_mcp_tools_use_env_repo_when_no_explicit_repo_is_provided(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(
        repo_root,
        {
            "docs/a.md": "# Alpha\n\nrolling reader state\n",
        },
    )
    host = tmp_path / "host"
    host.mkdir()

    monkeypatch.chdir(host)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_REPO", str(repo))

    mcp = _srv.build_server(Path())
    status_result = asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))

    status = _mcp_object(status_result)
    assert status["node_count"] == 1


def test_mcp_repo_cache_canonicalizes_equivalent_absolute_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(repo_root, {"docs/a.md": "# Alpha\n\nrolling reader state\n"})
    host = tmp_path / "host"
    host.mkdir()
    equivalent = repo / ".." / repo.name
    lazy = server_lazy_tools.LazyTools(host)
    build_count: dict[str, int] = {"n": 0}
    original_build_tools = server_lazy_tools.build_tools

    def counting_build_tools(repo_path: Path) -> _srv_state.Tools:
        build_count["n"] += 1
        return original_build_tools(repo_path)

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)
    with mock.patch.object(server_lazy_tools, "build_tools", counting_build_tools):
        first = lazy.get(repo)
        second = lazy.get(equivalent)

    assert first is second
    assert build_count["n"] == 1


def test_mcp_tools_fail_when_no_repo_can_be_resolved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    host = tmp_path / "host"
    host.mkdir()

    monkeypatch.chdir(host)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)

    mcp = _srv.build_server(Path())

    with pytest.raises(ToolError, match="could not resolve git repository root"):
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))


def test_resolve_repo_raises_when_no_git_repo_is_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = tmp_path / "host"
    host.mkdir()
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)

    with pytest.raises(RepoResolutionError):
        resolve_repo(default=None, cwd=host)


def test_build_server_registers_CANONICAL_MCP_TOOLS(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    mcp = build_server(_repo(tmp_path))
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == CANONICAL_MCP_TOOLS


def test_build_server_lists_tools_without_building_index(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    with mock.patch.object(
        server_lazy_tools, "build_tools", side_effect=AssertionError("eager index build")
    ):
        mcp = _srv.build_server(_repo(tmp_path))
        names = {t.name for t in asyncio.run(mcp.list_tools())}

    assert "agent_practice_docs_search" in names


def test_build_server_initializes_tools_once_on_first_call(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo = _repo(tmp_path)
    original_build_tools = server_lazy_tools.build_tools
    build_count: dict[str, int] = {"n": 0}

    def counting_build_tools(repo_path: Path) -> _srv_state.Tools:
        build_count["n"] += 1
        return original_build_tools(repo_path)

    with (
        mock.patch.object(embed, "ensure_loaded", return_value=False),
        mock.patch.object(server_lazy_tools, "build_tools", counting_build_tools),
    ):
        mcp = _srv.build_server(repo)
        assert build_count["n"] == 0

        asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))

    assert build_count["n"] == 1


def test_build_server_concurrent_first_calls_initialize_tools_once(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo = _repo(tmp_path)
    original_build_tools = server_lazy_tools.build_tools
    build_count: dict[str, int] = {"n": 0}
    barrier = threading.Barrier(8)
    release = threading.Event()
    finished_lock = threading.Lock()
    other_finished = 0

    def counting_build_tools(repo_path: Path) -> _srv_state.Tools:
        build_count["n"] += 1
        assert release.wait(timeout=5.0)
        return original_build_tools(repo_path)

    with (
        mock.patch.object(embed, "ensure_loaded", return_value=False),
        mock.patch.object(server_lazy_tools, "build_tools", counting_build_tools),
    ):
        mcp = _srv.build_server(repo)

        def worker() -> None:
            nonlocal other_finished
            barrier.wait(timeout=5.0)
            result = asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))
            if '"initializing": true' in str(result).lower():
                with finished_lock:
                    other_finished += 1
                    if other_finished == 7:
                        release.set()

        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = [pool.submit(worker) for _ in range(8)]
                for call in futures:
                    call.result()
        finally:
            release.set()

    assert other_finished == 7
    assert build_count["n"] == 1


def test_build_server_tool_output_schemas_resolve(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    mcp = build_server(_repo(tmp_path))
    tools = asyncio.run(mcp.list_tools())

    assert tools
    for tool in tools:
        assert isinstance(tool.outputSchema, dict)
