"""MCP markdown-state preflight: blocked and failed inspections, and doctor_md reports."""

from __future__ import annotations

import json
import unittest.mock as mock
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.index.md_state import MarkdownStateInspectionError
from agent_practice_docs.interfaces.mcp import lazy_tools as server_lazy_tools
from agent_practice_docs.interfaces.mcp.document_check import CheckRequest
from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
from tests.conftest import json_list, json_object, make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.md_state import MarkdownStateReport
    from agent_practice_docs.interfaces.mcp.state import Tools


def _tracked_missing_markdown_repo(tmp_path: Path) -> Path:
    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    return repo


def _assert_markdown_state_blocked(payload: Mapping[str, object]) -> None:
    assert payload["ok"] is False
    assert payload["error"] == "markdown_state_blocked"
    assert "docs/missing.md" in str(payload["message"])
    state = json_object(payload["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    findings = json_list(state["findings"])
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]


def _assert_markdown_state_inspection_failed(payload: Mapping[str, object]) -> None:
    assert payload["ok"] is False
    assert payload["error"] == "markdown_state_inspection_failed"
    assert "inspection boom" in str(payload["message"])
    assert "markdown_state" not in payload


def _healthy_then_missing_tools(tmp_path: Path) -> Tools:
    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    tools = build_tools(repo)
    (repo / "docs" / "missing.md").unlink()
    return tools


@pytest.mark.parametrize("method_name", ["check", "status", "reindex"])
def test_direct_tools_tracked_missing_markdown_returns_structured_error(
    tmp_path: Path, method_name: str
) -> None:
    tools = _healthy_then_missing_tools(tmp_path)

    if method_name == "check":
        payload = tools.check(CheckRequest())
    elif method_name == "status":
        payload = tools.status()
    else:
        payload = tools.reindex()

    assert isinstance(payload, dict)
    _assert_markdown_state_blocked(payload)


def test_markdown_refresh_find_docs_tracked_missing_raises_structured_error(
    tmp_path: Path,
) -> None:
    tools = _healthy_then_missing_tools(tmp_path)

    with pytest.raises(RuntimeError) as exc_info:
        tools.find_docs("Missing")

    payload = json_object(json.loads(str(exc_info.value)))
    _assert_markdown_state_blocked(payload)


def test_direct_tools_doctor_md_reports_misplaced_superpowers_doc(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )
    tools = build_tools(repo)

    payload = tools.doctor_md()

    assert payload["ok"] is False
    assert payload["indexing_ok"] is True
    findings = json_list(payload["findings"])
    finding = json_object(findings[0])
    assert finding["type"] == "misplaced_superpowers_doc"
    assert finding["path"] == "docs/superpowers/superpowers/plans/foo.md"
    assert finding["proposed_path"] == "docs/plans/foo.md"
    assert finding["blocks_indexing"] is False


@pytest.mark.parametrize(
    "tool_name",
    ["agent_practice_docs_check", "agent_practice_docs_status", "agent_practice_docs_reindex"],
)
def test_broken_before_tool_construction_returns_structured_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo = _tracked_missing_markdown_repo(tmp_path)
    build_tools_mock = mock.Mock(side_effect=AssertionError("tool construction skipped"))
    monkeypatch.setattr(server_lazy_tools, "build_tools", build_tools_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    build_tools_mock.assert_not_called()


def test_blocked_reindex_health_skips_tool_construction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo = _tracked_missing_markdown_repo(tmp_path)
    build_tools_mock = mock.Mock(side_effect=AssertionError("tool construction skipped"))
    monkeypatch.setattr(server_lazy_tools, "build_tools", build_tools_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo), "health": True})
        )
    )

    _assert_markdown_state_blocked(payload)
    build_tools_mock.assert_not_called()


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Missing"}),
        ("agent_practice_docs_show", {"path": "docs/missing.md"}),
        ("agent_practice_docs_graph", {"format": "json"}),
        ("agent_practice_docs_neighbors", {"path": "docs/missing.md"}),
        ("agent_practice_docs_list_issues", {}),
    ],
)
def test_index_reading_mcp_tools_return_structured_error_when_markdown_is_blocked(
    tmp_path: Path, tool_name: str, arguments: dict[str, object]
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    mcp = build_server(repo)
    (repo / "docs" / "missing.md").unlink()

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo), **arguments})))

    _assert_markdown_state_blocked(payload)


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Missing"}),
        ("agent_practice_docs_reindex", {"semantic": False}),
        ("agent_practice_docs_reindex", {"semantic": False, "health": True}),
    ],
)
def test_first_mcp_index_access_blocks_before_creating_index_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _tracked_missing_markdown_repo(tmp_path)
    agent_practice_docs_dir = repo / ".agent-practice-docs"
    assert not agent_practice_docs_dir.exists()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {**arguments, "repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    build_index_mock.assert_not_called()
    assert not agent_practice_docs_dir.exists()


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Present"}),
        ("agent_practice_docs_reindex", {"semantic": False}),
        ("agent_practice_docs_reindex", {"semantic": False, "health": True}),
    ],
)
def test_first_mcp_index_access_keeps_existing_index_and_source_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/present.md": "# Present\n",
        },
    )
    server_lazy_tools.build_tools(repo)
    db_path = repo / ".agent-practice-docs" / "index.db"
    source_path = repo / "docs" / "present.md"
    before_db = db_path.read_bytes()
    before_source = source_path.read_bytes()
    (repo / "docs" / "missing.md").unlink()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {**arguments, "repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    build_index_mock.assert_not_called()
    assert db_path.read_bytes() == before_db
    assert source_path.read_bytes() == before_source


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_status", {}),
        ("agent_practice_docs_check", {}),
        ("agent_practice_docs_reindex", {"semantic": False}),
        ("agent_practice_docs_reindex", {"semantic": False, "health": True}),
    ],
)
def test_mcp_preflight_race_returns_structured_markdown_state_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.markdown_state as _srv_helpers
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    missing_path = repo / "docs" / "missing.md"
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    original_inspection = _srv_helpers.inspect_markdown_state
    inspection_calls = 0

    def remove_after_initial_inspection(repo_root: Path, config: Config) -> MarkdownStateReport:
        nonlocal inspection_calls

        report = original_inspection(repo_root, config)
        inspection_calls += 1
        if inspection_calls == 1:
            assert report.indexing_ok is True
            missing_path.unlink()
        return report

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", remove_after_initial_inspection)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {**arguments, "repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    assert inspection_calls == 2
    build_index_mock.assert_not_called()
    assert not (repo / ".agent-practice-docs").exists()
    assert "health" not in payload


