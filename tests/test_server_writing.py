"""MCP exposure of the writing standard: tools, resources, and prompt.

These tests are the MCP half of the zero-config guarantee (Global Constraint C2):
the communication tool, the two static resources, and the prompt must resolve from
vendored package data with no dependence on ``resolve_repo`` or the index, so they
work from an empty, non-git working directory.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent

from docgraph.server import build_server
from docgraph.type_defs import JsonObject
from docgraph.writing.standard import standard_version
from tests.conftest import json_object, json_string, make_git_repo


def _tool_object(raw: object) -> JsonObject:
    # ``FastMCP.call_tool`` returns ``(content, {"result": ...})``.
    structured = cast(tuple[object, dict[str, object]], raw)
    payload = json_object(structured[1])
    return json_object(payload["result"])


def _read_resource_text(mcp: FastMCP, uri: str) -> str:
    contents = list(asyncio.run(mcp.read_resource(uri)))
    assert contents, f"resource {uri} returned no content"
    content = contents[0].content
    assert isinstance(content, str)
    return content


def test_communication_tool_is_hermetic_off_repo(tmp_path: Path) -> None:
    # Build over an EMPTY, NON-git dir: the communication path must not raise.
    mcp = build_server(tmp_path)
    result = _tool_object(
        asyncio.run(mcp.call_tool("docgraph_writing_standard", {}))
    )
    assert result["scope"] == "communication"
    assert result["standard_version"] == standard_version()
    assert json_string(result["body"]).strip()


def test_static_resources_return_content_off_repo(tmp_path: Path) -> None:
    mcp = build_server(tmp_path)
    body = _read_resource_text(mcp, "docgraph://writing/communication-standard")
    assert body.strip()
    avoided = _read_resource_text(mcp, "docgraph://writing/avoided-words")
    assert avoided.strip()


def test_prompt_returns_communication_body_off_repo(tmp_path: Path) -> None:
    mcp = build_server(tmp_path)
    result = asyncio.run(mcp.get_prompt("communication-standard", {}))
    assert result.messages
    content = result.messages[0].content
    assert isinstance(content, TextContent)
    assert content.text.strip()


def test_doc_scope_degrades_off_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Force a truly off-repo resolution: chdir into the non-git tmp dir and clear
    # DOCGRAPH_REPO so resolve_repo has no git ancestor to fall back to.
    monkeypatch.delenv("DOCGRAPH_REPO", raising=False)
    monkeypatch.chdir(tmp_path)
    mcp = build_server(tmp_path)
    result = _tool_object(
        asyncio.run(
            mcp.call_tool(
                "docgraph_writing_standard",
                {"scope": "doc", "repo": str(tmp_path)},
            )
        )
    )
    assert result["scope"] == "doc"
    assert json_string(result["addendum"]).strip()
    assert "note" in result
    assert json_string(result["note"]).strip()


def test_frozen_regions_tool_reads_fixture_doc(tmp_path: Path) -> None:
    doc = (
        "---\n"
        "title: Test\n"
        "kind: spec\n"
        "---\n"
        "\n"
        "# Test\n"
        "\n"
        "## Agent Index\n"
        "\n"
        "- **Kind:** spec\n"
        "- **Status:** active\n"
        "\n"
        "Some prose body.\n"
    )
    repo = make_git_repo(tmp_path, {"docs/test.md": doc})
    mcp = build_server(repo)
    result = _tool_object(
        asyncio.run(
            mcp.call_tool(
                "docgraph_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/test.md"},
            )
        )
    )
    regions = result["regions"]
    assert isinstance(regions, list)
    kinds: set[str] = set()
    for region in cast(list[object], regions):
        kind = json_object(region)["kind"]
        assert isinstance(kind, str)
        kinds.add(kind)
    assert "frontmatter" in kinds
    assert "agent_index" in kinds


def test_frozen_regions_tool_rejects_symlink_escape(tmp_path: Path) -> None:
    """A symlink under the repo pointing outside must not be followed (path safety)."""
    secret = tmp_path / "secret.md"
    secret.write_text("---\ntitle: secret\n---\n", encoding="utf-8")
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    repo = make_git_repo(repo_dir, {"docs/keep.md": "# ok\n"})
    (repo / "docs" / "link.md").symlink_to(secret)
    mcp = build_server(repo)
    with pytest.raises(Exception):
        asyncio.run(
            mcp.call_tool(
                "docgraph_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/link.md"},
            )
        )
