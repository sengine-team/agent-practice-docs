from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from scripts.completion_gate import (
    AgentPracticeDocsInvocation,
    GateResult,
    agent_practice_docs_command_from_plugin,
    agent_practice_docs_commands,
    agent_practice_docs_runner_from_commands,
    changed_md,
    hook_repository,
    run_agent_practice_docs_command,
    run_gate,
    run_snapshot,
)

if TYPE_CHECKING:
    from collections.abc import Mapping


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "seed.txt").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "seed")
    start = _git(repo, "rev-parse", "HEAD").strip()
    return repo, start


def test_changed_md_detects_committed_and_working(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "doc")  # committed since start
    (repo / "b.md").write_text("# b")  # working-tree, untracked
    found = set(changed_md(repo, start))
    assert "a.md" in found
    assert "b.md" in found


def test_changed_md_empty_for_code_only(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "code")
    assert changed_md(repo, start) == []


def test_antigravity_hook_requires_event_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_HOOK_HOST", "agy")
    repo = tmp_path / "project"
    repo.mkdir()

    assert hook_repository({}) is None
    assert hook_repository({"cwd": str(repo)}) == repo


def _check_json(new_types: list[str]) -> str:
    new = [{"type": t} for t in new_types]
    return json.dumps(
        {"baseline_issues": {"known": [], "new": new, "resolved": []}, "issues": new, "summary": {}}
    )


def test_gate_blocks_on_new_dangling(tmp_path: Path) -> None:
    """Gate still blocks on a new dangling reference even with --blocking-only active."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")  # baseline must exist for gate to run
    captured: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        captured.append(args)
        return (1, _check_json(["dangling"]))  # exit 1 on new error

    res = run_gate(repo, bl, start, False, runner)
    assert isinstance(res, GateResult)
    assert res.block is True
    # --blocking-only must be present in the check call
    check_calls = [a for a in captured if "check" in a]
    assert check_calls, "expected at least one 'check' invocation"
    assert all("--blocking-only" in a for a in check_calls)


def test_gate_check_argv_includes_blocking_only(tmp_path: Path) -> None:
    """The agent-practice-docs check invocation must carry --blocking-only to skip the reference scan."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")
    captured: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        captured.append(args)
        return (0, _check_json([]))

    run_gate(repo, bl, start, False, runner)
    check_calls = [a for a in captured if "check" in a]
    assert check_calls, "expected a 'check' call from run_gate"
    assert all("--blocking-only" in a for a in check_calls), (
        f"--blocking-only missing from check argv: {check_calls}"
    )


def test_gate_orphan_not_surfaced_with_blocking_only(tmp_path: Path) -> None:
    """Documented tradeoff: --blocking-only means agent-practice-docs never emits orphan findings.

    The mock simulates real agent-practice-docs --blocking-only behaviour (no orphan returned
    when the flag is present).  The gate must not surface orphan on its result.
    """
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        # Simulate agent-practice-docs: --blocking-only suppresses advisory computation.
        if "--blocking-only" in args:
            return (0, _check_json([]))
        return (0, _check_json(["orphan"]))

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
    assert not any("orphan" in adv for adv in res.new_advisories), (
        "orphan must not surface when --blocking-only is active"
    )


def test_gate_surfaces_advisory_without_block(tmp_path: Path) -> None:
    """Non-blocking types in the runner response do not cause gate to block."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")  # baseline must exist for gate to run

    def runner(args: list[str]) -> tuple[int, str]:
        return (0, _check_json(["field_conflict"]))

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
    assert any("field_conflict" in s for s in res.new_advisories)


def test_snapshot_check_argv_includes_blocking_only(tmp_path: Path) -> None:
    """--snapshot baseline must use --blocking-only for type-set symmetry with the gate."""
    repo, _ = _repo(tmp_path)
    bl = tmp_path / "bl.json"
    captured: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        captured.append(args)
        return (0, "")

    run_snapshot(repo, bl, runner)
    check_calls = [a for a in captured if "check" in a]
    assert check_calls, "expected a 'check' call from run_snapshot"
    assert all("--blocking-only" in a for a in check_calls), (
        f"--blocking-only missing from snapshot check argv: {check_calls}"
    )
    assert all("--update-baseline" in a for a in check_calls), (
        "snapshot check must write the baseline (--update-baseline)"
    )


def test_gate_noop_when_no_md(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c")
    called: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        called.append(args)
        return (0, "{}")

    res = run_gate(repo, tmp_path / "bl.json", start, False, runner)
    assert res.block is False
    assert called == []


def test_gate_degrades_on_stop_hook_active(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")

    def runner(args: list[str]) -> tuple[int, str]:
        return (1, _check_json(["dangling"]))

    res = run_gate(repo, tmp_path / "bl.json", start, True, runner)  # re-entry
    assert res.block is False


def test_gate_noop_when_baseline_missing(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")

    def runner(args: list[str]) -> tuple[int, str]:
        return (1, _check_json(["dangling"]))

    res = run_gate(
        repo, tmp_path / "missing-bl.json", start, False, runner
    )  # baseline path does not exist
    assert res.block is False


def test_gate_degrades_when_agent_practice_docs_binary_absent(tmp_path: Path) -> None:
    """Runner returning (127, "") simulates OSError degrade — gate must not block."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        return (127, "")  # simulates OSError / binary not on PATH

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False


