"""MCP exposure of the writing standard: tools, resources, and prompt.

These tests are the MCP half of the zero-config guarantee (Global Constraint C2):
the communication tool, the two static resources, and the prompt must resolve from
vendored package data with no dependence on ``resolve_repo`` or the index, so they
work from an empty, non-git working directory.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, cast

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import TextContent
from typer.testing import CliRunner

import agent_practice_docs.writing.check.payload as payload_module
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server
from agent_practice_docs.writing.check.inbound import InboundUnavailableError
from agent_practice_docs.writing.standard import standard_version
from tests.conftest import json_object, json_string, make_git_repo

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.core.type_defs import JsonObject

runner = CliRunner()


def _tool_object(raw: object) -> JsonObject:
    # ``FastMCP.call_tool`` returns ``(content, {"result": ...})``.
    structured = cast("tuple[object, dict[str, object]]", raw)
    payload = json_object(structured[1])
    return json_object(payload["result"])


def _read_resource_text(mcp: FastMCP, uri: str) -> str:
    contents = list(asyncio.run(mcp.read_resource(uri)))
    assert contents, f"resource {uri} returned no content"
    content = contents[0].content
    assert isinstance(content, str)
    return content


def _cli_json(*args: str) -> JsonObject:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return json_object(json.loads(result.output))


def _mcp_standard(mcp: FastMCP, scope: str, repo: Path | None = None) -> JsonObject:
    arguments = {"scope": scope}
    if repo is not None:
        arguments["repo"] = str(repo)
    return _tool_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_writing_standard", arguments))
    )


def test_communication_tool_is_hermetic_off_repo(tmp_path: Path) -> None:
    # Build over an EMPTY, NON-git dir: the communication path must not raise.
    mcp = build_server(tmp_path)
    result = _tool_object(asyncio.run(mcp.call_tool("agent_practice_docs_writing_standard", {})))
    assert result["scope"] == "communication"
    assert result["standard_version"] == standard_version()
    assert json_string(result["body"]).strip()


def test_communication_payload_matches_cli_off_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)
    monkeypatch.chdir(tmp_path)

    cli_payload = _cli_json("writing", "standard", "--scope", "communication", "--format", "json")
    mcp_payload = _mcp_standard(build_server(tmp_path), "communication")

    assert cli_payload == mcp_payload


def test_static_resources_return_content_off_repo(tmp_path: Path) -> None:
    mcp = build_server(tmp_path)
    body = _read_resource_text(mcp, "agent-practice-docs://writing/communication-standard")
    assert body.strip()
    avoided = _read_resource_text(mcp, "agent-practice-docs://writing/avoided-words")
    assert avoided.strip()


def test_prompt_returns_communication_body_off_repo(tmp_path: Path) -> None:
    mcp = build_server(tmp_path)
    result = asyncio.run(mcp.get_prompt("communication-standard", {}))
    assert result.messages
    content = result.messages[0].content
    assert isinstance(content, TextContent)
    assert content.text.strip()


def test_doc_scope_degrades_off_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Force a truly off-repo resolution: chdir into the non-git tmp dir and clear
    # AGENT_PRACTICE_DOCS_REPO so resolve_repo has no git ancestor to fall back to.
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)
    monkeypatch.chdir(tmp_path)
    mcp = build_server(tmp_path)
    result = _tool_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_writing_standard",
                {"scope": "doc", "repo": str(tmp_path)},
            )
        )
    )
    assert result["scope"] == "doc"
    assert json_string(result["addendum"]).strip()
    assert "note" in result
    assert json_string(result["note"]).strip()


def test_doc_payload_matches_cli_off_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)
    monkeypatch.chdir(tmp_path)

    cli_payload = _cli_json("writing", "standard", "--scope", "doc", "--format", "json")
    mcp_payload = _mcp_standard(build_server(tmp_path), "doc", tmp_path)

    assert cli_payload == mcp_payload
    assert "active_region_kinds" not in cli_payload
    assert json_string(cli_payload["note"]).strip()


def test_doc_payload_matches_cli_from_nested_repo_with_changed_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    repo = make_git_repo(
        repo_path,
        {
            "agent-practice-docs.toml": (
                'convention = "frontmatter"\n\n'
                "[workflow]\n"
                "enabled = true\n\n"
                "[workflow.required_sections]\n"
                'spec = ["Body"]\n'
            ),
            "docs/test.md": "# Test\n",
        },
    )
    nested = repo / "docs" / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)

    cli_payload = _cli_json("writing", "standard", "--scope", "doc", "--format", "json")
    mcp_payload = _mcp_standard(build_server(repo), "doc", repo)

    assert cli_payload == mcp_payload
    assert cli_payload["active_region_kinds"] == {
        "frontmatter": True,
        "agent_index": False,
        "required_heading": True,
        "linked_heading": True,
    }


def test_doc_payload_matches_cli_through_agent_practice_docs_repo_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    repo = make_git_repo(repo_path, {"docs/test.md": "# Test\n"})
    off_repo = tmp_path / "off-repo"
    off_repo.mkdir()
    monkeypatch.chdir(off_repo)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_REPO", str(repo))

    cli_payload = _cli_json("writing", "standard", "--scope", "doc", "--format", "json")
    mcp_payload = _mcp_standard(build_server(off_repo), "doc")

    assert cli_payload == mcp_payload
    assert cli_payload["active_region_kinds"] == {
        "frontmatter": True,
        "agent_index": True,
        "required_heading": False,
        "linked_heading": True,
    }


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
                "agent_practice_docs_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/test.md"},
            )
        )
    )
    regions = result["regions"]
    assert isinstance(regions, list)
    kinds: set[str] = set()
    for region in cast("list[object]", regions):
        kind = json_object(region)["kind"]
        assert isinstance(kind, str)
        kinds.add(kind)
    assert "frontmatter" in kinds
    assert "agent_index" in kinds


def test_frozen_regions_file_payload_matches_cli_with_normalized_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    )
    repo = make_git_repo(tmp_path, {"docs/test.md": doc})
    mcp_payload = _tool_object(
        asyncio.run(
            build_server(repo).call_tool(
                "agent_practice_docs_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/./test.md"},
            )
        )
    )

    monkeypatch.chdir(repo)
    root_payload = _cli_json(
        "writing",
        "frozen-regions",
        "./docs/test.md",
        "--repo",
        str(repo),
        "--json",
    )
    nested = repo / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    nested_payload = _cli_json(
        "writing",
        "frozen-regions",
        str(repo / "docs" / "test.md"),
        "--repo",
        str(repo),
        "--json",
    )

    assert root_payload == mcp_payload
    assert nested_payload == mcp_payload
    assert root_payload["repo"] == str(repo)
    assert root_payload["file"] == "docs/test.md"


def test_frozen_regions_tool_rejects_symlink_escape(tmp_path: Path) -> None:
    """A symlink under the repo pointing outside must not be followed (path safety)."""
    secret = tmp_path / "secret.md"
    secret.write_text("---\ntitle: secret\n---\n", encoding="utf-8")
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    repo = make_git_repo(repo_dir, {"docs/keep.md": "# ok\n"})
    (repo / "docs" / "link.md").symlink_to(secret)
    mcp = build_server(repo)
    with pytest.raises(Exception, match="symlink"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/link.md"},
            )
        )


_LINKED_FILES = {
    "docs/target.md": "# Target\n\n## Steps\n\nDo it.\n",
    "docs/source.md": "See [steps](target.md#steps).\n",
}


def test_frozen_regions_reports_linked_heading(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path, _LINKED_FILES)
    mcp_payload = _tool_object(
        asyncio.run(
            build_server(repo).call_tool(
                "agent_practice_docs_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/target.md"},
            )
        )
    )
    cli_payload = _cli_json(
        "writing", "frozen-regions", "docs/target.md", "--repo", str(repo), "--json"
    )
    assert cli_payload == mcp_payload
    regions = mcp_payload["regions"]
    assert isinstance(regions, list)
    linked = [json_object(r) for r in regions if json_object(r)["kind"] == "linked_heading"]
    assert [r["slug"] for r in linked] == ["steps"]
    assert linked[0]["linked_from"] == ["docs/source.md"]


def test_active_region_kinds_linked_heading_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_git_repo(tmp_path, {"docs/test.md": "# Test\n"})
    mcp = build_server(repo)
    doc = _mcp_standard(mcp, "doc", repo)
    assert json_object(doc["active_region_kinds"])["linked_heading"] is True

    shape = _tool_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_writing_frozen_regions", {"repo": str(repo)})
        )
    )
    assert json_object(shape["active_region_kinds"])["linked_heading"] is True
    cli_shape = _cli_json("writing", "frozen-regions", "--repo", str(repo), "--json")
    assert json_object(cli_shape["active_region_kinds"])["linked_heading"] is True

    resource = json_object(
        json.loads(_read_resource_text(mcp, "agent-practice-docs://writing/frozen-regions"))
    )
    assert json_object(resource["active_region_kinds"])["linked_heading"] is True

    off_repo = tmp_path / "off"
    off_repo.mkdir()
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)
    monkeypatch.chdir(off_repo)
    off_resource = json_object(
        json.loads(
            _read_resource_text(
                build_server(off_repo), "agent-practice-docs://writing/frozen-regions"
            )
        )
    )
    assert json_object(off_resource["active_region_kinds"])["linked_heading"] is True


def test_standard_engine_field_both_scopes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_git_repo(tmp_path, {"docs/test.md": "# Test\n"})
    monkeypatch.chdir(repo)
    expected = {"schema": 1, "commands": ["check", "prepare", "verify-edit", "link-commits"]}
    mcp = build_server(repo)
    for scope in ("communication", "doc"):
        cli_payload = _cli_json("writing", "standard", "--scope", scope, "--format", "json")
        assert cli_payload["engine"] == expected
        assert _mcp_standard(mcp, scope, repo)["engine"] == expected


def test_frozen_regions_tool_unlistable_repo_error_is_path_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_git_repo(tmp_path, _LINKED_FILES)

    def unlistable(*_args: object, **_kwargs: object) -> object:
        raise InboundUnavailableError(f"git failed in {repo}")

    monkeypatch.setattr(payload_module, "lenient_linked_headings", unlistable)
    with pytest.raises(ToolError) as caught:
        asyncio.run(
            build_server(repo).call_tool(
                "agent_practice_docs_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/target.md"},
            )
        )
    message = str(caught.value)
    assert "could not list the repository's documents for linked headings" in message
    assert str(repo) not in message


_LENIENT_TARGETS = {
    "unclosed-frontmatter": b"---\ntitle: x\n\n# Target\n\n## Steps\n\nDo it.\n",
    "invalid-utf8": b"# Target\n\n## Steps\n\nDo it \xff.\n",
}


@pytest.mark.parametrize("target", _LENIENT_TARGETS.values(), ids=_LENIENT_TARGETS.keys())
def test_frozen_regions_tool_accepts_what_the_base_accepted(tmp_path: Path, target: bytes) -> None:
    repo = make_git_repo(tmp_path, _LINKED_FILES)
    (repo / "docs" / "target.md").write_bytes(target)
    payload = _tool_object(
        asyncio.run(
            build_server(repo).call_tool(
                "agent_practice_docs_writing_frozen_regions",
                {"repo": str(repo), "file": "docs/target.md"},
            )
        )
    )
    regions = payload["regions"]
    assert isinstance(regions, list)
    linked = [json_object(r) for r in regions if json_object(r)["kind"] == "linked_heading"]
    assert [r["slug"] for r in linked] == ["steps"]
    assert [r["linked_from"] for r in linked] == [["docs/source.md"]]
