"""Check, reap and wait for the daemon process named in the metadata file."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import (
    daemon_files,
    daemon_ownership,
    daemon_stale,
)
from agent_practice_docs.semantic.daemon_client import versions

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def reap_recorded_daemon(pid: int | None) -> None:
    """Best-effort reap of the recorded daemon pid only.

    Uses WNOHANG so it never blocks. Targets the specific recorded pid only — never -1 —
    so it cannot steal children that asyncio's child watcher owns in the FastMCP server.
    No-op when: pid is None or <= 0, on non-POSIX (no os.waitpid/os.WNOHANG), on a
    still-living pid (WNOHANG returns (0, 0)), or when the pid was already reaped/not
    ours (swallows ChildProcessError/OSError).
    """
    if pid is not None and pid > 0:
        _reap(pid)


def metadata_binding_error(metadata: daemon_files.DaemonMetadata, path: Path) -> str | None:
    """Check that metadata was written for this socket path.

    Used by the read-only callers (``daemon_status``, ``loader_status``): they only
    connect to the daemon and read its state, so they never compare ``metadata.source``
    against this process's own ``__file__``. A connect-only client resolves the
    published wheel's path while the shared daemon it talks to runs from the owner's
    project venv, so that comparison would never match by design: the lean client/bridge
    install stays torch-free and never gains the project's own ``semantic`` extra (see
    ``pyproject.toml``'s ``[project.optional-dependencies] semantic`` and the ``semantic``
    dependency group) or a GPU, and is not a safety property for a read.
    """
    if metadata.socket_path != str(path):
        return "daemon metadata does not match socket"
    return None


def metadata_signal_binding_error(metadata: daemon_files.DaemonMetadata, path: Path) -> str | None:
    """Check that metadata was written for this socket and its pid runs the daemon for it.

    Used by the destructive callers (``stop_daemon``, ``kill_daemon``). One daemon serves every
    install on the machine, so the install that started it does not matter. What matters is
    that the recorded pid, read from ``/proc/<pid>/cmdline``, is the embedding daemon serving
    this socket; a reused pid fails that. Without ``/proc`` the socket check alone applies, and
    ``stop`` still needs the nonce while ``kill`` still needs the exact recorded command line.
    """
    binding_error = metadata_binding_error(metadata, path)
    if binding_error is not None:
        return binding_error
    if metadata.pid is None or not daemon_stale.proc_available():
        return None
    command = daemon_stale.process_command(metadata.pid)
    if command is None or not versions.command_serves_socket(command, path):
        return f"recorded daemon pid {metadata.pid} is not an embedding daemon serving {path}"
    return None


def remove_stale_metadata_or_raise(path: Path) -> None:
    metadata_state = daemon_stale.metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and daemon_stale.recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is missing but recorded daemon pid is still alive: {metadata.pid}"
        )
    if metadata_state.removable:
        daemon_stale.unlink_removable_metadata(path)


def wait_until(done: Callable[[], bool], timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if done():
            return True
        time.sleep(0.02)
    return done()


def wait_for_exit(pid: int | None, timeout_sec: float) -> bool:
    return pid is None or wait_until(lambda: _pid_has_exited(pid), timeout_sec)


def _pid_has_exited(pid: int) -> bool:
    if pid <= 0 or _reap(pid) or _pid_is_zombie(pid):
        return True
    return not daemon_stale.pid_is_alive(pid)


def _reap(pid: int) -> bool:
    """Collect *pid* if it is this process's exited child; return whether it was."""
    if not (hasattr(os, "waitpid") and hasattr(os, "WNOHANG")):
        return False
    try:
        waited_pid, _status = os.waitpid(pid, os.WNOHANG)
    except OSError:
        return False
    return waited_pid == pid


def _pid_is_zombie(pid: int) -> bool:
    stat_path = daemon_stale.PROC_ROOT / str(pid) / "stat"
    try:
        raw = stat_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    close_paren = raw.rfind(")")
    if close_paren == -1:
        return False
    rest = raw[close_paren + 1 :].strip()
    if not rest:
        return False
    if rest.split(maxsplit=1)[0] != "Z":
        return False
    # A killed multithreaded process shows its leader as a zombie while its other threads are
    # still exiting and still hold its sockets open. It has exited only once the leader is alone.
    try:
        return sum(1 for _ in (daemon_stale.PROC_ROOT / str(pid) / "task").iterdir()) <= 1
    except OSError:
        return True


def clean_up_exited_daemon(target: Path) -> str | None:
    """Remove what an exited daemon left at *target*; return why it could not."""
    if daemon_ownership.lstat(target) is None:
        return clean_up_metadata(target)
    return _error_of(daemon_stale.remove_stale_socket_or_raise, target)


def clean_up_metadata(target: Path) -> str | None:
    """Remove stale metadata only; a socket at *target* may belong to a newer daemon."""
    return _error_of(remove_stale_metadata_or_raise, target)


def _error_of(clean_up: Callable[[Path], None], target: Path) -> str | None:
    try:
        clean_up(target)
    except (OSError, RuntimeError) as exc:
        return str(exc)
    return None
