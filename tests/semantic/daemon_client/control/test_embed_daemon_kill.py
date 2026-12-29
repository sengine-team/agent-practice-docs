"""Embed daemon control: kill_daemon, the reaper and reaping a recorded daemon."""

from __future__ import annotations

import contextlib

# pyright: reportPrivateUsage=false
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agent_practice_docs.semantic import daemon_files, daemon_names, daemon_stale
from agent_practice_docs.semantic.daemon_client import (
    control,
    daemon_state,
    recorded_process,
)
from agent_practice_docs.semantic.embedding import server as daemon


def _always_pid_alive(_pid: int) -> bool:
    return True


def _daemon_command(_pid: int) -> list[str]:
    return ["daemon"]


def _serving_command(path: Path) -> list[str]:
    """A command line that, read from /proc, names a daemon serving *path*."""
    return [
        "/usr/bin/python3",
        "-m",
        "agent_practice_docs.semantic.daemon",
        "serve",
        "--socket",
        str(path),
    ]


def _sleeper_serving(path: Path) -> list[str]:
    """A harmless real process whose argv carries the daemon markers for *path*."""
    return [
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        "agent_practice_docs.semantic.daemon",
        "serve",
        "--socket",
        str(path),
    ]


def test_kill_daemon_signals_only_matching_recorded_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "kill.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    command = _serving_command(path)
    daemon_files.write_metadata(path, nonce="secret", pid=4242, command=command)
    killed: list[tuple[int, int]] = []

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return not killed

    def fake_process_command(pid: int) -> list[str] | None:
        assert pid == 4242
        return command

    def fake_kill(pid: int, sig: int) -> None:
        killed.append((pid, sig))

    monkeypatch.setattr(daemon_stale, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(daemon_stale, "process_command", fake_process_command)
    monkeypatch.setattr(daemon.os, "kill", fake_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["killed"] is True
    assert result["pid"] == 4242
    assert result["signal"] == "SIGKILL"
    assert killed == [(4242, signal.SIGKILL)]
    assert not metadata_path.exists()


def test_kill_daemon_treats_non_child_zombie_as_exited(tmp_path: Path) -> None:
    path = tmp_path / "non-child-zombie.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    pid_file = tmp_path / "child.pid"
    parent_code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)',"
        " 'agent_practice_docs.semantic.daemon', 'serve', '--socket', sys.argv[2]])\n"
        "open(sys.argv[1], 'w', encoding='utf-8').write(str(child.pid))\n"
        "time.sleep(30)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code, str(pid_file), str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    child_pid: int | None = None
    try:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and child_pid is None:
            if pid_file.exists():
                child_pid = int(pid_file.read_text(encoding="utf-8"))
                break
            time.sleep(0.01)
        assert child_pid is not None
        command: list[str] | None = None
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline and command is None:
            command = daemon_stale.process_command(child_pid)
            if command is None:
                time.sleep(0.01)
        assert command is not None
        daemon_files.write_metadata(path, nonce="secret", pid=child_pid, command=command)

        result = control.kill_daemon(path, force=True, timeout_sec=1.0)

        assert result["ok"] is True
        assert result["killed"] is True
        assert not metadata_path.exists()
    finally:
        parent.kill()
        parent.wait(timeout=1)


def test_kill_daemon_refuses_command_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mismatch.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    daemon_files.write_metadata(path, nonce="secret", pid=4242, command=["daemon"])

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return True

    def fake_process_command(pid: int) -> list[str] | None:
        assert pid == 4242
        return ["different-process"]

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal command-mismatched process")

    monkeypatch.setattr(daemon_stale, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(daemon_stale, "process_command", fake_process_command)
    monkeypatch.setattr(daemon.os, "kill", fail_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "is not an embedding daemon serving" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_refuses_a_daemon_whose_command_differs_from_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A daemon for this socket but with a different nonce in argv is a PID-reuse mismatch."""
    path = tmp_path / "reused.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    recorded = [*_serving_command(path), "--nonce", "old"]
    daemon_files.write_metadata(path, nonce="secret", pid=4242, command=recorded)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a process that differs from the record")

    monkeypatch.setattr(daemon_stale, "pid_is_alive", _always_pid_alive)

    def replaced_command(_pid: int) -> list[str]:
        return [*_serving_command(path), "--nonce", "new"]

    monkeypatch.setattr(daemon_stale, "process_command", replaced_command)
    monkeypatch.setattr(daemon.os, "kill", fail_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert "recorded daemon is not alive" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_force_cleans_dead_recorded_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "dead-record.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    daemon_files.write_metadata(path, nonce="secret", pid=4242, command=["daemon"])

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return False

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a dead recorded process")

    monkeypatch.setattr(daemon_stale, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(daemon.os, "kill", fail_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["killed"] is False
    assert result["cleaned_stale"] is True
    assert "already stopped" in str(result["reason"])
    assert not metadata_path.exists()


def test_kill_daemon_force_cleans_dead_metadata_from_old_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "dead-old-source.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": 4242,
                "protocol": daemon_names.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/old-agent-practice-docs/daemon.py",
            }
        ),
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return False

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a dead recorded process")

    monkeypatch.setattr(daemon_stale, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(daemon.os, "kill", fail_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["cleaned_stale"] is True
    assert not metadata_path.exists()


def test_kill_daemon_reaps_child_and_cleans_metadata(tmp_path: Path) -> None:
    path = tmp_path / "child-kill.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    process = subprocess.Popen(
        _sleeper_serving(path),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 1
        command: list[str] | None = None
        while time.monotonic() < deadline and command is None:
            command = daemon_stale.process_command(process.pid)
            if command is None:
                time.sleep(0.01)
        assert command is not None
        daemon_files.write_metadata(path, nonce="secret", pid=process.pid, command=command)

        result = control.kill_daemon(path, force=True, timeout_sec=1.0)

        assert result["ok"] is True
        assert result["killed"] is True
        assert not metadata_path.exists()
    finally:
        if process.poll() is None:
            process.kill()
            with contextlib.suppress(ChildProcessError):
                process.wait(timeout=1)


def test_kill_daemon_refuses_metadata_missing_nonce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "missing-nonce.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "pid": 4242,
                "protocol": daemon_names.PROTOCOL_VERSION,
                "socket": str(path),
                "source": str(Path(daemon.__file__).resolve()),
            }
        ),
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal when metadata is missing nonce")

    monkeypatch.setattr(daemon_stale, "pid_is_alive", _always_pid_alive)
    monkeypatch.setattr(daemon_stale, "process_command", _daemon_command)
    monkeypatch.setattr(daemon.os, "kill", fail_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "missing nonce" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_refuses_metadata_for_different_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "target.sock"
    other_path = tmp_path / "other.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    daemon_files.write_metadata(other_path, nonce="secret", pid=4242, command=["daemon"])
    daemon_names.metadata_file_path(other_path).replace(metadata_path)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal when metadata belongs to another socket")

    monkeypatch.setattr(daemon_stale, "pid_is_alive", _always_pid_alive)
    monkeypatch.setattr(daemon_stale, "process_command", _daemon_command)
    monkeypatch.setattr(daemon.os, "kill", fail_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "does not match socket" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_accepts_metadata_from_a_different_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kill binds to the socket and the daemon's command line, not to the starting install."""
    path = tmp_path / "source-mismatch.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    command = _serving_command(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": command,
                "nonce": "secret",
                "pid": 4242,
                "protocol": daemon_names.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-agent-practice-docs/daemon.py",
            }
        ),
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)
    killed: list[tuple[int, int]] = []

    def fake_pid_is_alive(_pid: int) -> bool:
        return not killed

    def fake_kill(pid: int, sig: int) -> None:
        killed.append((pid, sig))

    def recorded_command(_pid: int) -> list[str]:
        return command

    monkeypatch.setattr(daemon_stale, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(daemon_stale, "process_command", recorded_command)
    monkeypatch.setattr(daemon.os, "kill", fake_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True, result
    assert killed == [(4242, signal.SIGKILL)]
    assert not metadata_path.exists()


@pytest.mark.skipif(not hasattr(os, "WNOHANG"), reason="POSIX only")
def test_reaper_reaps_recorded_exited_daemon() -> None:
    """Reaping an already-exited child removes the zombie; a second waitpid raises ChildProcessError."""
    # A subprocess is a child of this process (reapable via os.waitpid) yet avoids fork() in a
    # multi-threaded test process. `-c ""` exits almost immediately, leaving a zombie until waited.
    proc = subprocess.Popen([sys.executable, "-c", ""])
    pid = proc.pid
    # Wait for the exit without collecting it, so a loaded machine cannot reach the reaper first.
    os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
    recorded_process.reap_recorded_daemon(pid)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
    # The reaper already collected the child out from under Popen; record the exit so Popen's
    # finalizer neither re-waits nor emits a spurious "still running" ResourceWarning.
    proc.returncode = 0


@pytest.mark.skipif(not hasattr(os, "WNOHANG"), reason="POSIX only")
def test_reaper_is_noop_for_living_pid() -> None:
    """Reaping a living pid is a safe no-op: it must not raise and must not kill the child."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    pid = proc.pid
    try:
        recorded_process.reap_recorded_daemon(pid)  # living child → WNOHANG returns (0, 0)
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait()  # reap for cleanup


def test_kill_daemon_refuses_in_connect_only_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """kill from a connect-only client must never os.kill a foreign-namespace pid."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(daemon_names, "socket_path", lambda: tmp_path / "shared.sock")

    def _boom(*_args: object, **_kwargs: object) -> None:
        pytest.fail("connect-only kill must not signal any pid")

    def _fail_status(_path: Path | None = None) -> dict[str, object]:
        pytest.fail("connect-only kill must not call daemon_status / poke pids")

    monkeypatch.setattr(daemon.os, "kill", _boom)
    monkeypatch.setattr(daemon_state, "daemon_status", _fail_status)

    result = control.kill_daemon()
    assert result["ok"] is False
    assert result["killed"] is False
    assert "owner-only" in str(result["reason"])


def test_reap_recorded_daemon_if_any_is_a_noop_for_a_connect_only_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The periodic health reaper must skip the recorded pid in connect-only mode.

    ``agent_practice_docs_status`` calls this on every health check. The recorded pid belongs to
    the owner's PID namespace, so waiting on that number here could reap a real child
    this process spawned, taking it from asyncio's SIGCHLD watcher. A client never has
    a daemon child to reap, so the whole call is skipped. This mirrors the guard in
    ``daemon_status``.
    """
    path = tmp_path / "reaper-connect-only.sock"
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=None)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)

    reaped: list[int | None] = []
    monkeypatch.setattr(recorded_process, "reap_recorded_daemon", reaped.append)

    control.reap_recorded_daemon_if_any()

    assert reaped == []


def test_reap_recorded_daemon_if_any_still_reaps_for_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner keeps reaping: it does share the namespace and can leave a zombie."""
    path = tmp_path / "reaper-owner.sock"
    daemon_files.write_metadata(path, nonce="secret", pid=4321, command=None)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", raising=False)
    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    reaped: list[int | None] = []
    monkeypatch.setattr(recorded_process, "reap_recorded_daemon", reaped.append)

    control.reap_recorded_daemon_if_any()

    assert reaped == [4321]
