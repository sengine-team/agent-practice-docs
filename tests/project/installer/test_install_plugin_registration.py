"""How the install script checks plugin registration after install and installs the bridge shim."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from typing import TYPE_CHECKING

import pytest

from tests.project.install_support import (
    CLAUDE_PLUGIN_LIST_TEMPLATE,
    CODEX_PLUGIN_LIST_TEMPLATE,
    ROOT,
    fake_bridge_wrapper,
    fake_host_cli_with_plugin_list,
    minimal_shell_path,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("marketplace", "plugin", "extra_rows", "list_status"),
    [
        pytest.param(True, True, 0, 0, id="present"),
        pytest.param(True, True, 16_384, 0, id="present-in-large-list"),
        pytest.param(True, False, 16_384, 0, id="missing-plugin-in-large-list"),
        pytest.param(False, True, 0, 0, id="missing-marketplace"),
        pytest.param(False, False, 0, 7, id="list-command-failed"),
        pytest.param(True, True, 0, 7, id="list-command-failed-with-matching-rows"),
    ],
)
def test_verify_codex_plugin_listing(
    tmp_path: Path, marketplace: bool, plugin: bool, extra_rows: int, list_status: int
) -> None:
    # Load only the verifier and the installer's shell options. The mock supports
    # only `plugin list`, so this test cannot attempt any installation.
    installer = (ROOT / "install.sh").read_text(encoding="utf-8")
    verifier = re.search(
        r"^verify_codex_plugin\(\) \{\n.*?^\}$", installer, re.MULTILINE | re.DOTALL
    )
    assert verifier is not None
    shell_options = next(line for line in installer.splitlines() if line.startswith("set "))
    assert shell_options == "set -euo pipefail"
    header, plugin_row, _ = CODEX_PLUGIN_LIST_TEMPLATE.format(mode="local").rsplit("\n", 2)
    listing = (f"{header}\n" if marketplace else "") + (f"{plugin_row}\n" if plugin else "")
    listing += "fixture@other   installed, enabled  1.0.0    /fixture/plugins/other\n" * extra_rows
    (tmp_path / "listing.txt").write_text(listing, encoding="utf-8")

    mock_and_call = """
