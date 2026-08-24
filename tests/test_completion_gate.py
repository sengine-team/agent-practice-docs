from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from scripts.completion_gate import (
    DocgraphInvocation,
    GateResult,
    changed_md,
    docgraph_command_from_plugin,
    docgraph_commands,
    docgraph_runner_from_commands,
    run_docgraph_command,
    run_gate,
    run_snapshot,
)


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
    assert "a.md" in found and "b.md" in found


def test_changed_md_empty_for_code_only(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "code")
    assert changed_md(repo, start) == []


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
    assert isinstance(res, GateResult) and res.block is True
    # --blocking-only must be present in the check call
    check_calls = [a for a in captured if "check" in a]
    assert check_calls, "expected at least one 'check' invocation"
    assert all("--blocking-only" in a for a in check_calls)


def test_gate_check_argv_includes_blocking_only(tmp_path: Path) -> None:
    """The docgraph check invocation must carry --blocking-only to skip the reference scan."""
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
    """Documented tradeoff: --blocking-only means docgraph never emits orphan findings.

    The mock simulates real docgraph --blocking-only behaviour (no orphan returned
    when the flag is present).  The gate must not surface orphan on its result.
    """
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        # Simulate docgraph: --blocking-only suppresses advisory computation.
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
    assert res.block is False and called == []  # docgraph never invoked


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


def test_gate_degrades_when_docgraph_binary_absent(tmp_path: Path) -> None:
    """Runner returning (127, "") simulates OSError degrade — gate must not block."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        return (127, "")  # simulates OSError / binary not on PATH

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False


def test_gate_degrades_when_docgraph_json_is_not_object(tmp_path: Path) -> None:
    """Unexpected JSON shape from docgraph must not crash the hook process."""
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
    script = Path(__file__).parents[1] / "scripts" / "completion_gate.py"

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
    script = Path(__file__).parents[1] / "scripts" / "completion_gate.py"
    repo.joinpath(".docgraph", "session-start-sha").mkdir(parents=True)

    result = subprocess.run(
        [sys.executable, str(script), "--gate"],
        input="{}",
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_snapshot_main_degrades_when_docgraph_path_is_file(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = Path(__file__).parents[1] / "scripts" / "completion_gate.py"
    repo.joinpath(".docgraph").write_text("not a directory", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(script), "--snapshot"],
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_docgraph_command_uses_legacy_uv_run_project_shape(tmp_path: Path) -> None:
    """Coverage of the pre-entry-point local-mode manifest (``uv run --project ...``).

    Renamed from ``test_docgraph_command_uses_local_plugin_mcp_project``: once the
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
                    "docgraph": {
                        "command": "uv",
                        "args": [
                            "run",
                            "--project",
                            "/tmp/docgraph-mcp",
                            "--extra",
                            "semantic",
                            "docgraph-mcp",
                        ],
                    }
                }
            }
        )
    )

    assert docgraph_command_from_plugin(plugin_root) == DocgraphInvocation(
        [
            "uv",
            "run",
            "--project",
            "/tmp/docgraph-mcp",
            "--extra",
            "semantic",
            "docgraph",
        ],
        {},
    )


def test_docgraph_command_uses_client_entry_point_shape(tmp_path: Path) -> None:
    """Client-mode manifest shape: an absolute tool-bin path, empty args.

    Why this matters: without the entry-point branch in ``_docgraph_cli_command``,
    ``docgraph_command_from_plugin`` returns ``None`` for this shape and
    ``docgraph_commands`` falls back to a bare ``docgraph`` on ``PATH``. In a fleet
    client container that binary *does* exist — shared-devtools installs it beside
    ``docgraph-mcp`` — so the fallback would silently run whatever version happens to be
    on ``PATH`` instead of the manifest-pinned one, rather than crashing. In an
    environment that lacks a bare ``docgraph`` on ``PATH`` at all, the fallback instead
    hits ``FileNotFoundError`` -> ``(127, "")`` -> ``json.loads("{}")`` -> the gate
    silently stops gating. Both outcomes are wrong; this test pins the derivation that
    avoids both.
    """
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".claude-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": "/home/local-contributor/.local/bin/docgraph-mcp",
                        "args": [],
                    }
                }
            }
        )
    )

    assert docgraph_command_from_plugin(plugin_root) == DocgraphInvocation(
        ["/home/local-contributor/.local/bin/docgraph"], {}
    )


