"""Completion-gate manifest command derivation and runner fallback behavior."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING

import pytest

from scripts.completion_gate import (
    AgentPracticeDocsInvocation,
    agent_practice_docs_command_from_plugin,
    agent_practice_docs_commands,
    agent_practice_docs_runner_from_commands,
    run_agent_practice_docs_command,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


def _write_manifest(plugin_root: Path, relpath: str, payload: dict[str, object]) -> None:
    target = plugin_root / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload), encoding="utf-8")


def test_agent_practice_docs_command_uses_legacy_uv_run_project_shape(tmp_path: Path) -> None:
    """Cached pre-entry-point local manifests using ``uv run --project`` still translate."""
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".codex-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "uv",
                    "args": [
                        "run",
                        "--project",
                        "/tmp/agent-practice-docs",
                        "--extra",
                        "semantic",
                        "agent-practice-docs",
                        "mcp",
                    ],
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        [
            "uv",
            "run",
            "--project",
            "/tmp/agent-practice-docs",
            "--extra",
            "semantic",
            "agent-practice-docs",
        ],
        {},
    )


@pytest.mark.parametrize(("executable", "arguments"), [("agent-practice-docs", ["mcp"])])
def test_agent_practice_docs_command_uses_client_entry_point_shape(
    tmp_path: Path, executable: str, arguments: list[str]
) -> None:
    """The gate must use the client manifest's installed CLI even when PATH differs."""
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".claude-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": f"/home/local-contributor/.local/bin/{executable}",
                    "args": arguments,
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/home/local-contributor/.local/bin/agent-practice-docs"], {}
    )


def test_agent_practice_docs_command_uses_local_entry_point_shape(tmp_path: Path) -> None:
    """The local manifest selects the CLI in the checkout virtual environment."""
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".codex-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "/workspaces/agent-practice-docs/.venv/bin/agent-practice-docs",
                    "args": ["mcp"],
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/workspaces/agent-practice-docs/.venv/bin/agent-practice-docs"], {}
    )


