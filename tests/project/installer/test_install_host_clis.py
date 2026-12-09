"""How the install script finds host CLIs, stops on their failures and installs the host bridge."""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
from pathlib import Path

from tests.conftest import json_list, json_object, load_json_object
from tests.project.install_support import (
    CLAUDE_PLUGIN_LIST_TEMPLATE,
    CODEX_PLUGIN_LIST_TEMPLATE,
    ROOT,
    fake_bridge_wrapper,
    fake_host_cli_with_plugin_list,
    minimal_shell_path,
)


def _fake_executable(path: Path) -> None:
    path.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)


def _fake_host_cli(path: Path, log_path: Path, fail_command: str) -> None:
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env sh",
                f"printf '%s\\n' \"$*\" >> {str(log_path)!r}",
                f'if [ "$1 $2 $3" = "{fail_command}" ]; then',
                "  exit 17",
                "fi",
                "exit 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    path.chmod(0o755)


def test_install_script_auto_detects_host_clis_for_reinstall(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_executable(bin_dir / "claude")
    _fake_executable(bin_dir / "codex")
    env = {**os.environ, "PATH": minimal_shell_path(tmp_path, bin_dir)}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--dry-run"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "claude plugin marketplace remove agent-practice-docs-local" in result.stdout
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-local"
        in result.stdout
    )
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-repo"
        in result.stdout
    )
    assert (
        "claude plugin install --scope user agent-practice-docs@agent-practice-docs-local"
        in result.stdout
    )
    assert "codex plugin marketplace remove agent-practice-docs-local" in result.stdout
    assert "codex plugin add agent-practice-docs@agent-practice-docs-local" in result.stdout


def test_install_script_auto_skips_missing_host_clis(tmp_path: Path) -> None:
    env = {**os.environ, "PATH": minimal_shell_path(tmp_path)}
    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--dry-run"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "Claude Code CLI not found on PATH; skipping Claude plugin reinstall." in result.stdout
    assert "Codex CLI not found on PATH; skipping Codex plugin reinstall." in result.stdout
    assert "No Claude/Codex host CLIs found on PATH; CLI install only." in result.stdout


def test_install_script_explicit_missing_host_fails_before_build(tmp_path: Path) -> None:
    env = {**os.environ, "PATH": minimal_shell_path(tmp_path)}
    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "codex CLI not found on PATH" in result.stderr
    assert "scripts/build_plugin.py" not in result.stdout
    assert list(Path(os.environ["CODEX_HOME"]).iterdir()) == []


