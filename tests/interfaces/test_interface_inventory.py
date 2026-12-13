"""Pins the complete CLI command paths and MCP tool, resource and prompt surface.

The command and tool data below was generated from the pre-split ``cli.py`` and ``server.py``;
the resources and prompts were captured from the server after the split. A command, tool,
resource or prompt that disappears, is renamed, or changes parameters or schema fails here.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import typer.main
from typer.core import TyperCommand, TyperGroup

from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server
from tests.interfaces.inventory_mcp_maintenance_tools import EXPECTED_MCP_MAINTENANCE_TOOLS
from tests.interfaces.inventory_mcp_read_tools import EXPECTED_MCP_READ_TOOLS

if TYPE_CHECKING:
    from pathlib import Path

# (command path, parameter names in declaration order), in help-listing order.
EXPECTED_CLI_COMMANDS: list[tuple[str, list[str]]] = [
    ("mcp", ["repo", "sidecar"]),
    (
        "search",
        [
            "query",
            "repo",
            "limit",
            "kind",
            "level",
            "status",
            "audience",
            "view",
            "max_snippet_chars",
            "json_output",
            "sidecar",
        ],
    ),
    ("neighbors", ["path", "repo", "depth", "limit", "show_all", "sidecar"]),
    (
        "show",
        [
            "path",
            "repo",
            "body_mode",
            "section",
            "range_spec",
            "max_chars",
            "include_body",
            "json_output",
            "sidecar",
        ],
    ),
    ("graph", ["repo", "format", "limit", "show_all", "sidecar"]),
    ("status", ["repo", "sidecar"]),
    ("warm", []),
    ("new", ["kind", "slug", "repo", "dry_run", "link", "status", "sidecar"]),
    ("context-init", ["repo", "sidecar", "allow_non_git"]),
    ("reindex", ["repo", "health", "sidecar"]),
    ("index-health", ["repo", "json_output", "types", "include_clean", "sidecar"]),
    (
        "cleanup",
        ["repo", "json_output", "types", "only", "dry_run", "apply", "plan_id", "yes", "sidecar"],
    ),
    (
        "check",
        [
            "repo",
            "strict",
            "advisory",
            "json_output",
            "summary",
            "types",
            "output",
            "limit",
            "baseline",
            "update_baseline",
            "blocking_only",
            "sidecar",
        ],
    ),
    ("migrate-docs plan", ["repo", "ledger", "json_output", "types", "sidecar"]),
    ("embed-daemon status", []),
    ("embed-daemon loader-status", []),
    ("embed-daemon start", []),
    ("embed-daemon stop", ["socket_path"]),
    ("embed-daemon kill", ["force", "socket_path"]),
    ("embed-daemon up", ["wait", "no_spawn"]),
    ("embed-daemon warm", ["wait"]),
    ("config show", ["json_output"]),
    (
        "doc-retirer plan",
        ["repo", "json_output", "types", "only", "candidates_file", "include_stale", "sidecar"],
    ),
    (
        "doc-retirer apply",
        [
            "repo",
            "json_output",
            "plan_id",
            "yes",
            "types",
            "only",
            "candidates_file",
            "include_stale",
            "sidecar",
        ],
    ),
    ("handoff name", ["slug"]),
    ("handoff active", ["dir", "json", "scope", "worktree"]),
    ("handoff list", ["dir", "json", "scope", "worktree"]),
    ("handoff check-pointers", ["file", "root"]),
    ("handoff scan", ["file"]),
    ("handoff retire", ["predecessor", "successor", "archive_dir"]),
    ("handoff prune", ["archive_dir", "keep"]),
    ("doctor md", ["repo", "json_output", "sidecar"]),
    ("writing standard", ["scope", "format"]),
    (
        "writing check",
        [
            "file",
            "repo",
            "format",
            "profile",
            "definition_source",
            "link_source",
            "git_repo",
            "commit_url_template",
            "compare_url_template",
        ],
    ),
    (
        "writing prepare",
        [
            "file",
            "session",
            "repo",
            "json_output",
            "editable_lines",
            "protect_lines",
            "profile",
            "definition_source",
            "link_source",
            "git_repo",
            "commit_url_template",
            "compare_url_template",
        ],
    ),
    ("writing verify-edit", ["session", "session_sha256", "apply", "json_output"]),
    (
        "writing link-commits",
        ["file", "git_repo", "commit_url_template", "compare_url_template", "repo", "link_source"],
    ),
    ("writing frozen-regions", ["file", "repo", "json_output", "link_source"]),
    ("writing verify", ["base", "repo", "json_output"]),
    ("memory status", ["repo", "profile", "config"]),
    ("memory reindex", ["repo", "profile", "config"]),
    ("memory search", ["query", "repo", "profile", "config", "scope", "repo_id", "limit"]),
    ("memory show", ["entry_id", "repo", "profile", "config", "scope", "repo_id"]),
    ("memory wakeup", ["repo", "profile", "config", "scope", "repo_id", "limit", "max_characters"]),
    ("memory promote plan", ["request_json", "repo", "profile", "config"]),
    ("memory promote apply", ["plan_json", "confirmation_digest", "repo", "profile", "config"]),
    ("sidecar init", ["upstream", "sidecar", "json_output"]),
]

# name -> (description, input schema), in tool-listing order. The entries live in two data
# modules so that neither passes the file-size limit.
EXPECTED_MCP_TOOLS: list[tuple[str, str, dict[str, Any]]] = [
    *EXPECTED_MCP_READ_TOOLS,
    *EXPECTED_MCP_MAINTENANCE_TOOLS,
]


def _walk(command: object, path: tuple[str, ...], found: list[tuple[str, list[str]]]) -> None:
    if isinstance(command, TyperGroup):
        for name, sub in command.commands.items():
            _walk(sub, (*path, name), found)
        return
    if not isinstance(command, TyperCommand):
        msg = f"unexpected command type at {' '.join(path)!r}: {type(command).__name__}"
        raise TypeError(msg)
    found.append((" ".join(path), [param.name or "" for param in command.params]))


def test_cli_command_paths_and_parameters_are_unchanged() -> None:
    found: list[tuple[str, list[str]]] = []
    _walk(typer.main.get_command(app), (), found)
    assert found == EXPECTED_CLI_COMMANDS


def test_mcp_tool_names_descriptions_and_schemas_are_unchanged(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    tools = asyncio.run(build_server(tmp_path).list_tools())
    found = [(tool.name, tool.description or "", tool.inputSchema) for tool in tools]
    assert found == EXPECTED_MCP_TOOLS


# (uri, name, description, mime type), in registration order. Captured from the server after
# the interface split; the pre-split server registered the same three writing resources.
EXPECTED_MCP_RESOURCES: list[tuple[str, str, str | None, str | None]] = [
    (
        "agent-practice-docs://writing/communication-standard",
        "writing_communication_standard_resource",
        "Communication standard body (static package data; no repo).",
        "text/plain",
    ),
    (
        "agent-practice-docs://writing/avoided-words",
        "writing_avoided_words_resource",
        "Avoided-words blocklist body (static package data; no repo).",
        "text/plain",
    ),
    (
        "agent-practice-docs://writing/frozen-regions",
        "writing_frozen_regions_resource",
        "Active frozen-region kinds for the server's repo.\n\n"
        "May resolve the server's ``repo``; if resolution fails off-repo it returns\n"
        "a degraded contract (defaults, with a ``note``) rather than crashing.\n",
        "text/plain",
    ),
]

# (name, description, argument names), in registration order.
EXPECTED_MCP_PROMPTS: list[tuple[str, str | None, list[str]]] = [
    (
        "communication-standard",
        "One-shot communication standard body for a system frame (static data).",
        [],
    ),
]


def test_mcp_resources_are_unchanged(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    server = build_server(tmp_path)
    resources = asyncio.run(server.list_resources())
    found = [(str(item.uri), item.name, item.description, item.mimeType) for item in resources]
    assert found == EXPECTED_MCP_RESOURCES
    assert asyncio.run(server.list_resource_templates()) == []


def test_mcp_prompts_are_unchanged(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    prompts = asyncio.run(build_server(tmp_path).list_prompts())
    found = [
        (item.name, item.description, [argument.name for argument in item.arguments or []])
        for item in prompts
    ]
    assert found == EXPECTED_MCP_PROMPTS