def test_cached_mcp_reindex_race_does_not_add_health_to_blocked_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.markdown_state as _srv_helpers
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    missing_path = repo / "docs" / "missing.md"
    mcp = _srv.build_server(repo)
    warm_payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert "backend" in warm_payload
    db_path = repo / ".agent-practice-docs" / "index.db"
    before_db = db_path.read_bytes()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    original_inspection = _srv_helpers.inspect_markdown_state
    inspection_calls = 0

    def remove_after_initial_inspection(repo_root: Path, config: Config) -> MarkdownStateReport:
        nonlocal inspection_calls

        report = original_inspection(repo_root, config)
        inspection_calls += 1
        if inspection_calls == 1:
            assert report.indexing_ok is True
            missing_path.unlink()
        return report

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", remove_after_initial_inspection)

    payload = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_reindex",
                {"repo": str(repo), "semantic": False, "health": True},
            )
        )
    )

    _assert_markdown_state_blocked(payload)
    assert inspection_calls == 2
    build_index_mock.assert_not_called()
    assert db_path.read_bytes() == before_db
    assert "health" not in payload


def test_cached_mcp_reindex_inspection_failure_does_not_add_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.markdown_state as _srv_helpers
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = _srv.build_server(repo)
    warm_payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert "backend" in warm_payload
    db_path = repo / ".agent-practice-docs" / "index.db"
    before_db = db_path.read_bytes()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    original_inspection = _srv_helpers.inspect_markdown_state
    inspection_calls = 0

    def fail_on_second_inspection(repo_root: Path, config: Config) -> MarkdownStateReport:
        nonlocal inspection_calls

        inspection_calls += 1
        if inspection_calls == 2:
            raise MarkdownStateInspectionError("inspection boom")
        return original_inspection(repo_root, config)

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", fail_on_second_inspection)

    payload = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_reindex",
                {"repo": str(repo), "semantic": False, "health": True},
            )
        )
    )

    _assert_markdown_state_inspection_failed(payload)
    assert inspection_calls == 2
    build_index_mock.assert_not_called()
    assert db_path.read_bytes() == before_db
    assert "health" not in payload


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Alpha"}),
        ("agent_practice_docs_show", {"path": "docs/a.md"}),
        ("agent_practice_docs_graph", {"format": "json"}),
        ("agent_practice_docs_neighbors", {"path": "docs/a.md"}),
        ("agent_practice_docs_list_issues", {}),
    ],
)
def test_index_reading_mcp_tools_return_structured_error_when_markdown_inspection_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.markdown_state as _srv_helpers

    repo = _repo(tmp_path)
    mcp = _srv.build_server(repo)

    def fail_inspection(_repo_root: Path, _config: Config) -> object:
        raise MarkdownStateInspectionError("inspection boom")

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", fail_inspection)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo), **arguments})))

    _assert_markdown_state_inspection_failed(payload)


