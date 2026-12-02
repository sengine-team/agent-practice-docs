"""MCP handoff tools, list_issues, and their path-traversal guards."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from tests.conftest import json_list, json_object, make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)
from tests.interfaces.mcp.server_support import (
    mcp_result as _mcp_result,
)

if TYPE_CHECKING:
    pass


def test_agent_practice_docs_handoff_active_returns_structured_fields(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "2026-06-30-000000-old.md").write_text("---\nstatus: retired\n---\n\nold\n")
    (hdir / "2026-06-30-010000-now.md").write_text("---\nstatus: active\n---\n\nnow\n")
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_handoff_active", {"repo": str(repo)}))
    obj = _mcp_object(raw)
    assert obj["selected"] == "docs/handoff/2026-06-30-010000-now.md"
    assert obj["others"] == []
    assert obj["malformed"] == []


def test_agent_practice_docs_handoff_active_empty_dir_selected_is_none(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    (repo / "docs" / "handoff").mkdir(parents=True)
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_handoff_active", {"repo": str(repo)}))
    obj = _mcp_object(raw)
    assert obj["selected"] is None


def test_agent_practice_docs_handoff_active_filters_scope_and_worktree(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "2026-06-30-010000-docs-old.md").write_text(
        '---\nstatus: active\nscope: "docs"\nworktree: "/worktrees/main"\n---\n\nold\n'
    )
    (hdir / "2026-06-30-020000-release.md").write_text(
        '---\nstatus: active\nscope: "release"\nworktree: "/worktrees/main"\n---\n\nrelease\n'
    )
    (hdir / "2026-06-30-030000-docs-new.md").write_text(
        '---\nstatus: active\nscope: "docs"\nworktree: "/worktrees/main"\n---\n\nnew\n'
    )
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_active",
            {"repo": str(repo), "scope": "docs", "worktree": "/worktrees/main"},
        )
    )
    obj = _mcp_object(raw)

    assert obj["selected"] == "docs/handoff/2026-06-30-030000-docs-new.md"
    assert obj["others"] == ["docs/handoff/2026-06-30-010000-docs-old.md"]


def test_agent_practice_docs_handoff_list_returns_active_records(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "2026-06-30-010000-docs.md").write_text(
        '---\nstatus: active\nscope: "docs"\nworktree: "/worktrees/main"\nbranch: "main"\n---\n\n# H\n'
    )
    (hdir / "2026-06-30-020000-release.md").write_text(
        '---\nstatus: active\nscope: "release"\n---\n\n# H\n'
    )
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_handoff_list", {"repo": str(repo)}))
    records = json_list(_mcp_result(raw))

    assert records == [
        {
            "path": "docs/handoff/2026-06-30-010000-docs.md",
            "scope": "docs",
            "worktree": "/worktrees/main",
            "branch": "main",
        },
        {
            "path": "docs/handoff/2026-06-30-020000-release.md",
            "scope": "release",
            "worktree": "",
            "branch": "",
        },
    ]


def test_agent_practice_docs_handoff_check_pointers_reports_missing(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    f = repo / "docs" / "handoff" / "h.md"
    f.parent.mkdir(parents=True)
    f.write_text("## Pointers\n\n- `docs/gone.md` is missing\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_check_pointers",
            {"repo": str(repo), "file": "docs/handoff/h.md", "root": "."},
        )
    )
    obj = _mcp_object(raw)
    assert obj["missing"] == ["docs/gone.md"]


def test_agent_practice_docs_handoff_scan_masks_secrets(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    f = repo / "docs" / "handoff" / "h.md"
    f.parent.mkdir(parents=True)
    f.write_text("token: AKIAIOSFODNN7EXAMPLE\nplain line\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_scan", {"repo": str(repo), "file": "docs/handoff/h.md"}
        )
    )
    hits = json_list(_mcp_result(raw))
    assert len(hits) == 1
    hit = json_object(hits[0])
    assert hit["line_no"] == 1
    assert "AKIA" not in str(hit["snippet"])


def test_agent_practice_docs_handoff_name_uses_slug(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool("agent_practice_docs_handoff_name", {"repo": str(repo), "slug": "My Topic"})
    )
    obj = _mcp_object(raw)
    assert str(obj["filename"]).endswith("-my-topic.md")


def test_agent_practice_docs_handoff_retire_requires_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {"repo": str(repo), "predecessor": "docs/handoff/old.md", "successor": "new.md"},
            )
        )
    assert pred.exists()  # not mutated without confirm


def test_agent_practice_docs_handoff_retire_archives_with_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_retire",
            {
                "repo": str(repo),
                "predecessor": "docs/handoff/old.md",
                "successor": "new.md",
                "confirm": True,
            },
        )
    )
    obj = _mcp_object(raw)
    assert obj["archived"] == "docs/_archive/handoff/old.md"
    assert not pred.exists()
    assert (repo / "docs/_archive/handoff/old.md").exists()


def test_agent_practice_docs_handoff_prune_requires_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    adir = repo / "docs" / "_archive" / "handoff"
    adir.mkdir(parents=True)
    for i in range(3):
        (adir / f"a{i}.md").write_text("x")
    mcp = build_server(repo)
    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool("agent_practice_docs_handoff_prune", {"repo": str(repo), "keep": 1})
        )
    assert len(list(adir.glob("*.md"))) == 3


def test_agent_practice_docs_handoff_prune_deletes_with_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    adir = repo / "docs" / "_archive" / "handoff"
    adir.mkdir(parents=True)
    for name in ("a0.md", "a1.md", "a2.md"):
        (adir / name).write_text("x")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_prune",
            {"repo": str(repo), "keep": 1, "confirm": True},
        )
    )
    obj = _mcp_object(raw)
    assert obj["pruned"] == [
        "docs/_archive/handoff/a0.md",
        "docs/_archive/handoff/a1.md",
    ]
    assert len(list(adir.glob("*.md"))) == 1


def test_agent_practice_docs_list_issues_returns_issue_rows(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/orphan.md": "---\nkind: note\n---\n\n# Orphan\n\nbody\n"})
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_list_issues", {"repo": str(repo)}))
    rows = json_list(_mcp_result(raw))
    assert isinstance(rows, list)


# ---------------------------------------------------------------------------
# Path-traversal guard tests
# ---------------------------------------------------------------------------


def test_agent_practice_docs_handoff_active_rejects_absolute_handoff_dir(tmp_path: Path) -> None:
    """Absolute handoff_dir must be rejected before any filesystem access."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_active",
                {"repo": str(repo), "handoff_dir": "/etc"},
            )
        )


