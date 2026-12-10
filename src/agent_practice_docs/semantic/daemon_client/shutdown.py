"""Stop the daemon and manage the recorded daemon process during shutdown."""

from __future__ import annotations

import contextlib
import os
import signal
import time
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import daemon_files
from agent_practice_docs.semantic.daemon_client import client, versions
from agent_practice_docs.semantic.settings import load_semantic_settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_files import JsonObject


def stop_daemon(
    path: Path | None = None,
    *,
    timeout_sec: float,
    daemon_status: Callable[[Path], JsonObject],
) -> JsonObject:
    target = path or daemon_files.socket_path()
    if load_semantic_settings().daemon_owned_elsewhere:
        # The settings make this client connect-only: the daemon belongs to another container or
        # sandbox, whose PID namespace this one may not share. Refuse before poking any recorded
        # pid (see kill_daemon for the os.kill hazard). A missing semantic extra is not a reason:
        # a Torch-free install may stop a daemon on its own machine.
        return {
            "ok": False,
            "stopped": False,
            "reason": "connect-only client: the shared daemon is owner-only (stop it in the owner)",
        }
    before = daemon_status(target)
    if before.get("connectable") is not True:
        return {
            "ok": False,
            "stopped": False,
            "reason": "daemon socket is not connectable",
            "status": before,
        }
    try:
        metadata = daemon_files.read_metadata(target)
    except Exception as exc:
        return {
            "ok": False,
            "stopped": False,
            "reason": f"could not read daemon metadata: {exc}",
            "status": before,
        }
    if metadata.nonce is None:
        return {
            "ok": False,
            "stopped": False,
            "reason": "daemon metadata is missing nonce",
            "status": before,
        }
    binding_error = _metadata_signal_binding_error(metadata, target)
    if binding_error is not None:
        return {
            "ok": False,
            "stopped": False,
            "reason": binding_error,
            "status": before,
        }
    try:
        outcome = client.request_once(
            target,
            {"op": "shutdown"},
            nonce=metadata.nonce,
            timeout_sec=timeout_sec,
        )
    except Exception as exc:
        return {
            "ok": False,
            "stopped": False,
            "reason": f"daemon shutdown request failed: {exc}",
            "status": before,
        }
    if not outcome.ok:
        return {
            "ok": False,
            "stopped": False,
            "reason": outcome.error or "daemon shutdown was not acknowledged",
            "result": outcome.result,
            "status": before,
        }
    try:
        ack = daemon_files.json_object(outcome.result)
    except TypeError:
        ack = None
    if ack is None or ack.get("stopping") is not True:
        return {
            "ok": False,
            "stopped": False,
            "reason": "daemon shutdown was not acknowledged",
            "result": outcome.result,
            "status": before,
        }
    return _finish_stop(target, metadata.pid, timeout_sec, outcome.result, daemon_status)


def _finish_stop(
    target: Path,
    pid: int | None,
    timeout_sec: float,
    result: object,
    daemon_status: Callable[[Path], JsonObject],
) -> JsonObject:
    socket_removed = _wait_for_path_absent(target, timeout_sec)
    pid_exited = True
    if socket_removed and pid is not None:
        pid_exited = _wait_for_pid_exit(pid, timeout_sec)
    cleanup_error: str | None = None
    if socket_removed and pid_exited:
        try:
            remove_stale_metadata_or_raise(target)
        except Exception as exc:
            cleanup_error = str(exc)
    stopped = socket_removed and pid_exited and cleanup_error is None
    response: JsonObject = {
        "ok": stopped,
        "stopped": stopped,
        "result": result,
        "status": daemon_status(target),
    }
    if cleanup_error is not None:
        response["cleanup_error"] = cleanup_error
    if not socket_removed:
        response["reason"] = "daemon socket remained after shutdown request"
    elif not pid_exited:
        response["reason"] = "daemon pid remained alive after shutdown request"
    return response


