"""The installer stops the running embedding daemon before it replaces the CLI under it."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from tests.project.install_support import ROOT, minimal_shell_path

if TYPE_CHECKING:
    from pathlib import Path

_STOP_NOTICE = "stopping the embedding daemon before reinstalling"


def _fake_command(path: Path, log: Path, exit_code: int, *, output: str = "") -> None:
    run = (
        'if [ "${1:-}" = run ]; then shift 5; exec python3 "$@"; fi\n' if path.name == "uv" else ""
    )
    path.write_text(
        f"#!/usr/bin/env sh\n{run}printf '%s %s\\n' {path.name!r} \"$*\" >> {str(log)!r}\n"
        f"printf '%s\\n' {output!r}\nexit {exit_code}\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _install(
    tmp_path: Path, *args: str, cli_exit: int | None
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run install.sh with a fake ``uv`` and, unless *cli_exit* is None, a fake installed CLI."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    log.touch()
    _fake_command(bin_dir / "uv", log, 0, output=str(tmp_path / "installed-bin"))
    if cli_exit is not None:
        _fake_command(bin_dir / "agent-practice-docs", log, cli_exit)
    result = subprocess.run(
        [str(ROOT / "install.sh"), *args, "--host", "none"],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": minimal_shell_path(tmp_path, bin_dir, extra_commands=("python3",)),
        },
        check=False,
        capture_output=True,
        text=True,
    )
    return result, log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("cli_exit", [0, 1])
def test_install_stops_the_daemon_first_and_ignores_a_failed_stop(
    tmp_path: Path, cli_exit: int
) -> None:
    """A connect-only client or a machine with no daemon fails the stop; the install goes on."""
    result, calls = _install(tmp_path, "local", cli_exit=cli_exit)

    assert result.returncode == 0, result.stderr
    assert calls[0] == "agent-practice-docs embed-daemon stop"
    assert calls[1] == "uv tool dir --bin"
    assert (tmp_path / "installed-bin" / "agent-practice-docs").is_symlink()
    assert result.stderr.count(_STOP_NOTICE) == 1


def test_install_without_an_installed_cli_skips_the_stop(tmp_path: Path) -> None:
    result, calls = _install(tmp_path, "local", cli_exit=None)

    assert result.returncode == 0, result.stderr
    assert [call.split()[0] for call in calls] == ["uv"]
    assert _STOP_NOTICE not in result.stderr


@pytest.mark.parametrize("mode", [("local",), ("repo", "--skip-ref-check")])
def test_dry_run_prints_the_stop_before_the_install(tmp_path: Path, mode: tuple[str, ...]) -> None:
    result, calls = _install(tmp_path, *mode, "--dry-run", cli_exit=0)

    assert result.returncode == 0, result.stderr
    assert calls == []
    stop = result.stdout.index("+ agent-practice-docs embed-daemon stop")
    install = "scripts.local_entry install" if mode[0] == "local" else "uv tool install"
    assert stop < result.stdout.index(install)


def test_client_dry_run_prints_the_stop_before_the_install(tmp_path: Path) -> None:
    wheels = tmp_path / "wheels"
    args = ("client", "--dry-run", "--wheel-dir", str(wheels), "--wheel-version", "0.14.0")
    result, _calls = _install(tmp_path, *args, cli_exit=0)

    assert result.returncode == 0, result.stderr
    stop = result.stdout.index("+ agent-practice-docs embed-daemon stop")
    assert stop < result.stdout.index("uv tool install --force --reinstall")


def test_client_install_with_a_missing_wheel_leaves_the_daemon_running(tmp_path: Path) -> None:
    args = ("client", "--wheel-dir", str(tmp_path / "none"), "--wheel-version", "0.14.0")
    result, calls = _install(tmp_path, *args, cli_exit=0)

    assert result.returncode == 1
    assert calls == []