codex() {
  printf '%s\\n' "$@" > mock-args.txt
  [[ $# -eq 2 && $1 == plugin && $2 == list ]] || return 99
  cat listing.txt
  if [[ $list_status -ne 0 ]]; then
    printf 'mock listing error\\n' >&2
  fi
  return "$list_status"
}
list_status=$1
DRY_RUN=0
MODE=local
verify_codex_plugin
printf 'verification completed\\n'
"""
    result = subprocess.run(
        [
            "bash",
            "-p",
            "-c",
            f"{shell_options}\n{verifier[0]}\n{mock_and_call}",
            "bash",
            str(list_status),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert (tmp_path / "mock-args.txt").read_text(encoding="utf-8") == "plugin\nlist\n"
    if list_status:
        assert result.returncode == 1
        assert result.stdout == ""
        assert result.stderr.splitlines() == [
            "mock listing error",
            f"ERROR: Codex registration verification failed: 'codex plugin list' exited with status {list_status}.",
        ]
    elif marketplace and plugin:
        assert result.returncode == 0, result.stderr
        assert "Verified Codex registration" in result.stdout
        assert result.stdout.endswith("verification completed\n")
        assert result.stderr == ""
    else:
        assert result.returncode == 1
        assert result.stdout == ""
        assert "Codex registration verification failed" in result.stderr
        assert ("marketplace 'agent-practice-docs-local' is not registered" in result.stderr) == (
            not marketplace
        )
        assert (
            "plugin agent-practice-docs@agent-practice-docs-local is not installed and enabled"
            in result.stderr
        ) == (not plugin)


@pytest.mark.parametrize(
    ("agent_ops", "status", "trusted", "message"),
    [
        pytest.param("current", 0, True, "", id="trusts"),
        pytest.param("current", 5, True, "ERROR: 'agent-ops trust-codex-hooks", id="trust-fails"),
        pytest.param("old", 0, False, "WARNING: installed agent-ops", id="lacks-plugin-flag"),
        pytest.param(None, 0, False, "WARNING: agent-ops is not on PATH", id="missing"),
    ],
)
def test_trust_codex_hooks_guards(
    tmp_path: Path, agent_ops: str | None, status: int, trusted: bool, message: str
) -> None:
    # Load only the helper and what it calls. agent-ops is a shell function or absent,
    # and PATH holds only shell tools, so the real agent-ops can never run.
    installer = (ROOT / "install.sh").read_text(encoding="utf-8")
    functions = [
        re.search(rf"^{name}\(\) \{{\n.*?^\}}$", installer, re.MULTILINE | re.DOTALL)
        for name in ("print_cmd", "run_cmd", "trust_codex_hooks")
    ]
    assert all(functions)
    help_flags = {"current": "[--dry-run] [--plugin NAME]", "old": "[--dry-run]"}
    mock = (
        ""
        if agent_ops is None
        else f"""
agent-ops() {{
  if [[ $2 == --help ]]; then echo 'usage: agent-ops trust-codex-hooks {help_flags[agent_ops]}'; return 0; fi
  printf '%s\\n' "$*" > trust-args.txt
  return {status}
}}
"""
    )
    script = "\n".join(
        ["set -euo pipefail", *(f[0] for f in functions if f), mock, "DRY_RUN=0", "MODE=local"]
    )
    script += "\ntrust_codex_hooks\nprintf 'install continued\\n'\n"
    result = subprocess.run(
        ["bash", "-p", "-c", script],
        cwd=tmp_path,
        env={"PATH": minimal_shell_path(tmp_path)},
        capture_output=True,
        text=True,
        timeout=10,
    )

    selector = "agent-practice-docs@agent-practice-docs-local"
    args = tmp_path / "trust-args.txt"
    assert args.exists() == trusted
    if trusted:
        assert args.read_text(encoding="utf-8") == f"trust-codex-hooks --plugin {selector}\n"
    assert (result.returncode == 1) == (status != 0)
    assert result.stdout.endswith("install continued\n") == (status == 0)
    if message:
        assert message in result.stderr
        assert len([line for line in result.stderr.splitlines() if "WARNING" in line]) <= 1
    else:
        assert result.stderr == ""


def test_install_script_fails_when_codex_registration_missing_after_add(tmp_path: Path) -> None:
    # `codex plugin add` exits 0 but the registration never lands in config.toml
    # (the state this repo hit when an external config rewrite wiped it). The
    # installer must fail actionably instead of claiming success off a stale cache.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "codex.log"
    fake_host_cli_with_plugin_list(bin_dir / "codex", log_path, "No plugins installed.\n")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "plugin add agent-practice-docs@agent-practice-docs-local" in log_path.read_text(
        encoding="utf-8"
    )
    assert "Codex registration verification failed" in result.stderr
    assert "cache" in result.stderr


def test_install_script_verifies_codex_registration_after_add(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "codex.log"
    fake_host_cli_with_plugin_list(
        bin_dir / "codex", log_path, CODEX_PLUGIN_LIST_TEMPLATE.format(mode="local")
    )
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    agent_ops = bin_dir / "agent-ops"
    agent_ops.write_text(
        "#!/usr/bin/env sh\n"
        'if [ "$2" = --help ]; then echo "usage: [--plugin NAME]"; exit 0; fi\n'
        f"printf '%s\\n' \"$*\" >> {str(log_path)!r}\n",
        encoding="utf-8",
    )
    agent_ops.chmod(0o755)

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "Verified Codex registration" in result.stdout
    # Both fakes share one log, so it records the order: re-trust follows the install.
    calls = log_path.read_text(encoding="utf-8").splitlines()
    trust = "trust-codex-hooks --plugin agent-practice-docs@agent-practice-docs-local"
    assert calls.index(trust) > calls.index(
        "plugin add agent-practice-docs@agent-practice-docs-local"
    )


def test_install_script_fails_when_claude_registration_missing_after_install(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "claude.log"
    fake_host_cli_with_plugin_list(bin_dir / "claude", log_path, "No plugins installed.\n")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "claude"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "Claude registration verification failed" in result.stderr


def test_install_script_verifies_claude_registration_after_install(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "claude.log"
    fake_host_cli_with_plugin_list(
        bin_dir / "claude", log_path, CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="local")
    )
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "claude"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "Verified Claude registration" in result.stdout


def test_install_script_bridge_installs_forwarding_agent_practice_docs_shim(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim_dir = tmp_path / "shim-bin"
    codex_log = tmp_path / "codex.log"
    claude_log = tmp_path / "claude.log"
    wrapper_log = tmp_path / "wrapper.log"
    fake_host_cli_with_plugin_list(
        bin_dir / "codex", codex_log, CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    fake_host_cli_with_plugin_list(
        bin_dir / "claude", claude_log, CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    bridge = tmp_path / "custom bridge"
    fake_bridge_wrapper(bridge, wrapper_log)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(shim_dir),
        "AGENT_PRACTICE_DOCS_BRIDGE_COMMAND": str(bridge),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "both"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    shim = shim_dir / "agent-practice-docs"
    assert shim.exists()
    assert shim.stat().st_mode & stat.S_IXUSR
    assert "agent-practice-docs bridge shim" in shim.read_text(encoding="utf-8")

    # The shim forwards bare `agent-practice-docs <args>` to `agent-practice-docs-host-bridge cli <args>`.
    subprocess.run(
        [str(shim), "status", "--json"],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        check=True,
        capture_output=True,
        text=True,
    )
    assert "cli status --json" in wrapper_log.read_text(encoding="utf-8")


def test_install_script_bridge_fails_without_host_bridge_wrapper(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_host_cli_with_plugin_list(
        bin_dir / "codex", tmp_path / "codex.log", CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    env = {
        **os.environ,
        "PATH": minimal_shell_path(tmp_path, bin_dir),
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(tmp_path / "shim-bin"),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "agent-practice-docs-host-bridge" in result.stderr
    assert not (tmp_path / "shim-bin" / "agent-practice-docs").exists()


def test_install_script_bridge_keeps_foreign_agent_practice_docs_binary(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim_dir = tmp_path / "shim-bin"
    shim_dir.mkdir()
    foreign = shim_dir / "agent-practice-docs"
    foreign.write_text("#!/usr/bin/env sh\necho real agent-practice-docs\n", encoding="utf-8")
    foreign.chmod(0o755)
    fake_host_cli_with_plugin_list(
        bin_dir / "codex", tmp_path / "codex.log", CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    fake_bridge_wrapper(bin_dir / "agent-practice-docs-host-bridge", tmp_path / "wrapper.log")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(shim_dir),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (
        foreign.read_text(encoding="utf-8") == "#!/usr/bin/env sh\necho real agent-practice-docs\n"
    )
    assert "not the bridge shim" in result.stderr
