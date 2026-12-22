"""MCP graph, context init, cleanup, doc retirer and check baseline tools."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from tests.conftest import json_list, json_object, json_string, make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)


def test_agent_practice_docs_graph_json_returns_structured_payload(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n",
            "docs/b.md": "# Beta\n\n[alpha](a.md)\n",
        },
    )
    mcp = build_server(repo)
    graph = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_graph", {"repo": str(repo), "format": "json"})
        )
    )

    assert isinstance(graph["nodes"], list)
    assert isinstance(graph["edges"], list)
    assert graph["truncated"] is False
    assert graph["truncated_nodes"] == 0
    assert graph["truncated_edges"] == 0
    nodes = json_list(cast("object", graph["nodes"]))
    assert any(json_object(node)["path"] == "docs/a.md" for node in nodes)


def test_agent_practice_docs_graph_and_neighbors_respect_limit(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    files = {"docs/hub.md": "# Hub\n\n" + "\n".join(f"[d{i}](d{i:02d}.md)" for i in range(4))}
    for i in range(4):
        files[f"docs/d{i:02d}.md"] = f"# Doc {i}\n"
    repo = make_git_repo(tmp_path, files)
    mcp = build_server(repo)

    bounded_graph = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_graph", {"repo": str(repo), "limit": 2}))
    )
    assert len(json_list(bounded_graph["nodes"])) == 2
    assert len(json_list(bounded_graph["edges"])) == 2
    assert bounded_graph["total_nodes"] == 5
    assert bounded_graph["total_edges"] == 4
    assert bounded_graph["truncated"] is True
    assert bounded_graph["truncated_nodes"] == 3
    assert bounded_graph["truncated_edges"] == 2

    full_graph = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_graph", {"repo": str(repo), "limit": 0}))
    )
    assert len(json_list(full_graph["nodes"])) == 5
    assert len(json_list(full_graph["edges"])) == 4
    assert full_graph["truncated"] is False

    dot_bounded = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_graph", {"repo": str(repo), "format": "dot", "limit": 2}
            )
        )
    )
    assert dot_bounded["truncated"] is True
    assert dot_bounded["truncated_edges"] == 2
    assert "truncated 2 of 4 edges" in json_string(dot_bounded["text"])

    bounded_nb = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_neighbors",
                {"path": "docs/hub.md", "repo": str(repo), "limit": 2},
            )
        )
    )
    assert len(json_list(bounded_nb["edges"])) == 2
    assert bounded_nb["total_edges"] == 4
    assert bounded_nb["truncated"] is True
    assert bounded_nb["truncated_edges"] == 2

    full_nb = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_neighbors",
                {"path": "docs/hub.md", "repo": str(repo), "limit": 0},
            )
        )
    )
    assert len(json_list(full_nb["edges"])) == 4
    assert full_nb["truncated"] is False

    with pytest.raises(ToolError, match="limit must be >= 0"):
        asyncio.run(mcp.call_tool("agent_practice_docs_graph", {"repo": str(repo), "limit": -1}))
    with pytest.raises(ToolError, match="limit must be >= 0"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_neighbors",
                {"path": "docs/hub.md", "repo": str(repo), "limit": -1},
            )
        )


def test_agent_practice_docs_context_init_is_dry_run_until_confirmed(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    dry_run = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_context_init", {"repo": str(repo)}))
    )
    assert dry_run["applied"] is False
    assert not (repo / "AGENT-PRACTICE-DOCS.md").exists()
    dry_run_files = json_list(dry_run["files"])
    assert {json_string(json_object(row)["path"]) for row in dry_run_files} == {
        "AGENTS.md",
        "CLAUDE.md",
        "AGENT-PRACTICE-DOCS.md",
        "agent-practice-docs.toml",
    }
    claude_entry = next(
        json_object(row)
        for row in dry_run_files
        if json_string(json_object(row)["path"]) == "CLAUDE.md"
    )
    assert claude_entry["symlink_target"] == "AGENTS.md"

    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool("agent_practice_docs_context_init", {"repo": str(repo), "apply": True})
        )

    applied = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_context_init",
                {"repo": str(repo), "apply": True, "confirm": True},
            )
        )
    )
    assert applied["applied"] is True
    assert (repo / "AGENT-PRACTICE-DOCS.md").exists()
    assert (repo / "CLAUDE.md").is_symlink()
    assert (repo / "CLAUDE.md").readlink() == Path("AGENTS.md")
    assert not (repo / "CODEX.md").exists()


@pytest.mark.parametrize("target", ["plain", "subdir"])
def test_agent_practice_docs_context_init_rejects_non_root_repo_without_fallback(
    tmp_path: Path, target: str
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    (tmp_path / "server").mkdir()
    server_repo = make_git_repo(tmp_path / "server", {"docs/a.md": "# Alpha\n"})
    path = tmp_path / "plain" if target == "plain" else server_repo / "docs" / "sub"
    path.mkdir(parents=True)
    mcp = build_server(server_repo)

    with pytest.raises(ToolError, match=r"not a git work tree|inside the git repository"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_context_init",
                {"repo": str(path), "apply": True, "confirm": True},
            )
        )
    assert not (path / "AGENTS.md").exists()
    assert not (server_repo / "AGENTS.md").exists()
    assert not (server_repo / "AGENT-PRACTICE-DOCS.md").exists()


def test_agent_practice_docs_context_init_preserves_broken_claude_link(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    (repo / "CLAUDE.md").symlink_to("missing-agent-guidance.md")
    mcp = build_server(repo)

    result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_context_init",
                {"repo": str(repo), "apply": True, "confirm": True},
            )
        )
    )

    claude_entry = next(
        json_object(row)
        for row in json_list(result["files"])
        if json_object(row)["path"] == "CLAUDE.md"
    )
    assert claude_entry["exists"] is True
    assert claude_entry["created"] is False
    assert (repo / "CLAUDE.md").readlink() == Path("missing-agent-guidance.md")


def test_agent_practice_docs_cleanup_apply_requires_confirmed_current_plan_id(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    plan = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_cleanup", {"repo": str(repo)}))
    )
    assert plan["applied"] is False
    plan_id = json_string(plan["plan_id"])

    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_cleanup",
                {"repo": str(repo), "apply": True, "plan_id": plan_id},
            )
        )

    with pytest.raises(ToolError, match="plan id"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_cleanup",
                {
                    "repo": str(repo),
                    "apply": True,
                    "confirm": True,
                    "plan_id": "not-the-current-plan",
                },
            )
        )


def test_agent_practice_docs_doc_retirer_apply_requires_confirmed_current_plan_id(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    plan = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_doc_retirer_plan", {"repo": str(repo)}))
    )
    plan_id = json_string(plan["plan_id"])

    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_apply",
                {"repo": str(repo), "apply": True, "plan_id": plan_id},
            )
        )

    with pytest.raises(ToolError, match="plan_id"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_apply",
                {
                    "repo": str(repo),
                    "apply": True,
                    "confirm": True,
                    "plan_id": "not-the-current-plan",
                },
            )
        )


def test_agent_practice_docs_doc_retirer_plan_and_apply_express_full_candidate_via_mcp(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** active\n"
            ),
            "docs/guides/readme.md": (
                "# Guide\n\nSee [Old Architecture](../architecture/old.md) for background.\n"
            ),
        },
    )
    mcp = build_server(repo)
    candidate = {
        "path": "docs/architecture/old.md",
        "target_status": "retired",
        "decision": "Superseded by the new architecture doc; kept in place for history.",
        "residual_intent": "Historical cross-reference only.",
    }

    plan = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_plan",
                {"repo": str(repo), "candidates": [candidate]},
            )
        )
    )
    operations = json_list(plan["operations"])
    assert operations, "target_status+decision candidate should produce a non-empty plan"
    items = json_list(plan["items"])
    item = json_object(items[0])
    assert item["action"] == "retire_with_decision"
    plan_id = json_string(plan["plan_id"])

    result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_apply",
                {
                    "repo": str(repo),
                    "apply": True,
                    "confirm": True,
                    "plan_id": plan_id,
                    "candidates": [candidate],
                },
            )
        )
    )
    assert result["plan_id"] == plan_id
    assert result["reindexed"] is True
    text = (repo / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in text
    decisions = (repo / "docs/context/decisions.md").read_text(encoding="utf-8")
    assert "Superseded by the new architecture doc" in decisions


def test_agent_practice_docs_doc_retirer_plan_rejects_unknown_candidate_field_naming_it(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    with pytest.raises(ToolError, match="taget_status"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_plan",
                {
                    "repo": str(repo),
                    "candidates": [{"path": "docs/a.md", "taget_status": "retired"}],
                },
            )
        )


def test_agent_practice_docs_check_baseline_update_is_limited_to_agent_practice_docs_dir(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)

    with pytest.raises(ToolError, match=r"\.agent-practice-docs/"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_check",
                {
                    "repo": str(repo),
                    "baseline": "baseline.json",
                    "apply": True,
                    "confirm": True,
                },
            )
        )

    result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_check",
                {
                    "repo": str(repo),
                    "baseline": ".agent-practice-docs/check-baseline.json",
                    "apply": True,
                    "confirm": True,
                    "summary": True,
                },
            )
        )
    )
    assert json_object(result["baseline"])["updated"] is True
    assert (repo / ".agent-practice-docs" / "check-baseline.json").exists()
