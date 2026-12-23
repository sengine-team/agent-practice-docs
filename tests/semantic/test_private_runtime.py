"""The suite's default daemon socket folder belongs to the test run, not to the user."""

from __future__ import annotations

import os
import signal
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from agent_practice_docs.semantic import daemon_files
from tests.semantic.private_runtime import stop_daemons_under


@pytest.mark.skipif(os.name != "posix", reason="XDG_RUNTIME_DIR and /tmp are POSIX")
def test_default_socket_folder_is_private_to_this_run() -> None:
    runtime = daemon_files.socket_dir_location().parent

    assert runtime.parent == Path("/tmp")
    assert stat.S_IMODE(runtime.stat().st_mode) == 0o700


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="needs procfs")
def test_stop_daemons_under_kills_only_daemons_below_the_folder(tmp_path: Path) -> None:
    inside, outside = (_fake_daemon(tmp_path / name / "embed.sock") for name in ("in", "out"))
    try:
        stop_daemons_under(tmp_path / "in")

        assert inside.wait(timeout=5) == -signal.SIGKILL
        assert outside.poll() is None
    finally:
        for process in (inside, outside):
            process.kill()
            process.wait(timeout=5)


def _fake_daemon(socket_path: Path) -> subprocess.Popen[bytes]:
    """Start a sleeping process whose command line looks like a daemon serving *socket_path*."""
    code = "import time; print(flush=True); time.sleep(60)"
    process = subprocess.Popen(
        [sys.executable, "-c", code, "serve", "--socket", str(socket_path)],
        stdout=subprocess.PIPE,
    )
    assert process.stdout is not None
    process.stdout.readline()
    return process
