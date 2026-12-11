"""The shared host-selection contract for Agent Practice Docs installs."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from tests.project.install_support import ROOT, minimal_shell_path

if TYPE_CHECKING:
    from pathlib import Path


def _dry_run(*args: str, path: str | None = None) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    if path is not None:
        environment["PATH"] = path
    return subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", *args, "--dry-run"],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )


def test_install_script_expands_all_to_every_supported_host() -> None:
    result = _dry_run("--host", "all")

    assert result.returncode == 0, result.stderr
    for host in ("claude", "codex", "grok", "agy"):
        assert f"--host {host}" in result.stdout


def test_install_script_merges_repeatable_and_csv_host_selection() -> None:
    result = _dry_run("--host", "claude,codex", "--host", "codex", "--host", "grok")

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("--host claude") == 1
    assert result.stdout.count("--host codex") == 1
    assert result.stdout.count("--host grok") == 1
    assert "--host agy" not in result.stdout


@pytest.mark.parametrize("selection", ["", ",claude", "claude,", "claude,nope", "none,codex"])
def test_install_script_rejects_invalid_or_conflicting_host_lists(selection: str) -> None:
    result = _dry_run("--host", selection)

    assert result.returncode == 2
    assert "Invalid host" in result.stderr
    assert "scripts/build_plugin.py" not in result.stdout


def test_install_script_auto_reports_no_detected_hosts(tmp_path: Path) -> None:
    result = _dry_run("--host", "auto", path=minimal_shell_path(tmp_path))

    assert result.returncode == 0, result.stderr
    assert "No host CLIs found on PATH; CLI install only." in result.stdout


def test_install_script_all_fails_before_registration_when_a_host_is_missing(
    tmp_path: Path,
) -> None:
    claude = tmp_path / "claude"
    claude.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$HOME/calls"\n', encoding="utf-8")
    claude.chmod(0o755)
    profile = tmp_path / "profile"
    profile.mkdir()
    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "all"],
        cwd=ROOT,
        env={
            **os.environ,
            "HOME": str(profile),
            "PATH": minimal_shell_path(tmp_path, tmp_path),
        },
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert "codex CLI not found on PATH" in result.stderr
    assert not (profile / "calls").exists()


def test_install_script_dry_run_leaves_the_staging_root_absent(tmp_path: Path) -> None:
    staging_root = tmp_path / "staging"
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "local",
            "--skip-cli",
            "--host",
            "agy",
            "--dry-run",
        ],
        cwd=ROOT,
        env={**os.environ, "AGENT_PRACTICE_DOCS_DIST_DIR": str(staging_root)},
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert not staging_root.exists()


def test_install_script_none_skips_all_host_registration() -> None:
    result = _dry_run("--host", "none")

    assert result.returncode == 0, result.stderr
    assert "plugin marketplace" not in result.stdout
    assert "grok plugin" not in result.stdout
    assert "agy plugin" not in result.stdout


def test_install_script_uninstall_only_plans_registration_removal() -> None:
    result = _dry_run("--host", "claude,codex,grok,agy", "--uninstall")

    assert result.returncode == 0, result.stderr
    assert "scripts/build_plugin.py" not in result.stdout
    assert "uv tool install" not in result.stdout
    assert "claude plugin" in result.stdout
    assert "codex plugin" in result.stdout
    assert "grok plugin" in result.stdout
    assert "agy plugin" in result.stdout


def test_install_script_deduplicates_uninstall_hosts() -> None:
    result = _dry_run("--host", "grok,grok", "--uninstall")

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("grok plugin list --json") == 1


def test_install_script_can_include_the_standalone_writing_docs_plugin() -> None:
    result = _dry_run("--host", "claude", "--with-writing-docs")

    assert result.returncode == 0, result.stderr
    assert "writing-docs" in result.stdout


def test_grok_registration_replaces_only_this_plugin_on_each_install(tmp_path: Path) -> None:
    target = tmp_path / "stage"
    target.mkdir()
    (target / "mcp_config.json").write_text(
        '{"mcpServers":{"agent-practice-docs":{"command":"docs","args":["mcp"]}}}',
        encoding="utf-8",
    )
    state = tmp_path / "plugins.json"
    state.write_text(
        '[{"name":"unrelated-plugin"},{"name":"agent-practice-docs"}]', encoding="utf-8"
    )
    command_log = tmp_path / "grok.log"
    grok = tmp_path / "grok"
    grok.write_text(
        "#!/bin/sh\n"
        f"state={shlex.quote(str(state))}\n"
        f"log={shlex.quote(str(command_log))}\n"
        'printf "%s\\n" "$*" >> "$log"\n'
        'if [ "$1 $2 $3" = "plugin list --json" ]; then cat "$state"; exit 0; fi\n'
        'if [ "$1 $2 $3" = "plugin uninstall agent-practice-docs" ]; then\n'
        '  printf \'%s\' \'[{"name":"unrelated-plugin"}]\' > "$state"\n'
        "  exit 0\n"
        "fi\n"
        'if [ "$1 $2" = "plugin install" ]; then\n'
        '  printf \'%s\' \'[{"name":"unrelated-plugin"},{"name":"agent-practice-docs"}]\' > "$state"\n'
        "  exit 0\n"
        "fi\n"
        'if [ "$1 $2 $3" = "mcp list --json" ]; then printf "%s" "[]"; fi\n',
        encoding="utf-8",
    )
    grok.chmod(0o755)
    environment = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    command = [
        sys.executable,
        str(ROOT / "scripts/plugin_registration.py"),
        "grok",
        "agent-practice-docs",
        "install",
        str(target),
        "agent-practice-docs-local",
    ]

    for _ in range(2):
        result = subprocess.run(
            command, env=environment, text=True, capture_output=True, check=False
        )
        assert result.returncode == 0, result.stderr

    assert json.loads(state.read_text(encoding="utf-8")) == [
        {"name": "unrelated-plugin"},
        {"name": "agent-practice-docs"},
    ]
    commands = command_log.read_text(encoding="utf-8").splitlines()
    assert commands.count("plugin uninstall agent-practice-docs --keep-data") == 2
    assert all("unrelated-plugin" not in command for command in commands)


def test_just_install_forwards_its_arguments_to_the_installer() -> None:
    justfile = (ROOT / "justfile").read_text(encoding="utf-8")

    assert "install *args:" in justfile
    assert './install.sh "$@"' in justfile
