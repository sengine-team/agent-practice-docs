"""Load the daemon's model and check that it answers."""

from __future__ import annotations

import logging
import time
from functools import partial
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_object
from agent_practice_docs.semantic import (
    daemon_files,
    daemon_names,
)
from agent_practice_docs.semantic.daemon_client import (
    client,
    control,
    daemon_state,
    recovery,
    remote_daemon,
    startup,
)
from agent_practice_docs.semantic.daemon_client.client import (
    DaemonBusyError,
    DaemonUnavailableError,
)
from agent_practice_docs.semantic.settings import (
    load_semantic_settings,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.settings_values import SemanticSettings

logger = logging.getLogger(__name__)

# Timeout for probe_embedding()'s single no-retry embed_query round trip.
PROBE_TIMEOUT_SEC = 10.0
_PROBE_TEXT = "agent-practice-docs embed daemon probe"
_STATUS_POLL_INTERVAL_SEC = 0.05


def probe_embedding(timeout_sec: float = PROBE_TIMEOUT_SEC) -> JsonObject:
    started = time.monotonic()
    error = _probe_error(timeout_sec)
    return {
        "ok": error is None,
        "duration_ms": (time.monotonic() - started) * 1000.0,
        "error": error,
    }


def _probe_error(timeout_sec: float) -> str | None:
    """Embed one short text without retrying; return why it failed, or ``None``."""
    message: JsonObject = {"op": "embed_query", "text": _PROBE_TEXT}
    settings = load_semantic_settings()
    remote = remote_daemon.active_remote(settings)
    if remote is not None:
        try:
            token = client.read_remote_token(settings)
        except (OSError, ValueError) as exc:
            return str(exc)
        try:
            return _outcome_error(
                client.request_once_remote(remote, message, token=token, timeout_sec=timeout_sec)
            )
        except client.TRANSPORT_ERRORS as exc:
            live_busy = not isinstance(
                exc, client.RemoteConnectError
            ) and client.can_connect_remote(remote)
            if live_busy or not remote_daemon.fallback_to_local_allowed(settings):
                return str(exc)
    path = daemon_names.socket_path()
    try:
        nonce = daemon_files.read_metadata(path).nonce
    except daemon_files.METADATA_ERRORS as exc:
        return f"embedding daemon metadata is unavailable: {exc}"
    try:
        return _outcome_error(
            client.request_once(path, message, nonce=nonce, timeout_sec=timeout_sec)
        )
    except client.TRANSPORT_ERRORS as exc:
        return str(exc)


def _outcome_error(outcome: client.RequestOutcome) -> str | None:
    if outcome.ok:
        return None
    if outcome.busy:
        return outcome.state or "embedding daemon is busy"
    return outcome.error or "embedding daemon returned an error"


def _poll_status_to_terminal(
    call: Callable[[str, JsonObject], object | None], timeout_sec: float
) -> JsonObject:
    deadline = time.monotonic() + timeout_sec
    last = daemon_state.unavailable_status("semantic daemon returned no status")
    kicked = False
    while True:
        try:
            result = call("status" if kicked else "ensure", {})
        except DaemonUnavailableError as exc:
            return daemon_state.unavailable_status(str(exc))
        except DaemonBusyError as exc:
            if time.monotonic() >= deadline:
                return daemon_state.unavailable_status(f"semantic daemon busy: {exc}")
        else:
            kicked = True
            if is_object(result):
                last = result
            if last.get("state") in {"ready", "error"} or time.monotonic() >= deadline:
                return last
        time.sleep(_STATUS_POLL_INTERVAL_SEC)


def ensure_ready(timeout_sec: float, *, spawn: bool | None = None) -> JsonObject:
    settings = load_semantic_settings()
    remote = settings.remote_endpoint.value
    if remote is None:
        return _ensure_local_ready(control.request, timeout_sec, settings=settings, spawn=spawn)
    if client.can_connect_remote(remote):
        remote_daemon.mark_reachable(remote)
        return _ready_status(
            lambda op, payload: remote_daemon.RemoteSession(
                settings, remote
            ).request_without_fallback(op, payload),
            timeout_sec,
        )
    remote_daemon.mark_unreachable(remote)
    if not remote_daemon.fallback_to_local_allowed(settings):
        return daemon_state.unavailable_status(
            f"remote embedding daemon at {remote.url} is unreachable"
        )
    return _ensure_local_ready(None, timeout_sec, settings=settings, spawn=spawn)


def _ensure_local_ready(
    call: Callable[[str, JsonObject], object | None] | None,
    timeout_sec: float,
    *,
    settings: SemanticSettings,
    spawn: bool | None,
) -> JsonObject:
    """Load the local daemon's model; without *call*, ask that daemon and never the remote one."""
    allow_spawn = not startup.connect_only(settings) if spawn is None else spawn
    ensure = startup.ensure_daemon if allow_spawn else startup.require_running_daemon
    target = daemon_names.socket_path()
    try:
        ensure(target)
    except DaemonUnavailableError as exc:
        return daemon_state.unavailable_status(str(exc))
    except startup.START_ERRORS as exc:
        return daemon_state.unavailable_status(f"embedding daemon could not be started: {exc}")
    if call is None:
        call = partial(recovery.request, recovery.LocalDaemon(ensure, lambda: target))
    return _ready_status(call, timeout_sec)


def _ready_status(
    call: Callable[[str, JsonObject], object | None], timeout_sec: float
) -> JsonObject:
    status = _poll_status_to_terminal(call, timeout_sec)
    warn_on_policy_mismatch(status)
    return status


def warn_on_policy_mismatch(status: JsonObject) -> None:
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
