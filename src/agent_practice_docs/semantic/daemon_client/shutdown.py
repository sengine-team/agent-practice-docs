"""Stop the daemon and manage the recorded daemon process during shutdown."""

from __future__ import annotations

import os
import signal
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_object
from agent_practice_docs.semantic import (
    daemon_files,
    daemon_names,
    daemon_ownership,
    daemon_stale,
)
from agent_practice_docs.semantic.daemon_client import client, recorded_process
from agent_practice_docs.semantic.settings import load_semantic_settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject


class _RefusedError(Exception):
    """Why a stop or kill did not go ahead, with the details that belong in the reply."""

    def __init__(self, reason: str, **details: object) -> None:
        super().__init__(reason)
        self.details = details


def _refuse_unless_ours(path: Path | None, owner_hint: str) -> None:
    settings = load_semantic_settings()
    if (
        path is None
        and settings.remote_endpoint.value is not None
        and settings.fallback.value != "local"
    ):
        raise _RefusedError("remote embedding daemon is managed by its host")
    if settings.daemon_owned_elsewhere:
        raise _RefusedError(f"connect-only client: the shared daemon is owner-only ({owner_hint})")


def _failure(flag: str, refusal: _RefusedError, **extra: object) -> JsonObject:
    return {"ok": False, flag: False, "reason": str(refusal), **refusal.details, **extra}


def stop_daemon(
    path: Path | None = None,
    *,
    timeout_sec: float,
    daemon_status: Callable[[Path], JsonObject],
) -> JsonObject:
    try:
        _refuse_unless_ours(path, "stop it in the owner")
    except _RefusedError as refusal:
        return _failure("stopped", refusal)
    target = path or daemon_names.socket_path()
    before = daemon_status(target)
    try:
        if before.get("connectable") is not True:
            raise _RefusedError("daemon socket is not connectable")
        metadata = _metadata_with_nonce(target)
        _refuse_unless_bound(metadata, target)
        result = _request_shutdown(target, metadata.nonce, timeout_sec)
    except _RefusedError as refusal:
        return _failure("stopped", refusal, status=before)
    return _finish_stop(target, metadata.pid, timeout_sec, result, daemon_status)


def _metadata_with_nonce(target: Path) -> daemon_files.DaemonMetadata:
    try:
        metadata = daemon_files.read_metadata(target)
    except daemon_files.METADATA_ERRORS as exc:
        raise _RefusedError(f"could not read daemon metadata: {exc}") from exc
    if metadata.nonce is None:
        raise _RefusedError("daemon metadata is missing nonce")
    return metadata


def _refuse_unless_bound(metadata: daemon_files.DaemonMetadata, target: Path) -> None:
    binding_error = recorded_process.metadata_signal_binding_error(metadata, target)
    if binding_error is not None:
        raise _RefusedError(binding_error)


def _request_shutdown(target: Path, nonce: str | None, timeout_sec: float) -> object:
    """Ask the daemon to stop, and return its acknowledgement."""
    try:
        outcome = client.request_once(
            target, {"op": "shutdown"}, nonce=nonce, timeout_sec=timeout_sec
        )
    except (OSError, ValueError, TypeError) as exc:
        raise _RefusedError(f"daemon shutdown request failed: {exc}") from exc
    acknowledged = is_object(outcome.result) and outcome.result.get("stopping") is True
    if not outcome.ok or not acknowledged:
        raise _RefusedError(
            outcome.error or "daemon shutdown was not acknowledged",
            result=outcome.result,
        )
    return outcome.result


def _finish_stop(
    target: Path,
    pid: int | None,
    timeout_sec: float,
    result: object,
    daemon_status: Callable[[Path], JsonObject],
) -> JsonObject:
    socket_removed = recorded_process.wait_until(
        lambda: daemon_ownership.lstat(target) is None, timeout_sec
    )
    pid_exited = not socket_removed or recorded_process.wait_for_exit(pid, timeout_sec)
    cleanup_error = (
        recorded_process.clean_up_exited_daemon(target) if socket_removed and pid_exited else None
    )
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
    try:
        _refuse_unless_ours(path, "kill it in the owner")
    except _RefusedError as refusal:
        return _failure("killed", refusal)
    target = path or daemon_names.socket_path()
    before = daemon_status(target)
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        metadata = _metadata_with_nonce(target)
        if metadata.pid is None or metadata.command is None:
            raise _RefusedError("daemon metadata is missing pid or command")
        if not daemon_stale.pid_is_alive(metadata.pid):
            return _clean_up_stopped_daemon(target, daemon_status)
        _refuse_unless_bound(metadata, target)
        if not daemon_stale.recorded_daemon_is_alive(metadata):
            raise _RefusedError("recorded daemon is not alive with the recorded command")
        _signal(metadata.pid, sig)
    except _RefusedError as refusal:
        return _failure("killed", refusal, status=before)
    return _wait_for_killed_daemon(target, metadata.pid, sig, timeout_sec, daemon_status)


def _signal(pid: int, sig: signal.Signals) -> None:
    try:
        os.kill(pid, sig)
    except OSError as exc:
        raise _RefusedError(
            f"could not signal daemon: {exc}", pid=pid, signal=signal.Signals(sig).name
        ) from exc


def _clean_up_stopped_daemon(
    target: Path, daemon_status: Callable[[Path], JsonObject]
) -> JsonObject:
    cleanup_error = recorded_process.clean_up_exited_daemon(target)
    cleaned = cleanup_error is None
    response: JsonObject = {
        "ok": cleaned,
        "killed": False,
        "cleaned_stale": cleaned,
        "reason": "recorded daemon was already stopped",
        "status": daemon_status(target),
    }
    if cleanup_error is not None:
        response["cleanup_error"] = cleanup_error
    return response


def _wait_for_killed_daemon(
    target: Path,
    pid: int,
    sig: signal.Signals,
    timeout_sec: float,
    daemon_status: Callable[[Path], JsonObject],
) -> JsonObject:
    exited = recorded_process.wait_for_exit(pid, timeout_sec)
    cleanup_error = recorded_process.clean_up_exited_daemon(target) if exited else None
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
