"""Client-side lifecycle control for the embedding daemon."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import logging
import os
import secrets
import subprocess
import time
from functools import partial
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_files,
    daemon_names,
    daemon_ownership,
    daemon_stale,
)
from agent_practice_docs.semantic.daemon_client import client, shutdown, versions
from agent_practice_docs.semantic.daemon_client.client import (
    DaemonBusyError,
    DaemonUnavailableError,
)
from agent_practice_docs.semantic.settings import (
    load_search_settings,
    load_semantic_settings,
    settings_file_label,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.provider import DaemonConfiguration
    from agent_practice_docs.semantic.settings import RemoteEndpoint, SemanticSettings

logger = logging.getLogger(__name__)

STARTUP_TIMEOUT_SEC = 30.0
DAEMON_CONTROL_TIMEOUT_SEC = 2.0
# Timeout for probe_embedding()'s single no-retry embed_query round trip.
PROBE_TIMEOUT_SEC = 10.0

_REMOTE_COOLDOWN_UNTIL: dict[str, float] = {}


def clear_remote_cooldown() -> None:
    _REMOTE_COOLDOWN_UNTIL.clear()


def _fallback_to_local_allowed(settings: SemanticSettings) -> bool:
    return settings.fallback.value == "local" and daemon_connect.daemon_ipc_supported()


def _active_remote(settings: SemanticSettings) -> RemoteEndpoint | None:
    remote = settings.remote_endpoint.value
    if remote is None or (
        time.monotonic() < _REMOTE_COOLDOWN_UNTIL.get(remote.url, 0.0)
        and _fallback_to_local_allowed(settings)
    ):
        return None
    return remote


def _mark_remote_unreachable(endpoint: RemoteEndpoint) -> None:
    cooldown = client.remote_cooldown_sec()
    if cooldown > 0:
        _REMOTE_COOLDOWN_UNTIL[endpoint.url] = time.monotonic() + cooldown


def _handle_remote_error(
    settings: SemanticSettings, remote: RemoteEndpoint, exc: Exception
) -> None:
    search_budget.check()
    if not isinstance(exc, client.RemoteConnectError) and client.can_connect_remote(remote):
        raise DaemonBusyError(
            f"remote embedding daemon at {remote.url} is not responding: {exc}"
        ) from exc
    _mark_remote_unreachable(remote)
    if _fallback_to_local_allowed(settings):
        logger.warning(
            "embed daemon: remote %s unreachable (%s); falling back to local daemon",
            remote.url,
            exc,
        )
        return
    raise DaemonUnavailableError(
        f"remote embedding daemon at {remote.url} is unreachable: {exc}"
    ) from exc


def _ensure_remote_daemon() -> bool:
    """Return True when a reachable remote daemon satisfies ``ensure_daemon``."""
    settings = load_semantic_settings()
    remote = settings.remote_endpoint.value
    if remote is None:
        return False
    if client.can_connect_remote(remote):
        _REMOTE_COOLDOWN_UNTIL.pop(remote.url, None)
        return True
    _mark_remote_unreachable(remote)
    if not _fallback_to_local_allowed(settings):
        raise DaemonUnavailableError(
            f"no remote embedding daemon at {remote.url}; start it or set "
            f'fallback = "local" in {settings_file_label(settings)}'
        )
    logger.warning("embed daemon: remote %s unreachable; falling back to local daemon", remote.url)
    return False


def semantic_extra_installed() -> bool:
    """Whether this install has the model dependencies, checked without importing them."""
    return all(
        importlib.util.find_spec(name) is not None for name in ("torch", "sentence_transformers")
    )


def connect_only(settings: SemanticSettings | None = None) -> bool:
    """True when this client must never spawn a local daemon."""
    resolved = load_semantic_settings() if settings is None else settings
    return resolved.daemon_owned_elsewhere or not semantic_extra_installed()


def _missing_daemon_message(target: Path) -> str:
    settings = load_semantic_settings()
    sf = settings_file_label(settings)
    prefix = f"no shared embedding daemon at {target}; "
    if settings.endpoint.value is not None:
        return f'{prefix}this endpoint is set in {sf}, so only its owner can start it. Start that daemon, or set mode = "lexical" in {sf}'
    if settings.start.value == "never":
        if (var := settings.start.variable) is not None:
            return f'{prefix}this client only connects ({var}=1). Start the daemon\'s owner, or unset {var}, or set mode = "lexical" in {sf}'
        return f'{prefix}this client only connects (start = "never"). Start the daemon\'s owner, or set start = "auto" or mode = "lexical" in {sf}'
    return f'{prefix}start one with agent-practice-docs embed-daemon up from an install with the semantic extra, or set mode = "lexical" in {sf}'


def _connect_wait_sec() -> float:
    return client.float_env("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", 0.0)


def _ensure_connect_only(target: Path) -> None:
    """Wait for the shared socket without spawning or mutating owner state."""
    search_budget.check()
    tighten = load_semantic_settings().endpoint.value is None
    if daemon_connect.can_connect(target, tighten_mode=tighten):
        return
    if (wait := _connect_wait_sec()) > 0:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if daemon_connect.can_connect(target, tighten_mode=tighten):
                return
            search_budget.sleep(0.05)
        if daemon_connect.can_connect(target, tighten_mode=tighten):
            return
    raise DaemonUnavailableError(_missing_daemon_message(target))


def ensure_daemon(
    path: Path | None = None, *, configuration: DaemonConfiguration | None = None
) -> None:
    search_budget.check()
    if path is None and configuration is None and _ensure_remote_daemon():
        return
    active_configuration = configuration or daemon_names.default_configuration()
    target = path or daemon_names.socket_path_for_configuration(active_configuration)
    if connect_only():
        _ensure_connect_only(target)
        versions.warn_if_daemon_differs(target)
        return

    import fcntl

    daemon_ownership.prepare_runtime_dir(target.parent)
    if daemon_connect.can_connect(target):
        versions.warn_if_daemon_differs(target)
        return

    lock_path = target.with_suffix(".lock")
    with daemon_ownership.open_private_lock(lock_path) as lock_file:
        if search_budget.current_budget() is None:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        else:
            while True:
                search_budget.check()
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    search_budget.sleep(0.02)
        try:
            if daemon_connect.can_connect(target):
                versions.warn_if_daemon_differs(target)
                return
            # Capture the recorded pid before stale cleanup may remove the metadata file.
            _pid_to_reap: int | None = None
            with contextlib.suppress(Exception):
                _pid_to_reap = daemon_files.read_metadata(target).pid
            if daemon_ownership.lstat(target) is None:
                shutdown.remove_stale_metadata_or_raise(target)
            daemon_stale.remove_stale_socket_or_raise(target)
            # Reap any zombie left by the previous daemon before spawning a replacement.
            shutdown.reap_recorded_daemon(_pid_to_reap)
            nonce = secrets.token_urlsafe(32)
            env = dict(os.environ)
            env["AGENT_PRACTICE_DOCS_EMBED_DAEMON"] = "1"
            env["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = "inproc"
            command = active_configuration.command_for(target, daemon_names.idle_ttl_sec(), nonce)
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            daemon_files.write_metadata(
                target,
                nonce=nonce,
                pid=getattr(process, "pid", None),
                command=command,
            )
            _wait_for_socket(target, STARTUP_TIMEOUT_SEC)
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _request_transport(
    *, target: Path | None = None, spawn: bool = True
) -> client.RequestTransport:
    return client.RequestTransport(
        socket_path=daemon_names.socket_path if target is None else (lambda: target),
        ensure_daemon=ensure_daemon if spawn else _ensure_connect_only,
        read_nonce=lambda path: daemon_files.read_metadata(path).nonce,
        can_connect=daemon_connect.can_connect,
        timeout_sec=client.client_timeout_sec,
        deadline_sec=client.client_deadline_sec,
        send_frame=client.send_embed_frame,
        document_batches=client.document_request_batches,
    )


def _send_remote(
    remote: RemoteEndpoint,
    token: str | None,
    op: str,
    payload: JsonObject,
    *,
    started: float,
    deadline_sec: float,
) -> object | None:
    message: JsonObject = {"op": op, **payload}
    return client.send_remote_frame(
        remote,
        message,
        token=token,
        timeout_sec=client.client_timeout_sec(op, message, nonce=token),
        deadline_sec=deadline_sec,
        started=started,
    )


def _read_remote_token_or_unavailable(settings: SemanticSettings) -> str | None:
    try:
        return client.read_remote_token(settings)
    except (OSError, ValueError) as exc:
        raise DaemonUnavailableError(f"remote embedding daemon token unavailable: {exc}") from exc


_REMOTE_PASSTHROUGH_ERRORS = (
    search_budget.SearchDeadlineExceeded,
    DaemonBusyError,
    client.DaemonRequestTooLargeError,
)
_FALLBACK_SENTINEL = object()


def _call_remote(
    settings: SemanticSettings,
    remote: RemoteEndpoint,
    op: str,
    payload: JsonObject,
    *,
    allow_fallback: bool,
) -> object:
    token = _read_remote_token_or_unavailable(settings)
    try:
        result = _send_remote(
            remote,
            token,
            op,
            payload,
            started=time.monotonic(),
            deadline_sec=client.client_deadline_sec(op),
        )
        _REMOTE_COOLDOWN_UNTIL.pop(remote.url, None)
        return result
    except _REMOTE_PASSTHROUGH_ERRORS:
        raise
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        if not allow_fallback:
            raise DaemonUnavailableError(
                f"remote embedding daemon at {remote.url} is unreachable: {exc}"
            ) from exc
        _handle_remote_error(settings, remote, exc)
        return _FALLBACK_SENTINEL


def request(op: str, payload: JsonObject) -> object | None:
    settings = load_semantic_settings()
    remote = _active_remote(settings)
    if remote is not None:
        result = _call_remote(settings, remote, op, payload, allow_fallback=True)
        if result is not _FALLBACK_SENTINEL:
            return result
    return client.request(_request_transport(), op, payload)


def request_document_embeddings(texts: Sequence[str]) -> list[object] | None:
    pending = list(texts)
    if not pending:
        return []
    settings = load_semantic_settings()
    remote = _active_remote(settings)
    if remote is not None:
        token = _read_remote_token_or_unavailable(settings)
        batches = client.document_request_batches(pending, nonce=token)
        completed: list[object] = []
        consumed = 0
        try:
            deadline_sec, started = client.client_deadline_sec("embed_documents"), time.monotonic()
            for batch in batches:
                search_budget.check()
                result = _send_remote(
                    remote,
                    token,
                    "embed_documents",
                    {"texts": batch},
                    started=started,
                    deadline_sec=deadline_sec,
                )
                if not isinstance(result, list) or len(cast("list[object]", result)) != len(batch):
                    return None
                completed.extend(cast("list[object]", result))
                consumed += len(batch)
            _REMOTE_COOLDOWN_UNTIL.pop(remote.url, None)
            return completed
        except _REMOTE_PASSTHROUGH_ERRORS:
            raise
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            _handle_remote_error(settings, remote, exc)
            rest = client.request_document_embeddings(_request_transport(), pending[consumed:])
            return None if rest is None else [*completed, *rest]
    return client.request_document_embeddings(_request_transport(), pending)


_PROBE_TEXT = "agent-practice-docs embed daemon probe"


def _probe_result(started: float, *, ok: bool, error: str | None) -> JsonObject:
    return {"ok": ok, "duration_ms": (time.monotonic() - started) * 1000.0, "error": error}


def _probe_outcome_result(outcome: client.RequestOutcome, started: float) -> JsonObject:
    if outcome.ok:
        return _probe_result(started, ok=True, error=None)
    err = (
        (outcome.state or "embedding daemon is busy")
        if outcome.busy
        else (outcome.error or "embedding daemon returned an error")
    )
    return _probe_result(started, ok=False, error=err)


def probe_embedding(timeout_sec: float = PROBE_TIMEOUT_SEC) -> JsonObject:
    started = time.monotonic()
    message: JsonObject = {"op": "embed_query", "text": _PROBE_TEXT}
    settings = load_semantic_settings()
    remote = _active_remote(settings)
    if remote is not None:
        try:
            token = client.read_remote_token(settings)
        except (OSError, ValueError) as exc:
            return _probe_result(started, ok=False, error=str(exc))
        try:
            return _probe_outcome_result(
                client.request_once_remote(remote, message, token=token, timeout_sec=timeout_sec),
                started,
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            live_busy = not isinstance(
                exc, client.RemoteConnectError
            ) and client.can_connect_remote(remote)
            if live_busy or not _fallback_to_local_allowed(settings):
                return _probe_result(started, ok=False, error=str(exc))
    path = daemon_names.socket_path()
    try:
        nonce = daemon_files.read_metadata(path).nonce
    except Exception as exc:
        return _probe_result(
            started, ok=False, error=f"embedding daemon metadata is unavailable: {exc}"
        )
    try:
        return _probe_outcome_result(
            client.request_once(path, message, nonce=nonce, timeout_sec=timeout_sec), started
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return _probe_result(started, ok=False, error=str(exc))


_STATUS_POLL_INTERVAL_SEC = 0.05


def _unavailable_status(reason: str) -> JsonObject:
    return {
        "state": "unavailable",
        "available": False,
        "resident": False,
        "device_policy": daemon_names.device_policy(),
        "degraded_reason": None,
        "device": None,
        "error": reason,
    }


def _poll_status_to_terminal(
    target: Path,
    timeout_sec: float,
    *,
    requester: Callable[[str, JsonObject], object | None] | None = None,
) -> JsonObject:
    call = requester or request
    deadline = time.monotonic() + timeout_sec
    last: JsonObject = _unavailable_status("semantic daemon returned no status")
    kicked = False
    while True:
        try:
            result = call("status" if kicked else "ensure", {})
        except DaemonUnavailableError as exc:
            return _unavailable_status(str(exc))
        except DaemonBusyError as exc:
            if time.monotonic() < deadline:
                time.sleep(_STATUS_POLL_INTERVAL_SEC)
                continue
            return _unavailable_status(f"semantic daemon busy: {exc}")
        kicked = True
        if isinstance(result, dict):
            status = cast("JsonObject", result)
            if status.get("state") in {"ready", "error"}:
                return status
            last = status
        if time.monotonic() >= deadline:
            return last
        time.sleep(_STATUS_POLL_INTERVAL_SEC)


def ensure_ready(timeout_sec: float, *, spawn: bool | None = None) -> JsonObject:
    settings = load_semantic_settings()
    remote = settings.remote_endpoint.value
    if remote is not None:
        if client.can_connect_remote(remote):
            _REMOTE_COOLDOWN_UNTIL.pop(remote.url, None)
            status = _poll_status_to_terminal(
                daemon_names.socket_path(create_dir=False),
                timeout_sec,
                requester=partial(_call_remote, settings, remote, allow_fallback=False),
            )
            _warn_on_policy_mismatch(status)
            return status
        _mark_remote_unreachable(remote)
        if not _fallback_to_local_allowed(settings):
            return _unavailable_status(f"remote embedding daemon at {remote.url} is unreachable")
    allow_spawn = not connect_only(settings) if spawn is None else spawn
    target = daemon_names.socket_path()
    try:
        ensure_daemon(target) if allow_spawn else _ensure_connect_only(target)
    except DaemonUnavailableError as exc:
        return _unavailable_status(str(exc))
    except Exception as exc:
        return _unavailable_status(f"embedding daemon could not be started: {exc}")
    transport = _request_transport(target=target, spawn=allow_spawn)
    requester = None if remote is None else partial(client.request, transport)
    status = _poll_status_to_terminal(target, timeout_sec, requester=requester)
    _warn_on_policy_mismatch(status)
    return status


def _warn_on_policy_mismatch(status: JsonObject) -> None:
    if status.get("state") not in {"ready", "loading"}:
        return
    _warn_on_unload_mismatch(status)
    daemon_policy = status.get("device_policy")
    requested = daemon_names.device_policy()
    if isinstance(daemon_policy, str) and daemon_policy != requested:
        logger.warning(
            "embed daemon device policy %r differs from this client's requested %r; "
            "using the shared daemon as-is (set AGENT_PRACTICE_DOCS_EMBED_DEVICE to match, or clear "
            "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID to isolate)",
            daemon_policy,
            requested,
        )


def _warn_on_unload_mismatch(status: JsonObject) -> None:
    """Warn when the daemon unloads its model on a different budget than this client resolves."""
    daemon_idle = status.get("model_idle_sec")
    if isinstance(daemon_idle, bool) or not isinstance(daemon_idle, int | float):
        return
    requested = load_semantic_settings().unload_after_sec.value
    if float(daemon_idle) != requested:
        logger.warning(
            "embed daemon unloads its model after %gs, but this client's unload_after resolves to "
            "%gs; the running daemon keeps its own value until it restarts",
            float(daemon_idle),
            requested,
        )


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
    except Exception as exc:
        status["metadata_error"] = str(exc)
        return status
    status["has_nonce"] = metadata.nonce is not None
    status["pid"] = metadata.pid
    binding_error = (
        shutdown.metadata_binding_error(metadata, target) if metadata_stat is not None else None
    )
    if binding_error is not None:
        status["metadata_binding_error"] = binding_error
    if connect_only():
        # Connect-only clients may not share the owner's PID namespace: never probe /proc or reap.
        status["pid_alive"] = None
        return status
    shutdown.reap_recorded_daemon(metadata.pid)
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
        if _fallback_to_local_allowed(settings):
            return None
        return _unavailable_status(f"remote embedding daemon status is unavailable: {exc}")
    if outcome.ok and isinstance(outcome.result, dict):
        return cast("JsonObject", outcome.result)
    return _unavailable_status(outcome.error or "remote embedding daemon returned invalid status")


def loader_status(path: Path | None = None, *, tighten_mode: bool = True) -> JsonObject:
    """Read the existing daemon's loader state without spawning or loading the model."""
    if path is None:
        remote_status = _remote_loader_status()
        if remote_status is not None:
            return remote_status
    try:
        target = path or daemon_names.socket_path()
        if not daemon_connect.can_connect(target, tighten_mode=tighten_mode):
            return _unavailable_status("embedding daemon socket is not connectable")
        metadata = daemon_files.read_metadata(target)
        binding_error = shutdown.metadata_binding_error(metadata, target)
        if binding_error is not None:
            return _unavailable_status(binding_error)
        if metadata.nonce is None:
            return _unavailable_status("embedding daemon metadata has no nonce")
        outcome = client.request_once(target, {"op": "status"}, nonce=metadata.nonce)
    except (OSError, TypeError, UnicodeError, ValueError) as exc:
        return _unavailable_status(f"embedding daemon status is unavailable: {exc}")
    if not outcome.ok:
        reason = outcome.error or "embedding daemon returned invalid status"
        return _unavailable_status(reason)
    if not isinstance(outcome.result, dict):
        return _unavailable_status("embedding daemon returned invalid status")
    return cast("JsonObject", outcome.result)


def stop_daemon(
    path: Path | None = None, *, timeout_sec: float = DAEMON_CONTROL_TIMEOUT_SEC
) -> JsonObject:
    return shutdown.stop_daemon(path, timeout_sec=timeout_sec, daemon_status=daemon_status)


def kill_daemon(
    path: Path | None = None,
    *,
    force: bool = False,
    timeout_sec: float = DAEMON_CONTROL_TIMEOUT_SEC,
) -> JsonObject:
    return shutdown.kill_daemon(
        path, force=force, timeout_sec=timeout_sec, daemon_status=daemon_status
    )


def reap_recorded_daemon_if_any() -> None:
    """Best-effort reap of an idle-exited local daemon zombie; no-op for connect-only clients."""
    if connect_only(load_search_settings()):
        return
    try:
        pid = daemon_files.read_metadata(daemon_names.socket_path()).pid
    except Exception:
        return
    shutdown.reap_recorded_daemon(pid)


def _wait_for_socket(path: Path, timeout_sec: float) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if daemon_connect.can_connect(path):
            return
        search_budget.sleep(0.05)
    raise RuntimeError(f"embedding daemon did not start: {path}")