@pytest.mark.parametrize(
    "tool_name",
    [
        "agent_practice_docs_status",
        "agent_practice_docs_check",
        "agent_practice_docs_reindex",
        "agent_practice_docs_doctor_md",
    ],
)
def test_markdown_inspection_failure_returns_structured_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.markdown_state as _srv_helpers

    repo = _repo(tmp_path)
    mcp = _srv.build_server(repo)

    def fail_inspection(_repo_root: Path, _config: Config) -> object:
        raise MarkdownStateInspectionError("inspection boom")

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", fail_inspection)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo)})))

    _assert_markdown_state_inspection_failed(payload)


@pytest.mark.parametrize(
    ("tool_name", "arguments", "patched_name"),
    [
        ("agent_practice_docs_migrate_plan", {"ledger": "docs/ledger.md"}, "build_migration_plan"),
        ("agent_practice_docs_cleanup", {}, "build_cleanup_plan"),
        ("agent_practice_docs_doc_retirer_plan", {}, "DocRetireService"),
        (
            "agent_practice_docs_doc_retirer_apply",
            {"apply": True, "confirm": True, "plan_id": "reviewed-plan"},
            "DocRetireService",
        ),
    ],
)
def test_maintenance_mcp_tools_preflight_markdown_state_before_service_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
    patched_name: str,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.lifecycle_tools as _srv_lifecycle

    repo = _tracked_missing_markdown_repo(tmp_path)
    service_mock = mock.Mock(side_effect=AssertionError("service work skipped"))
    monkeypatch.setattr(_srv_lifecycle, patched_name, service_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo), **arguments})))

    _assert_markdown_state_blocked(payload)
    service_mock.assert_not_called()


def test_mcp_doctor_md_returns_full_report(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )
    mcp = build_server(repo)

    payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_doctor_md", {"repo": str(repo)}))
    )

    assert payload["ok"] is False
    assert payload["indexing_ok"] is True
    findings = json_list(payload["findings"])
    assert [json_object(finding)["type"] for finding in findings] == ["misplaced_superpowers_doc"]
    finding = json_object(findings[0])
    assert finding["path"] == "docs/superpowers/superpowers/plans/foo.md"
    assert finding["blocks_indexing"] is False


def test_mcp_doctor_md_default_omits_not_indexed_advisory(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")
    mcp = build_server(repo)

    payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_doctor_md", {"repo": str(repo)}))
    )

    assert payload["ok"] is True
    assert payload["indexing_ok"] is True
    assert payload["findings"] == []