def test_gate_degrades_when_agent_practice_docs_json_is_not_object(tmp_path: Path) -> None:
    """Unexpected JSON shape from agent_practice_docs must not crash the hook process."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        return (0, "[]")

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
    assert "JSON object" in res.reason


def test_gate_main_degrades_when_hook_input_is_not_object(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = Path(__file__).parents[3] / "scripts" / "completion_gate.py"

    result = subprocess.run(
        [sys.executable, str(script), "--gate"],
        input="[]",
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_gate_main_degrades_when_start_sha_path_is_directory(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = Path(__file__).parents[3] / "scripts" / "completion_gate.py"
    repo.joinpath(".agent-practice-docs", "session-start-sha").mkdir(parents=True)

    result = subprocess.run(
        [sys.executable, str(script), "--gate"],
        input="{}",
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_snapshot_main_degrades_when_agent_practice_docs_path_is_file(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = Path(__file__).parents[3] / "scripts" / "completion_gate.py"
    repo.joinpath(".agent-practice-docs").write_text("not a directory", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(script), "--snapshot"],
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_agent_practice_docs_command_uses_legacy_uv_run_project_shape(tmp_path: Path) -> None:
    """Coverage of the pre-entry-point local-mode manifest (``uv run --project ...``).

    Renamed from ``test_agent_practice_docs_command_uses_local_plugin_mcp_project``: once the
    builder emits the installed-entry-point shape for local mode (a later task), this
    ``uv run --project`` shape is no longer what "local" produces — it is only a cached
    older manifest that must still translate (Task 2 Decisions, legacy `uv`/`uvx`
    branch).
    """
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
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
            }
        )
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
    manifest_dir = plugin_root / ".claude-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": f"/home/local-contributor/.local/bin/{executable}",
                        "args": arguments,
                    }
                }
            }
        )
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/home/local-contributor/.local/bin/agent-practice-docs"], {}
    )


def test_agent_practice_docs_command_uses_local_entry_point_shape(tmp_path: Path) -> None:
    """The local manifest selects the CLI in the checkout virtual environment."""
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "/workspaces/agent-practice-docs/.venv/bin/agent-practice-docs",
                        "args": ["mcp"],
                    }
                }
            }
        )
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/workspaces/agent-practice-docs/.venv/bin/agent-practice-docs"], {}
    )


def test_agent_practice_docs_command_uses_antigravity_mcp_config(tmp_path: Path) -> None:
    plugin_root = tmp_path / "plugin"
    plugin_root.mkdir()
    plugin_root.joinpath("mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "apd": {
                        "command": "/workspaces/agent-practice-docs/.venv/bin/agent-practice-docs",
                        "args": ["mcp"],
                    }
                }
            }
        )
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
    manifest_dir = plugin_root / ".claude-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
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
            }
        )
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
    """The shared-daemon env block travels with the argv.

    Why this matters: the MCP manifest is where the fleet pins the shared embedding
    daemon (socket dir, socket id, connect-only). The hook shells out to the CLI rather
    than through the MCP server, so if it drops that env the CLI spawns its own private
    model copy on the default socket. That shows up as a stray daemon holding GPU memory.
    """
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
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
            }
        )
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
    """A malformed env block skips the manifest instead of running the CLI bare.

    Running without the env is the exact failure this env block prevents, so falling
    through to the next manifest is better than honouring a half-read one.
    """
    plugin_root = tmp_path / "plugin"
    codex_dir = plugin_root / ".codex-plugin"
    codex_dir.mkdir(parents=True)
    codex_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "/broken/bin/agent-practice-docs",
                        "args": ["mcp"],
                        "env": {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": 1},
                    }
                }
            }
        )
    )
    claude_dir = plugin_root / ".claude-plugin"
    claude_dir.mkdir(parents=True)
    claude_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "/home/local-contributor/.local/bin/agent-practice-docs",
                        "args": ["mcp"],
                        "env": {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-gpu"},
                    }
                }
            }
        )
    )

    assert agent_practice_docs_command_from_plugin(plugin_root) == AgentPracticeDocsInvocation(
        ["/home/local-contributor/.local/bin/agent-practice-docs"],
        {"AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-gpu"},
    )


def test_agent_practice_docs_command_warns_when_it_skips_a_malformed_env(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A skipped manifest is announced, because the fallback is the bug being fixed.

    With every manifest malformed the caller drops to a bare ``agent-practice-docs`` on PATH with
    no env, which spawns the private daemon. That must not happen silently.
    """
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "/home/local-contributor/.local/bin/agent-practice-docs",
                        "args": ["mcp"],
                        "env": {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": 1},
                    }
                }
            }
        )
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
    manifest_dir = plugin_root / ".claude-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "/home/local-contributor/.local/bin/agent-practice-docs",
                        "args": ["mcp"],
                        "env": {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1"},
                    }
                }
            }
        )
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


def test_run_command_overlays_env_on_the_parent_environment() -> None:
    """The overlay adds to the inherited environment rather than replacing it."""
    os.environ["AGENT_PRACTICE_DOCS_GATE_TEST_INHERITED"] = "inherited"
    try:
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
    finally:
        del os.environ["AGENT_PRACTICE_DOCS_GATE_TEST_INHERITED"]

    assert returncode == 0
    assert stdout.strip() == "inherited shared-gpu"