def test_docgraph_command_uses_local_entry_point_shape(tmp_path: Path) -> None:
    """Local-mode manifest shape: an absolute ``.venv/bin`` path, empty args.

    See ``test_docgraph_command_uses_client_entry_point_shape`` for why a missing
    translation here is a silent problem, not a crash, when a bare ``docgraph`` happens
    to be on ``PATH``.
    """
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": "/workspaces/docgraph-mcp/.venv/bin/docgraph-mcp",
                        "args": [],
                    }
                }
            }
        )
    )

    assert docgraph_command_from_plugin(plugin_root) == DocgraphInvocation(
        ["/workspaces/docgraph-mcp/.venv/bin/docgraph"], {}
    )


def test_docgraph_command_uses_repo_plugin_uvx_from(tmp_path: Path) -> None:
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".claude-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": "uvx",
                        "args": [
                            "--from",
                            "docgraph-mcp[semantic] @ git+https://example.test/repo@v1",
                            "docgraph-mcp",
                        ],
                    }
                }
            }
        )
    )

    assert docgraph_command_from_plugin(plugin_root) == DocgraphInvocation(
        [
            "uvx",
            "--from",
            "docgraph-mcp[semantic] @ git+https://example.test/repo@v1",
            "docgraph",
        ],
        {},
    )


def test_docgraph_runner_falls_back_when_command_fails_without_stdout() -> None:
    calls: list[list[str]] = []

    def run_command(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
        del env
        calls.append(argv)
        if argv[0] == "uv":
            return (2, "")
        return (0, '{"ok": true}')

    runner = docgraph_runner_from_commands(
        [
            DocgraphInvocation(["uv", "run", "docgraph"], {}),
            DocgraphInvocation(["docgraph"], {}),
        ],
        run_command,
    )

    assert runner(["check"]) == (0, '{"ok": true}')
    assert calls == [["uv", "run", "docgraph", "check"], ["docgraph", "check"]]


def test_docgraph_runner_keeps_nonzero_json_result() -> None:
    calls: list[list[str]] = []

    def run_command(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
        del env
        calls.append(argv)
        return (1, '{"baseline_issues": {"new": [{"type": "dangling"}]}}')

    runner = docgraph_runner_from_commands(
        [
            DocgraphInvocation(["uv", "run", "docgraph"], {}),
            DocgraphInvocation(["docgraph"], {}),
        ],
        run_command,
    )

    assert runner(["check"]) == (1, '{"baseline_issues": {"new": [{"type": "dangling"}]}}')
    assert calls == [["uv", "run", "docgraph", "check"]]


def test_docgraph_command_carries_manifest_env(tmp_path: Path) -> None:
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
                    "docgraph": {
                        "command": "/home/local-contributor/.local/bin/docgraph-mcp",
                        "args": [],
                        "env": {
                            "DOCGRAPH_EMBED_SOCKET_DIR": "/cache/shared-ai/embed-daemon",
                            "DOCGRAPH_EMBED_SOCKET_ID": "shared-gpu",
                            "DOCGRAPH_EMBED_CONNECT_ONLY": "1",
                        },
                    }
                }
            }
        )
    )

    assert docgraph_command_from_plugin(plugin_root) == DocgraphInvocation(
        ["/home/local-contributor/.local/bin/docgraph"],
        {
            "DOCGRAPH_EMBED_SOCKET_DIR": "/cache/shared-ai/embed-daemon",
            "DOCGRAPH_EMBED_SOCKET_ID": "shared-gpu",
            "DOCGRAPH_EMBED_CONNECT_ONLY": "1",
        },
    )