def test_install_script_stops_when_codex_marketplace_add_fails(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "codex.log"
    _fake_host_cli(bin_dir / "codex", log_path, "plugin marketplace add")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 17
    log = log_path.read_text(encoding="utf-8")
    assert "plugin marketplace add" in log
    assert "plugin add agent-practice-docs@agent-practice-docs-local" not in log


def test_install_script_stops_when_claude_marketplace_add_fails(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "claude.log"
    _fake_host_cli(bin_dir / "claude", log_path, "plugin marketplace add")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "claude"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 17
    log = log_path.read_text(encoding="utf-8")
    assert "plugin marketplace add" in log
    assert "plugin install --scope user agent-practice-docs@agent-practice-docs-local" not in log


def test_install_script_surfaces_missing_entry_point_failure_comprehensibly(
    tmp_path: Path,
) -> None:
    # C3: a manifest naming a missing entry point is a build failure, not a runtime
    # mystery. build_plugin.py raises ValueError, uncaught, naming the exact missing path
    # and the fix; install.sh's build_plugin() must not swallow or obscure that message.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_executable(bin_dir / "codex")
    empty_bin_dir = tmp_path / "empty-local-bin"
    empty_bin_dir.mkdir()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR": str(empty_bin_dir),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "missing installed MCP entry point" in result.stderr
    assert str(empty_bin_dir / "agent-practice-docs") in result.stderr
    assert "uv sync --project" in result.stderr


def test_install_script_bridge_dry_run_replaces_all_variants_for_both_hosts() -> None:
    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--skip-cli", "--host", "both", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "--mode bridge" in out

    # Both hosts remove every conflicting variant (local, repo, client, bridge) before
    # adding the bridge plugin.
    for variant in ("local", "repo", "client", "bridge"):
        assert f"codex plugin remove agent-practice-docs@agent-practice-docs-{variant}" in out
        assert f"codex plugin marketplace remove agent-practice-docs-{variant}" in out
        assert (
            f"claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-{variant}"
            in out
        )
        assert f"claude plugin marketplace remove agent-practice-docs-{variant}" in out

    assert "codex plugin add agent-practice-docs@agent-practice-docs-bridge" in out
    assert (
        "claude plugin install --scope user agent-practice-docs@agent-practice-docs-bridge" in out
    )


def test_install_script_bridge_dry_run_skips_cli_and_model_prewarm() -> None:
    # No --skip-cli here: bridge mode must skip CLI install and semantic prewarm on its own.
    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "codex", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "codex plugin add agent-practice-docs@agent-practice-docs-bridge" in out
    assert "uv tool install" not in out
    assert "agent-practice-docs warm" not in out


def test_install_script_bridge_really_invokes_host_clis_and_builds_wrapper_manifests(
    tmp_path: Path,
) -> None:
    # Real (non-dry-run) execution against fake host CLIs: proves the script actually
    # runs the replace/add sequence and that the real build emits wrapper manifests,
    # rather than only checking what --dry-run would print.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    codex_log = tmp_path / "codex.log"
    claude_log = tmp_path / "claude.log"
    fake_host_cli_with_plugin_list(
        bin_dir / "codex", codex_log, CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    fake_host_cli_with_plugin_list(
        bin_dir / "claude", claude_log, CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    fake_bridge_wrapper(bin_dir / "agent-practice-docs-host-bridge", tmp_path / "wrapper.log")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(tmp_path / "shim-bin"),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "both"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    codex = codex_log.read_text(encoding="utf-8")
    claude = claude_log.read_text(encoding="utf-8")
    for variant in ("local", "repo", "client", "bridge"):
        assert f"plugin remove agent-practice-docs@agent-practice-docs-{variant}" in codex
        assert f"plugin marketplace remove agent-practice-docs-{variant}" in codex
        assert (
            f"plugin uninstall --scope user agent-practice-docs@agent-practice-docs-{variant}"
            in claude
        )
        assert f"plugin marketplace remove agent-practice-docs-{variant}" in claude
    assert "plugin add agent-practice-docs@agent-practice-docs-bridge" in codex
    assert "plugin install --scope user agent-practice-docs@agent-practice-docs-bridge" in claude

    # The real build produced bridge manifests that launch the host wrapper.
    for host, manifest_dir in (("codex", ".codex-plugin"), ("claude", ".claude-plugin")):
        manifest = load_json_object(
            Path(env["AGENT_PRACTICE_DOCS_DIST_DIR"])
            / f"{host}-bridge"
            / "plugins"
            / "agent-practice-docs"
            / manifest_dir
            / "plugin.json"
        )
        server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
        assert server["command"] == "/home/user/.local/bin/agent-practice-docs-host-bridge"
        assert json_list(server["args"]) == ["mcp"]
        assert "env" not in server


def test_installer_tests_isolate_home_codex_and_claude_state() -> None:
    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    test_home = Path(os.environ["HOME"]).resolve()
    codex_home = Path(os.environ["CODEX_HOME"]).resolve()
    claude_dir = Path(os.environ["CLAUDE_CONFIG_DIR"]).resolve()

    assert test_home != real_home
    assert not codex_home.is_relative_to(real_home / ".codex")
    assert not claude_dir.is_relative_to(real_home / ".claude")
    assert codex_home.is_dir()
    assert claude_dir.is_dir()


def test_minimal_shell_path_hides_system_host_clis(tmp_path: Path) -> None:
    isolated_path = minimal_shell_path(tmp_path)

    for forbidden in (
        "codex",
        "claude",
        "grok",
        "agy",
        "uv",
        "agent-practice-docs",
        "agent-practice-docs-host-bridge",
    ):
        assert shutil.which(forbidden, path=isolated_path) is None
    assert shutil.which("bash", path=isolated_path) is not None
    assert shutil.which("sh", path=isolated_path) is not None