def kill_daemon(
    path: Path | None = None,
    *,
    force: bool = False,
    timeout_sec: float,
    daemon_status: Callable[[Path], JsonObject],
) -> JsonObject:
    target = path or daemon_files.socket_path()
    if load_semantic_settings().daemon_owned_elsewhere:
        # Never signal a recorded pid from a connect-only client: that pid belongs to the owner's
        # PID namespace and could name an unrelated local process here. Owner-only, refuse early.
        return {
            "ok": False,
            "killed": False,
            "reason": "connect-only client: the shared daemon is owner-only (kill it in the owner)",
        }
    before = daemon_status(target)
    try:
        metadata = daemon_files.read_metadata(target)
    except Exception as exc:
        return {
            "ok": False,
            "killed": False,
            "reason": f"could not read daemon metadata: {exc}",
            "status": before,
        }
    if metadata.nonce is None:
        return {
            "ok": False,
            "killed": False,
            "reason": "daemon metadata is missing nonce",
            "status": before,
        }
    if metadata.pid is None or metadata.command is None:
        return {
            "ok": False,
            "killed": False,
            "reason": "daemon metadata is missing pid or command",
            "status": before,
        }
    if not daemon_files.pid_is_alive(metadata.pid):
        stale_cleanup_error = _cleanup_exited_daemon(target)
        cleaned = stale_cleanup_error is None
        stale_response: JsonObject = {
            "ok": cleaned,
            "killed": False,
            "cleaned_stale": cleaned,
            "reason": "recorded daemon was already stopped",
            "status": daemon_status(target),
        }
        if stale_cleanup_error is not None:
            stale_response["cleanup_error"] = stale_cleanup_error
        return stale_response
    binding_error = _metadata_signal_binding_error(metadata, target)
    if binding_error is not None:
        return {
            "ok": False,
            "killed": False,
            "reason": binding_error,
            "status": before,
        }
    if not daemon_files.recorded_daemon_is_alive(metadata):
        return {
            "ok": False,
            "killed": False,
            "reason": "recorded daemon is not alive with the recorded command",
            "status": before,
        }
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.kill(metadata.pid, sig)
    except OSError as exc:
        return {
            "ok": False,
            "killed": False,
            "reason": f"could not signal daemon: {exc}",
            "pid": metadata.pid,
            "signal": signal.Signals(sig).name,
            "status": before,
        }
    return _wait_for_killed_daemon(target, metadata.pid, sig, timeout_sec, daemon_status)


def _wait_for_killed_daemon(
    target: Path,
    pid: int,
    sig: signal.Signals,
    timeout_sec: float,
    daemon_status: Callable[[Path], JsonObject],
) -> JsonObject:
    exited = _wait_for_pid_exit(pid, timeout_sec)
    cleanup_error = _cleanup_exited_daemon(target) if exited else None
    killed = exited and cleanup_error is None
    response: JsonObject = {
        "ok": killed,
        "killed": killed,
        "pid": pid,
        "signal": signal.Signals(sig).name,
        "status": daemon_status(target),
    }
    if not exited:
        response["reason"] = "daemon pid remained alive after signal"
    if cleanup_error is not None:
        response["cleanup_error"] = cleanup_error
    return response


def _cleanup_exited_daemon(target: Path) -> str | None:
    try:
        if daemon_files.lstat(target) is None:
            remove_stale_metadata_or_raise(target)
        else:
            daemon_files.remove_stale_socket_or_raise(target)
    except Exception as exc:
        return str(exc)
    return None


def reap_recorded_daemon(pid: int | None) -> None:
    """Best-effort reap of the recorded daemon pid only.

    Uses WNOHANG so it never blocks. Targets the specific recorded pid only — never -1 —
    so it cannot steal children that asyncio's child watcher owns in the FastMCP server.
    No-op when: pid is None or <= 0, on non-POSIX (no os.waitpid/os.WNOHANG), on a
    still-living pid (WNOHANG returns (0, 0)), or when the pid was already reaped/not
    ours (swallows ChildProcessError/OSError).
    """
    if pid is None or pid <= 0 or not hasattr(os, "waitpid") or not hasattr(os, "WNOHANG"):
        return
    with contextlib.suppress(ChildProcessError, OSError):
        os.waitpid(pid, os.WNOHANG)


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


def _metadata_signal_binding_error(metadata: daemon_files.DaemonMetadata, path: Path) -> str | None:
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
    if metadata.pid is None or not daemon_files.proc_available():
        return None
    command = daemon_files.process_command(metadata.pid)
    if command is None or not versions.command_serves_socket(command, path):
        return f"recorded daemon pid {metadata.pid} is not an embedding daemon serving {path}"
    return None


def remove_stale_metadata_or_raise(path: Path) -> None:
    metadata_state = daemon_files.metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and daemon_files.recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is missing but recorded daemon pid is still alive: {metadata.pid}"
        )
    if metadata_state.removable:
        daemon_files.unlink_removable_metadata(path)


def _wait_for_path_absent(path: Path, timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if daemon_files.lstat(path) is None:
            return True
        time.sleep(0.02)
    return daemon_files.lstat(path) is None


def _wait_for_pid_exit(pid: int, timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _pid_has_exited(pid):
            return True
        time.sleep(0.02)
    return _pid_has_exited(pid)


def _pid_has_exited(pid: int) -> bool:
    if pid <= 0:
        return True
    if hasattr(os, "waitpid") and hasattr(os, "WNOHANG"):
        try:
            waited_pid, _status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        except OSError:
            pass
        else:
            if waited_pid == pid:
                return True
    if _pid_is_zombie(pid):
        return True
    return not daemon_files.pid_is_alive(pid)


def _pid_is_zombie(pid: int) -> bool:
    stat_path = daemon_files.PROC_ROOT / str(pid) / "stat"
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
        return sum(1 for _ in (daemon_files.PROC_ROOT / str(pid) / "task").iterdir()) <= 1
    except OSError:
        return True