def test_docgraph_command_skips_manifest_with_non_string_env(tmp_path: Path) -> None:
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
                    "docgraph": {
                        "command": "/broken/bin/docgraph-mcp",
                        "args": [],
                        "env": {"DOCGRAPH_EMBED_CONNECT_ONLY": 1},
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
                    "docgraph": {
                        "command": "/home/local-contributor/.local/bin/docgraph-mcp",
                        "args": [],
                        "env": {"DOCGRAPH_EMBED_SOCKET_ID": "shared-gpu"},
                    }
                }
            }
        )
    )

    assert docgraph_command_from_plugin(plugin_root) == DocgraphInvocation(
        ["/home/local-contributor/.local/bin/docgraph"], {"DOCGRAPH_EMBED_SOCKET_ID": "shared-gpu"}
    )


def test_docgraph_command_warns_when_it_skips_a_malformed_env(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A skipped manifest is announced, because the fallback is the bug being fixed.

    With every manifest malformed the caller drops to a bare ``docgraph`` on PATH with
    no env, which spawns the private daemon. That must not happen silently.
    """
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": "/home/local-contributor/.local/bin/docgraph-mcp",
                        "args": [],
                        "env": {"DOCGRAPH_EMBED_CONNECT_ONLY": 1},
                    }
                }
            }
        )
    )

    assert docgraph_command_from_plugin(plugin_root) is None
    stderr = capsys.readouterr().err
    assert "plugin.json" in stderr
    assert "string-to-string mapping" in stderr


def test_docgraph_runner_passes_env_to_each_command() -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []

    def run_command(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
        calls.append((argv, dict(env)))
        if argv[0] == "uv":
            return (2, "")
        return (0, '{"ok": true}')

    runner = docgraph_runner_from_commands(
        [
            DocgraphInvocation(["uv", "run", "docgraph"], {"DOCGRAPH_EMBED_SOCKET_ID": "shared"}),
            DocgraphInvocation(["docgraph"], {"DOCGRAPH_EMBED_SOCKET_ID": "shared"}),
        ],
        run_command,
    )

    assert runner(["check"]) == (0, '{"ok": true}')
    assert calls == [
        (["uv", "run", "docgraph", "check"], {"DOCGRAPH_EMBED_SOCKET_ID": "shared"}),
        (["docgraph", "check"], {"DOCGRAPH_EMBED_SOCKET_ID": "shared"}),
    ]


def test_docgraph_commands_give_the_path_fallback_the_manifest_env(tmp_path: Path) -> None:
    """The bare-PATH fallback keeps the env: it picks the daemon, not the binary."""
    plugin_root = tmp_path / "plugin"
    manifest_dir = plugin_root / ".claude-plugin"
    manifest_dir.mkdir(parents=True)
    manifest_dir.joinpath("plugin.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": "/home/local-contributor/.local/bin/docgraph-mcp",
                        "args": [],
                        "env": {"DOCGRAPH_EMBED_CONNECT_ONLY": "1"},
                    }
                }
            }
        )
    )

    assert docgraph_commands(plugin_root) == [
        DocgraphInvocation(
            ["/home/local-contributor/.local/bin/docgraph"], {"DOCGRAPH_EMBED_CONNECT_ONLY": "1"}
        ),
        DocgraphInvocation(["docgraph"], {"DOCGRAPH_EMBED_CONNECT_ONLY": "1"}),
    ]


def test_run_command_overlays_env_on_the_parent_environment() -> None:
    """The overlay adds to the inherited environment rather than replacing it."""
    os.environ["DOCGRAPH_GATE_TEST_INHERITED"] = "inherited"
    try:
        returncode, stdout = run_docgraph_command(
            [
                sys.executable,
                "-c",
                (
                    "import os;"
                    "print(os.environ.get('DOCGRAPH_GATE_TEST_INHERITED'),"
                    "os.environ.get('DOCGRAPH_EMBED_SOCKET_ID'))"
                ),
            ],
            {"DOCGRAPH_EMBED_SOCKET_ID": "shared-gpu"},
        )
    finally:
        del os.environ["DOCGRAPH_GATE_TEST_INHERITED"]

    assert returncode == 0
    assert stdout.strip() == "inherited shared-gpu"