def test_agent_practice_docs_command_uses_antigravity_mcp_config(tmp_path: Path) -> None:
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        "mcp_config.json",
        {
            "mcpServers": {
                "apd": {
                    "command": "/workspaces/agent-practice-docs/.venv/bin/agent-practice-docs",
                    "args": ["mcp"],
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/workspaces/agent-practice-docs/.venv/bin/agent-practice-docs"], {}
    )


@pytest.mark.parametrize(
    ("distribution", "launcher"),
    [("agent-practice-docs", ["agent-practice-docs", "mcp"])],
)
def test_agent_practice_docs_command_uses_repo_plugin_uvx_from(
    tmp_path: Path, distribution: str, launcher: list[str]
) -> None:
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".claude-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "uvx",
                    "args": [
                        "--from",
                        f"{distribution}[semantic] @ git+https://example.test/repo@v1",
                        *launcher,
                    ],
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        [
            "uvx",
            "--from",
            f"{distribution}[semantic] @ git+https://example.test/repo@v1",
            "agent-practice-docs",
        ],
        {},
    )


def test_agent_practice_docs_runner_falls_back_when_command_fails_without_stdout() -> None:
    calls: list[list[str]] = []

    def run_command(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
        del env
        calls.append(argv)
        if argv[0] == "uv":
            return (2, "")
        return (0, '{"ok": true}')

    runner = agent_practice_docs_runner_from_commands(
        [
            AgentPracticeDocsInvocation(["uv", "run", "agent-practice-docs"], {}),
            AgentPracticeDocsInvocation(["agent-practice-docs"], {}),
        ],
        run_command,
    )

    assert runner(["check"]) == (0, '{"ok": true}')
    assert calls == [
        ["uv", "run", "agent-practice-docs", "check"],
        ["agent-practice-docs", "check"],
    ]


def test_agent_practice_docs_runner_keeps_nonzero_json_result() -> None:
    calls: list[list[str]] = []

    def run_command(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
        del env
        calls.append(argv)
        return (1, '{"baseline_issues": {"new": [{"type": "dangling"}]}}')

    runner = agent_practice_docs_runner_from_commands(
        [
            AgentPracticeDocsInvocation(["uv", "run", "agent-practice-docs"], {}),
            AgentPracticeDocsInvocation(["agent-practice-docs"], {}),
        ],
        run_command,
    )

    assert runner(["check"]) == (1, '{"baseline_issues": {"new": [{"type": "dangling"}]}}')
    assert calls == [["uv", "run", "agent-practice-docs", "check"]]


def test_agent_practice_docs_command_carries_manifest_env(tmp_path: Path) -> None:
    """The shared-daemon env block travels with the argv so the CLI never spawns a private daemon."""
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".codex-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "/home/local-contributor/.local/bin/agent-practice-docs",
                    "args": ["mcp"],
                    "env": {
                        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": "/cache/shared-ai/embed-daemon",
                        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-gpu",
                        "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
                    },
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/home/local-contributor/.local/bin/agent-practice-docs"],
        {
            "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": "/cache/shared-ai/embed-daemon",
            "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-gpu",
            "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
        },
    )


def test_agent_practice_docs_command_skips_manifest_with_non_string_env(tmp_path: Path) -> None:
    """A malformed env block skips the manifest instead of running the CLI bare."""
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".codex-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "/broken/bin/agent-practice-docs",
                    "args": ["mcp"],
                    "env": {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": 1},
                }
            }
        },
    )
    _write_manifest(
        plugin_root,
        ".claude-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "/home/local-contributor/.local/bin/agent-practice-docs",
                    "args": ["mcp"],
                    "env": {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-gpu"},
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/home/local-contributor/.local/bin/agent-practice-docs"],
        {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-gpu"},
    )


def test_agent_practice_docs_command_warns_when_it_skips_a_malformed_env(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A skipped manifest is announced on stderr so the bare-PATH fallback is never silent."""
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".codex-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "/home/local-contributor/.local/bin/agent-practice-docs",
                    "args": ["mcp"],
                    "env": {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": 1},
                }
            }
        },
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) is None
    stderr = capsys.readouterr().err
    assert "plugin.json" in stderr
    assert "string-to-string mapping" in stderr


def test_agent_practice_docs_runner_passes_env_to_each_command() -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []

    def run_command(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
        calls.append((argv, dict(env)))
        if argv[0] == "uv":
            return (2, "")
        return (0, '{"ok": true}')

    runner = agent_practice_docs_runner_from_commands(
        [
            AgentPracticeDocsInvocation(
                ["uv", "run", "agent-practice-docs"],
                {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared"},
            ),
            AgentPracticeDocsInvocation(
                ["agent-practice-docs"], {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared"}
            ),
        ],
        run_command,
    )

    assert runner(["check"]) == (0, '{"ok": true}')
    assert calls == [
        (
            ["uv", "run", "agent-practice-docs", "check"],
            {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared"},
        ),
        (["agent-practice-docs", "check"], {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared"}),
    ]


def test_agent_practice_docs_commands_give_the_path_fallback_the_manifest_env(
    tmp_path: Path,
) -> None:
    """The bare-PATH fallback keeps the env: it picks the daemon, not the binary."""
    plugin_root = tmp_path / "plugin"
    _write_manifest(
        plugin_root,
        ".claude-plugin/plugin.json",
        {
            "mcpServers": {
                "agent-practice-docs": {
                    "command": "/home/local-contributor/.local/bin/agent-practice-docs",
                    "args": ["mcp"],
                    "env": {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1"},
                }
            }
        },
    )

    assert agent_practice_docs_commands(plugin_root) == [
        AgentPracticeDocsInvocation(
            ["/home/local-contributor/.local/bin/agent-practice-docs"],
            {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1"},
        ),
        AgentPracticeDocsInvocation(
            ["agent-practice-docs"], {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1"}
        ),
    ]


def test_run_command_overlays_env_on_the_parent_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The overlay adds to the inherited environment rather than replacing it."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_GATE_TEST_INHERITED", "inherited")
    returncode, stdout = run_agent_practice_docs_command(
        [
            sys.executable,
            "-c",
            (
                "import os;"
                "print(os.environ.get('AGENT_PRACTICE_DOCS_GATE_TEST_INHERITED'),"
                "os.environ.get('AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID'))"
            ),
        ],
        {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-gpu"},
    )

    assert returncode == 0
    assert stdout.strip() == "inherited shared-gpu"
