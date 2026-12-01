"""Client-side lifecycle control for the embedding daemon.

Starts, probes, stops and reaps the shared daemon from a client process, and sends requests
to it through ``embed_client``. The daemon process itself lives in ``embed_daemon``.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import secrets
import signal
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

from agent_practice_docs import embed_client, embed_daemon_files
from agent_practice_docs.core import search_budget
from agent_practice_docs.embed_client import DaemonBusyError, DaemonUnavailableError
from agent_practice_docs.embed_daemon_files import JsonObject
from agent_practice_docs.semantic_settings import (
    SemanticSettings,
    format_duration,
    load_semantic_settings,
    settings_file_label,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.embed_provider import DaemonConfiguration

logger = logging.getLogger(__name__)

STARTUP_TIMEOUT_SEC = 30.0
DAEMON_CONTROL_TIMEOUT_SEC = 2.0
# Timeout for probe_embedding()'s single no-retry embed_query round trip.
PROBE_TIMEOUT_SEC = 10.0


def semantic_extra_installed() -> bool:
    """Whether this install has the model dependencies, checked without importing them."""
    return all(
        importlib.util.find_spec(name) is not None for name in ("torch", "sentence_transformers")
    )


def _settings_connect_only(settings: SemanticSettings) -> bool:
    """The settings forbid owning a daemon: ``start = "never"`` or an explicit endpoint."""
    return settings.start.value == "never" or settings.endpoint.value is not None


def connect_only() -> bool:
    """Client role that never spawns a daemon: connect to a shared owner or degrade honestly.

    True when ``start`` is ``never``, when the endpoint is an explicit socket that another
    container or sandbox owns, or when this install cannot load the model.
    """
    return _settings_connect_only(load_semantic_settings()) or not semantic_extra_installed()


def _missing_daemon_message(target: Path) -> str:
    """Say why this client cannot start the missing daemon, and the fix that applies."""
    settings = load_semantic_settings()
    settings_file = settings_file_label(settings)
    prefix = f"no shared embedding daemon at {target}; "
    if settings.endpoint.value is not None:
        return (
            f"{prefix}this endpoint is set in {settings_file}, so only its owner can start it. "
            f'Start that daemon, or set mode = "lexical" in {settings_file}'
        )
    if settings.start.value == "never":
        variable = settings.start.variable
        if variable is not None:
            return (
                f"{prefix}this client only connects ({variable}=1). Start the daemon's owner, "
                f'or unset {variable}, or set mode = "lexical" in {settings_file}'
            )
        return (
            f'{prefix}this client only connects (start = "never"). Start the daemon\'s owner, '
            f'or set start = "auto" or mode = "lexical" in {settings_file}'
        )
    return (
        f"{prefix}start one with agent-practice-docs embed-daemon up from an install with the "
        f'semantic extra, or set mode = "lexical" in {settings_file}'
    )


def _connect_wait_sec() -> float:
    """How long a connect-only client polls for a mid-boot owner socket; 0 = check once."""
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC")
    if raw is None:
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.0


def _ensure_connect_only(target: Path) -> None:
    """Connect-only rendezvous: wait for the shared socket, but NEVER spawn or mutate state.

    Touches nothing pid-namespace-local (no ``/proc``, no reap, no metadata write, no spawn):
    a connect-only client does not share the owner's PID namespace, so that machinery is
    meaningless and unsafe here. Raises ``DaemonUnavailableError`` when the socket never appears.
    """
    search_budget.check()
    # An explicit endpoint is another owner's socket: probe it without changing its mode.
    tighten = load_semantic_settings().endpoint.value is None

    def reachable() -> bool:
        return embed_daemon_files.can_connect(target, tighten_mode=tighten)

    if reachable():
        return
    wait = _connect_wait_sec()
    if wait > 0:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if reachable():
                return
            search_budget.sleep(0.05)
        if reachable():
            return
    raise DaemonUnavailableError(_missing_daemon_message(target))


def ensure_daemon(
    path: Path | None = None, *, configuration: DaemonConfiguration | None = None
) -> None:
    search_budget.check()
    active_configuration = configuration or embed_daemon_files.default_configuration()
    target = path or embed_daemon_files.socket_path_for_configuration(active_configuration)
    if connect_only():
        _ensure_connect_only(target)
        return

    import fcntl

    embed_daemon_files.prepare_runtime_dir(target.parent)
    if embed_daemon_files.can_connect(target):
        return

    lock_path = target.with_suffix(".lock")
    with embed_daemon_files.open_private_lock(lock_path) as lock_file:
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
            if embed_daemon_files.can_connect(target):
                return
            # Capture the recorded pid before stale cleanup may remove the metadata file.
            _pid_to_reap: int | None = None
            try:
                _pid_to_reap = embed_daemon_files.read_metadata(target).pid
            except Exception:
                pass
            if embed_daemon_files.lstat(target) is None:
                _remove_stale_metadata_or_raise(target)
            embed_daemon_files.remove_stale_socket_or_raise(target)
            # Reap any zombie left by the previous daemon before spawning a replacement.
            _reap_recorded_daemon(_pid_to_reap)
            nonce = secrets.token_urlsafe(32)
            env = dict(os.environ)
            env["AGENT_PRACTICE_DOCS_EMBED_DAEMON"] = "1"
            env["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = "inproc"
            command = active_configuration.command_for(
                target, embed_daemon_files.idle_ttl_sec(), nonce
            )
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            embed_daemon_files.write_metadata(
                target,
                nonce=nonce,
                pid=getattr(process, "pid", None),
                command=command,
            )
            _wait_for_socket(target, STARTUP_TIMEOUT_SEC)
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _request_transport() -> embed_client.RequestTransport:
    return embed_client.RequestTransport(
        socket_path=embed_daemon_files.socket_path,
        ensure_daemon=ensure_daemon,
        read_nonce=lambda path: embed_daemon_files.read_metadata(path).nonce,
        can_connect=embed_daemon_files.can_connect,
        timeout_sec=embed_client.client_timeout_sec,
        deadline_sec=embed_client.client_deadline_sec,
        send_frame=embed_client.send_embed_frame,
        document_batches=embed_client.document_request_batches,
    )


def request(op: str, payload: JsonObject) -> object | None:
    return embed_client.request(_request_transport(), op, payload)


def request_document_embeddings(texts: Sequence[str]) -> list[object] | None:
    """Request ordered document vectors without ever returning a partial result."""
    return embed_client.request_document_embeddings(_request_transport(), texts)


_PROBE_TEXT = "agent-practice-docs embed daemon probe"


def probe_embedding(timeout_sec: float = PROBE_TIMEOUT_SEC) -> JsonObject:
    """Probe the shared daemon with a single, short ``embed_query`` round trip.

    A pure client-side socket call: it never calls ``ensure_daemon`` (so it never spawns a
    daemon) and never retries a busy reply, so a caller gets a fast, honest read of whether
    the daemon can answer right now. It imports no torch and never touches the model-loading
    path itself — any actual loading happens inside the daemon process this merely asks.

    Returns ``{"ok": ..., "duration_ms": ..., "error": ...}``. A busy daemon yields ``ok``
    false with the loader's busy ``state`` surfaced as ``error`` rather than raising.
    """
    started = time.monotonic()

    def _result(*, ok: bool, error: str | None) -> JsonObject:
        return {
            "ok": ok,
            "duration_ms": (time.monotonic() - started) * 1000.0,
            "error": error,
        }

    path = embed_daemon_files.socket_path()
    try:
        nonce = embed_daemon_files.read_metadata(path).nonce
    except Exception as exc:
        return _result(ok=False, error=f"embedding daemon metadata is unavailable: {exc}")
    message: JsonObject = {"op": "embed_query", "text": _PROBE_TEXT}
    try:
        outcome = embed_client.request_once(path, message, nonce=nonce, timeout_sec=timeout_sec)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return _result(ok=False, error=str(exc))
    if outcome.ok:
        return _result(ok=True, error=None)
    if outcome.busy:
        return _result(ok=False, error=outcome.state or "embedding daemon is busy")
    return _result(ok=False, error=outcome.error or "embedding daemon returned an error")


_STATUS_POLL_INTERVAL_SEC = 0.05


def _unavailable_status(reason: str) -> JsonObject:
    """Synthesize a status dict for a daemon that could not be reached or started."""
    return {
        "state": "unavailable",
        "available": False,
        "resident": False,
        "device_policy": embed_daemon_files.device_policy(),
        "degraded_reason": None,
        "device": None,
        "error": reason,
    }


def _poll_status_to_terminal(target: Path, timeout_sec: float) -> JsonObject:
    """Kick the loader once via ``ensure``, then poll the pure ``status`` op to a terminal state.

    ``status`` is now a pure read (it never loads the model), so a cold/idle-unloaded daemon must
    be kicked once via ``ensure`` to re-arm the background loader. The first op sent is therefore
    ``ensure``; once it lands, subsequent polls use the cheap ``status`` read. A still-
    ``loading``/``unloaded`` daemon is waited on, and a busy daemon is treated as transient.
    Returns the last observed status when the budget elapses, so a caller sees ``loading``/
    degraded within a tight timeout rather than a hard failure.
    """
    deadline = time.monotonic() + timeout_sec
    last: JsonObject = _unavailable_status("semantic daemon returned no status")
    kicked = False
    while True:
        op = "status" if kicked else "ensure"
        try:
            result = request(op, {})
        except DaemonUnavailableError as exc:
            return _unavailable_status(str(exc))
        except DaemonBusyError as exc:
            if time.monotonic() < deadline:
                time.sleep(_STATUS_POLL_INTERVAL_SEC)
                continue
            return _unavailable_status(f"semantic daemon busy: {exc}")
        kicked = True
        if isinstance(result, dict):
            status = cast(JsonObject, result)
            if status.get("state") in {"ready", "error"}:
                return status
            last = status
        if time.monotonic() >= deadline:
            return last
        time.sleep(_STATUS_POLL_INTERVAL_SEC)


def ensure_ready(timeout_sec: float, *, spawn: bool | None = None) -> JsonObject:
    """Bring the daemon to a ready/error terminal state and return its final status dict.

    ``spawn`` resolves from the settings when ``None`` (connect-only => no
    spawn). ``spawn=True`` starts the daemon if needed, then polls ``status`` to ready/error
    within ``timeout_sec`` (kicking the background loader). ``spawn=False`` waits for the socket
    per connect-only rules and polls, but never spawns. Returns the final status object (or a
    synthesized ``{"state": "unavailable", ...}`` when the daemon cannot be reached).
    """
    if spawn is None:
        spawn = not connect_only()
    target = embed_daemon_files.socket_path()
    if spawn:
        try:
            ensure_daemon(target)
        except DaemonUnavailableError as exc:
            return _unavailable_status(str(exc))
        except Exception as exc:
            return _unavailable_status(f"embedding daemon could not be started: {exc}")
    else:
        try:
            _ensure_connect_only(target)
        except DaemonUnavailableError as exc:
            return _unavailable_status(str(exc))
    status = _poll_status_to_terminal(target, timeout_sec)
    _warn_on_policy_mismatch(status)
    return status


def _warn_on_policy_mismatch(status: JsonObject) -> None:
    """Warn (but proceed) when the daemon's device policy differs from this caller's request.

    Only reachable when a shared rendezvous is pinned via ``AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID`` (otherwise
    a differing policy lands on a different socket and never connects). The daemon serves correct
    vectors regardless, so this surfaces a config smell without breaking a working share.
    """
    if status.get("state") not in {"ready", "loading"}:
        return
    _warn_on_unload_mismatch(status)
    daemon_policy = status.get("device_policy")
    requested = embed_daemon_files.device_policy()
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


def daemon_status(path: Path | None = None) -> JsonObject:
    target = path or embed_daemon_files.socket_path()
    metadata_path = embed_daemon_files.metadata_file_path(target)
    socket_stat = embed_daemon_files.lstat(target)
    metadata_stat = embed_daemon_files.lstat(metadata_path)
    connectable = embed_daemon_files.can_connect(target) if socket_stat is not None else False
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
    try:
        metadata = embed_daemon_files.read_metadata(target)
    except Exception as exc:
        status["metadata_error"] = str(exc)
        return status
    status["has_nonce"] = metadata.nonce is not None
    status["pid"] = metadata.pid
    binding_error = _metadata_binding_error(metadata, target) if metadata_stat is not None else None
    if binding_error is not None:
        status["metadata_binding_error"] = binding_error
    if connect_only():
        # The recorded pid names a process in the OWNER's PID namespace, not this one: it
        # can coincidentally name an unrelated local process here. Never reap, signal, or
        # read /proc for it, and never let a liveness/command claim we cannot honestly make
        # feed `running` — connectability over the socket is the only fact this namespace
        # can attest to. `None` (not `False`) marks pid_alive/command_matches as
        # undetermined here, distinct from an owner-side check that came back negative.
        status["pid_alive"] = None
        return status
    _reap_recorded_daemon(metadata.pid)
    if metadata.pid is None:
        return status
    pid_alive = embed_daemon_files.pid_is_alive(metadata.pid)
    status["pid_alive"] = pid_alive
    if metadata.command is not None:
        actual_command = embed_daemon_files.process_command(metadata.pid)
        command_matches = actual_command == metadata.command
        status["command_matches"] = command_matches
        if binding_error is None:
            status["running"] = connectable or (pid_alive and command_matches)
    return status


def loader_status(path: Path | None = None, *, tighten_mode: bool = True) -> JsonObject:
    """Read the existing daemon's loader state.

    Never spawns the daemon, never loads the model, never removes stale sockets or
    metadata, and never kills anything. It is not a zero-filesystem-write read: resolving
    the default socket path can create/chmod the runtime directory, and probing the
    connection can chmod a non-private socket to ``0o600`` unless ``tighten_mode`` is false. Any failure along the way
    (including a runtime directory the caller cannot use) degrades to an ``unavailable``
    status instead of raising.
    """
    try:
        target = path or embed_daemon_files.socket_path()
        if not embed_daemon_files.can_connect(target, tighten_mode=tighten_mode):
            return _unavailable_status("embedding daemon socket is not connectable")
        metadata = embed_daemon_files.read_metadata(target)
        binding_error = _metadata_binding_error(metadata, target)
        if binding_error is not None:
            return _unavailable_status(binding_error)
        if metadata.nonce is None:
            return _unavailable_status("embedding daemon metadata has no nonce")
        outcome = embed_client.request_once(target, {"op": "status"}, nonce=metadata.nonce)
    except (OSError, TypeError, UnicodeError, ValueError) as exc:
        return _unavailable_status(f"embedding daemon status is unavailable: {exc}")
    if not outcome.ok:
        reason = outcome.error or "embedding daemon returned invalid status"
        return _unavailable_status(reason)
    if not isinstance(outcome.result, dict):
        return _unavailable_status("embedding daemon returned invalid status")
    return cast(JsonObject, outcome.result)


def _setting_entry(value: object, source: str, variable: str | None) -> JsonObject:
    return {"value": value, "source": source, "variable": variable}


def _other_daemons(active: Path) -> list[JsonObject]:
    """Return daemons on other sockets in the socket directory that answer a status request."""
    directory = embed_daemon_files.socket_dir_location()
    try:
        names = sorted(
            entry.name for entry in os.scandir(directory) if entry.name.startswith("embed-")
        )
    except OSError:
        return []
    found: list[JsonObject] = []
    for name in names:
        candidate = directory / name
        if not name.endswith(".sock") or candidate == active:
            continue
        status = loader_status(candidate, tighten_mode=False)
        if status.get("state") == "unavailable":
            continue
        found.append(
            {
                "socket": str(candidate),
                "state": status.get("state"),
                "device_policy": status.get("device_policy"),
                "model_idle_sec": status.get("model_idle_sec"),
            }
        )
    return found


def settings_report() -> JsonObject:
    """Describe the effective semantic settings and the daemon they meet, read-only.

    Never spawns a daemon, writes metadata, creates the socket directory or removes anything.
    The one daemon call is the pure ``status`` op through ``loader_status`` without tightening
    socket modes: a non-private socket is probed by connecting and its mode is left alone.
    """
    settings = load_semantic_settings()
    endpoint = settings.endpoint
    # An endpoint from these settings names the socket exactly; otherwise the digest path uses
    # the same settings (the loader caches by file identity, so both reads agree).
    target = (
        endpoint.value
        if endpoint.value is not None
        else embed_daemon_files.socket_path(create_dir=False)
    )
    status = loader_status(target, tighten_mode=False)
    reachable = status.get("state") != "unavailable"
    idle = status.get("model_idle_sec")
    daemon_idle = (
        float(idle)
        if reachable and isinstance(idle, int | float) and not isinstance(idle, bool)
        else None
    )
    warnings: list[str] = []
    if settings.mode.value == "shared" and not embed_daemon_files.daemon_ipc_supported():
        warnings.append(
            "shared mode cannot work on this platform: it has no Unix socket peer credentials "
            '(SO_PEERCRED), so semantic search stays lexical; set mode = "inproc" to load the '
            "model in each client"
        )
    if settings.mode.value == "inproc":
        warnings.append(
            "mode is inproc: every client process loads its own copy of the model "
            "(one copy per client); use mode shared to run one daemon for all of them"
        )
    if daemon_idle is not None and daemon_idle != settings.unload_after_sec.value:
        warnings.append(
            f"the running daemon unloads its model after {daemon_idle:g}s but unload_after "
            f"resolves to {format_duration(settings.unload_after_sec.value)}; the daemon keeps "
            "its own value until it restarts"
        )
    daemon_policy = status.get("device_policy")
    if reachable and isinstance(daemon_policy, str) and daemon_policy != settings.device.value:
        warnings.append(
            f"the running daemon uses device {daemon_policy} but device resolves to "
            f"{settings.device.value}"
        )
    if settings.file is not None:
        warnings.extend(
            f"{key} is set by {variable}, which overrides {settings.file}"
            for key, variable in settings.overrides()
        )
    return {
        "file": None if settings.file is None else str(settings.file),
        "settings": {
            "mode": _setting_entry(
                settings.mode.value, settings.mode.source, settings.mode.variable
            ),
            "device": _setting_entry(
                settings.device.value, settings.device.source, settings.device.variable
            ),
            "endpoint": _setting_entry(
                None if endpoint.value is None else str(endpoint.value),
                endpoint.source,
                endpoint.variable,
            ),
            "start": _setting_entry(
                settings.start.value, settings.start.source, settings.start.variable
            ),
            "unload_after": _setting_entry(
                settings.unload_after_sec.value,
                settings.unload_after_sec.source,
                settings.unload_after_sec.variable,
            ),
        },
        "socket": str(target),
        "reachable": reachable,
        "daemon_model_idle_sec": daemon_idle,
        "other_daemons": _other_daemons(target),
        "warnings": warnings,
    }


def stop_daemon(
    path: Path | None = None,
    *,
    timeout_sec: float = DAEMON_CONTROL_TIMEOUT_SEC,
) -> JsonObject:
    target = path or embed_daemon_files.socket_path()
    if _settings_connect_only(load_semantic_settings()):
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
        metadata = embed_daemon_files.read_metadata(target)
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
        outcome = embed_client.request_once(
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
        ack = embed_daemon_files.json_object(outcome.result)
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
    socket_removed = _wait_for_path_absent(target, timeout_sec)
    pid_exited = True
    if socket_removed and metadata.pid is not None:
        pid_exited = _wait_for_pid_exit(metadata.pid, timeout_sec)
    cleanup_error: str | None = None
    if socket_removed and pid_exited:
        try:
            _remove_stale_metadata_or_raise(target)
        except Exception as exc:
            cleanup_error = str(exc)
    stopped = socket_removed and pid_exited and cleanup_error is None
    response: JsonObject = {
        "ok": stopped,
        "stopped": stopped,
        "result": outcome.result,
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
    timeout_sec: float = DAEMON_CONTROL_TIMEOUT_SEC,
) -> JsonObject:
    target = path or embed_daemon_files.socket_path()
    if _settings_connect_only(load_semantic_settings()):
        # Never signal a recorded pid from a connect-only client: that pid belongs to the owner's
        # PID namespace and could name an unrelated local process here. Owner-only, refuse early.
        return {
            "ok": False,
            "killed": False,
            "reason": "connect-only client: the shared daemon is owner-only (kill it in the owner)",
        }
    before = daemon_status(target)
    try:
        metadata = embed_daemon_files.read_metadata(target)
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
    if not embed_daemon_files.pid_is_alive(metadata.pid):
        stale_cleanup_error: str | None = None
        try:
            if embed_daemon_files.lstat(target) is None:
                _remove_stale_metadata_or_raise(target)
            else:
                embed_daemon_files.remove_stale_socket_or_raise(target)
        except Exception as exc:
            stale_cleanup_error = str(exc)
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
    if not embed_daemon_files.recorded_daemon_is_alive(metadata):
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
    exited = _wait_for_pid_exit(metadata.pid, timeout_sec)
    cleanup_error: str | None = None
    if exited:
        try:
            if embed_daemon_files.lstat(target) is None:
                _remove_stale_metadata_or_raise(target)
            else:
                embed_daemon_files.remove_stale_socket_or_raise(target)
        except Exception as exc:
            cleanup_error = str(exc)
    killed = exited and cleanup_error is None
    response: JsonObject = {
        "ok": killed,
        "killed": killed,
        "pid": metadata.pid,
        "signal": signal.Signals(sig).name,
        "status": daemon_status(target),
    }
    if not exited:
        response["reason"] = "daemon pid remained alive after signal"
    if cleanup_error is not None:
        response["cleanup_error"] = cleanup_error
    return response


def reap_recorded_daemon_if_any() -> None:
    """Read the recorded daemon pid from metadata and reap it if it is a zombie.

    Torch-free, never spawns the daemon. Intended for periodic health callers (e.g.
    ``agent_practice_docs_status``) so an idle-TTL exit does not leave a zombie until the next
    ``ensure_daemon`` or ``daemon_status`` call.

    No-op for a connect-only client. The recorded pid belongs to the owner's PID
    namespace, so waiting on that number here could reap a real child this process
    spawned, taking it from asyncio's SIGCHLD watcher. A client has no daemon child to
    reap anyway: only the owner can leave one behind. ``daemon_status`` skips the same
    pid work for the same reason.
    """
    if connect_only():
        return
    try:
        pid = embed_daemon_files.read_metadata(embed_daemon_files.socket_path()).pid
    except Exception:
        return
    _reap_recorded_daemon(pid)


def _reap_recorded_daemon(pid: int | None) -> None:
    """Best-effort reap of the recorded daemon pid only.

    Uses WNOHANG so it never blocks. Targets the specific recorded pid only — never -1 —
    so it cannot steal children that asyncio's child watcher owns in the FastMCP server.
    No-op when: pid is None or <= 0, on non-POSIX (no os.waitpid/os.WNOHANG), on a
    still-living pid (WNOHANG returns (0, 0)), or when the pid was already reaped/not
    ours (swallows ChildProcessError/OSError).
    """
    if pid is None or pid <= 0 or not hasattr(os, "waitpid") or not hasattr(os, "WNOHANG"):
        return
    try:
        os.waitpid(pid, os.WNOHANG)
    except (ChildProcessError, OSError):
        pass


def _metadata_binding_error(metadata: embed_daemon_files.DaemonMetadata, path: Path) -> str | None:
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


_DAEMON_MODULE = "agent_practice_docs.embed_daemon"


def _command_serves_socket(command: Sequence[str], path: Path) -> bool:
    """Whether *command* runs ``agent_practice_docs.embed_daemon serve --socket <path>``."""
    if _DAEMON_MODULE not in command or "serve" not in command:
        return False
    target = str(path)
    return any(
        flag == "--socket" and value == target
        for flag, value in zip(command, command[1:], strict=False)
    )


def _metadata_signal_binding_error(
    metadata: embed_daemon_files.DaemonMetadata, path: Path
) -> str | None:
    """Check that metadata was written for this socket and its pid runs the daemon for it.

    Used by the destructive callers (``stop_daemon``, ``kill_daemon``). One daemon serves every
    install on the machine, so the install that started it does not matter. What matters is
    that the recorded pid, read from ``/proc/<pid>/cmdline``, is the embedding daemon serving
    this socket; a reused pid fails that. Without ``/proc`` the socket check alone applies, and
    ``stop`` still needs the nonce while ``kill`` still needs the exact recorded command line.
    """
    binding_error = _metadata_binding_error(metadata, path)
    if binding_error is not None:
        return binding_error
    if metadata.pid is None or not embed_daemon_files.proc_available():
        return None
    command = embed_daemon_files.process_command(metadata.pid)
    if command is None or not _command_serves_socket(command, path):
        return f"recorded daemon pid {metadata.pid} is not an embedding daemon serving {path}"
    return None


def _remove_stale_metadata_or_raise(path: Path) -> None:
    metadata_state = embed_daemon_files.metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and embed_daemon_files.recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is missing but recorded daemon pid is still alive: {metadata.pid}"
        )
    if metadata_state.removable:
        embed_daemon_files.unlink_removable_metadata(path)


def _wait_for_socket(path: Path, timeout_sec: float) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if embed_daemon_files.can_connect(path):
            return
        search_budget.sleep(0.05)
    raise RuntimeError(f"embedding daemon did not start: {path}")


def _wait_for_path_absent(path: Path, timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if embed_daemon_files.lstat(path) is None:
            return True
        time.sleep(0.02)
    return embed_daemon_files.lstat(path) is None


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
    return not embed_daemon_files.pid_is_alive(pid)


def _pid_is_zombie(pid: int) -> bool:
    stat_path = Path("/proc") / str(pid) / "stat"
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
        return len(os.listdir(Path("/proc") / str(pid) / "task")) <= 1
    except OSError:
        return True