def test_agent_practice_docs_handoff_active_rejects_traversal_handoff_dir(tmp_path: Path) -> None:
    """`..`-laden handoff_dir must be rejected."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_active",
                {"repo": str(repo), "handoff_dir": "../../etc"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_absolute_file(tmp_path: Path) -> None:
    """Absolute file arg must be rejected BEFORE the file is read."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "/etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_traversal_file(tmp_path: Path) -> None:
    """Traversal file arg must be rejected BEFORE the file is read."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "../../etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_absolute_root(tmp_path: Path) -> None:
    """Absolute root arg must be rejected."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "h.md").write_text("## Pointers\n\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "docs/handoff/h.md", "root": "/tmp"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_traversal_root(tmp_path: Path) -> None:
    """Traversal root arg must be rejected."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "h.md").write_text("## Pointers\n\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "docs/handoff/h.md", "root": "../../etc"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_default_root_still_works(
    tmp_path: Path,
) -> None:
    """Default root='.' must not be rejected by the base-dir guard (regression)."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "h.md").write_text("## Pointers\n\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_check_pointers",
            {"repo": str(repo), "file": "docs/handoff/h.md"},
        )
    )
    obj = _mcp_object(raw)
    assert obj["missing"] == []


def test_agent_practice_docs_handoff_scan_rejects_absolute_file(tmp_path: Path) -> None:
    """Absolute file path must be rejected BEFORE read_text is called."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_scan",
                {"repo": str(repo), "file": "/etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_scan_rejects_traversal_file(tmp_path: Path) -> None:
    """Traversal file path must be rejected BEFORE read_text is called."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_scan",
                {"repo": str(repo), "file": "../../etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_retire_rejects_absolute_predecessor(tmp_path: Path) -> None:
    """Absolute predecessor path must be rejected even without confirm."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "/etc/passwd",
                    "successor": "new.md",
                    "confirm": True,
                },
            )
        )


def test_agent_practice_docs_handoff_retire_rejects_traversal_predecessor(tmp_path: Path) -> None:
    """Traversal predecessor path must be rejected even without confirm."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "../../etc/passwd",
                    "successor": "new.md",
                    "confirm": True,
                },
            )
        )


def test_agent_practice_docs_handoff_retire_rejects_absolute_archive_dir(tmp_path: Path) -> None:
    """Absolute archive_dir must be rejected before any file move."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "docs/handoff/old.md",
                    "successor": "new.md",
                    "archive_dir": "/tmp/evil",
                    "confirm": True,
                },
            )
        )
    assert pred.exists()  # no mutation happened


def test_agent_practice_docs_handoff_retire_rejects_traversal_archive_dir(tmp_path: Path) -> None:
    """Traversal archive_dir must be rejected before any file move."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "docs/handoff/old.md",
                    "successor": "new.md",
                    "archive_dir": "../../outside",
                    "confirm": True,
                },
            )
        )
    assert pred.exists()  # no mutation happened


def test_agent_practice_docs_handoff_prune_rejects_absolute_archive_dir(tmp_path: Path) -> None:
    """Absolute archive_dir must be rejected BEFORE any unlink (even with confirm)."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    evil = tmp_path / "outside"
    evil.mkdir()
    for name in ("a.md", "b.md", "c.md"):
        (evil / name).write_text("x")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_prune",
                {"repo": str(repo), "archive_dir": str(evil), "keep": 1, "confirm": True},
            )
        )
    assert len(list(evil.glob("*.md"))) == 3  # nothing was deleted


def test_agent_practice_docs_handoff_prune_rejects_traversal_archive_dir(tmp_path: Path) -> None:
    """Traversal archive_dir must be rejected BEFORE any unlink."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_prune",
                {
                    "repo": str(repo),
                    "archive_dir": "../../outside",
                    "keep": 0,
                    "confirm": True,
                },
            )
        )
