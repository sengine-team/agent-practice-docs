"""Report the embedding daemon's process and loader state."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_object
from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_files,
    daemon_names,
    daemon_ownership,
    daemon_stale,
)
from agent_practice_docs.semantic.daemon_client import (
    client,
    recorded_process,
    remote_daemon,
    startup,
)
from agent_practice_docs.semantic.settings import (
    load_semantic_settings,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject


def unavailable_status(reason: str) -> JsonObject:
    return {
        "state": "unavailable",
        "available": False,
        "resident": False,
        "device_policy": daemon_names.device_policy(),
        "degraded_reason": None,
        "device": None,
        "error": reason,
    }


def _apply_remote_daemon_status(status: JsonObject) -> None:
    settings = load_semantic_settings()
    if (remote := settings.remote_endpoint.value) is None:
        return
    remote_ok = client.can_connect_remote(remote)
    status.update(
        {"endpoint": remote.url, "remote_reachable": remote_ok, "fallback": settings.fallback.value}
    )
    if remote_ok:
        status["connectable"] = status["running"] = True


def daemon_status(path: Path | None = None) -> JsonObject:
    target = path or daemon_names.socket_path(create_dir=False)
    metadata_path = daemon_names.metadata_file_path(target)
    socket_stat = daemon_ownership.lstat(target)
    metadata_stat = daemon_ownership.lstat(metadata_path)
    connectable = daemon_connect.can_connect(target) if socket_stat is not None else False
    status: JsonObject = {
        "socket": str(target),
        "metadata": str(metadata_path),
        "socket_exists": socket_stat is not None,
        "connectable": connectable,
        "metadata_exists": metadata_stat is not None,
        "pid": None,
        "pid_alive": False,
        "command_matches": None,
        "has_nonce": False,
        "running": connectable,
    }
    if path is None:
        _apply_remote_daemon_status(status)
    try:
        metadata = daemon_files.read_metadata(target)
    except daemon_files.METADATA_ERRORS as exc:
        status["metadata_error"] = str(exc)
        return status
    status["has_nonce"] = metadata.nonce is not None
    status["pid"] = metadata.pid
    binding_error = (
        recorded_process.metadata_binding_error(metadata, target)
        if metadata_stat is not None
        else None
    )
    if binding_error is not None:
        status["metadata_binding_error"] = binding_error
    if startup.connect_only():
        # Connect-only clients may not share the owner's PID namespace: never probe /proc or reap.
        status["pid_alive"] = None
        return status
    recorded_process.reap_recorded_daemon(metadata.pid)
    if metadata.pid is None:
        return status
    pid_alive = daemon_stale.pid_is_alive(metadata.pid)
    status["pid_alive"] = pid_alive
    if metadata.command is not None:
        actual_command = daemon_stale.process_command(metadata.pid)
        command_matches = actual_command == metadata.command
        status["command_matches"] = command_matches
        if binding_error is None:
            status["running"] = bool(status["connectable"]) or (pid_alive and command_matches)
    return status


def _remote_loader_status() -> JsonObject | None:
    settings = load_semantic_settings()
    remote = settings.remote_endpoint.value
    if remote is None:
        return None
    try:
        outcome = client.request_once_remote(
            remote, {"op": "status"}, token=client.read_remote_token(settings)
        )
    except (OSError, TypeError, UnicodeError, ValueError) as exc:
        if remote_daemon.fallback_to_local_allowed(settings):
            return None
        return unavailable_status(f"remote embedding daemon status is unavailable: {exc}")
    if outcome.ok and is_object(outcome.result):
        return outcome.result
    return unavailable_status(outcome.error or "remote embedding daemon returned invalid status")


def _metadata_problem(metadata: daemon_files.DaemonMetadata, target: Path) -> str | None:
    binding_error = recorded_process.metadata_binding_error(metadata, target)
    if binding_error is None and metadata.nonce is None:
        return "embedding daemon metadata has no nonce"
    return binding_error


def loader_status(path: Path | None = None, *, tighten_mode: bool = True) -> JsonObject:
    """Read the existing daemon's loader state without spawning or loading the model."""
    if path is None:
        remote_status = _remote_loader_status()
        if remote_status is not None:
            return remote_status
    try:
        target = path or daemon_names.socket_path()
        if not daemon_connect.can_connect(target, tighten_mode=tighten_mode):
            return unavailable_status("embedding daemon socket is not connectable")
        metadata = daemon_files.read_metadata(target)
        if (problem := _metadata_problem(metadata, target)) is not None:
            return unavailable_status(problem)
        outcome = client.request_once(target, {"op": "status"}, nonce=metadata.nonce)
    except (OSError, TypeError, UnicodeError, ValueError) as exc:
        return unavailable_status(f"embedding daemon status is unavailable: {exc}")
    if not outcome.ok or not is_object(outcome.result):
        return unavailable_status(outcome.error or "embedding daemon returned invalid status")
    return outcome.result
