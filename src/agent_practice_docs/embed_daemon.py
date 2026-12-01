from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import logging
import os
import socket
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, TypeIs, cast

from agent_practice_docs import embed_daemon_files
from agent_practice_docs.embed_daemon_files import JsonObject
from agent_practice_docs.embed_provider import (
    DaemonConfiguration,
    EmbeddingProvider,
    ModelIdentity,
    RerankingEmbeddingProvider,
)
from agent_practice_docs.semantic_settings import DEFAULT_UNLOAD_SEC, load_semantic_settings

if TYPE_CHECKING:
    from collections.abc import Generator

logger = logging.getLogger(__name__)

SERVER_READ_TIMEOUT_SEC = 5.0
# Bound for an embed op to wait on the background model loader; > a cold load so the one
# shared model can finish loading instead of the op racing an unfinished load.
EMBED_LOADER_WAIT_SEC = 300.0

# Status-file heartbeat cadence and the observer-side staleness threshold. The daemon only
# WRITES the status file (an initial ``idle`` at listen, every loader transition, and a dedicated
# heartbeat thread that refreshes ``written_at`` every HEARTBEAT_INTERVAL_SEC in ALL modes).
# STATUS_STALE_SEC has NO daemon-side reader — it is the window a host-side observer uses to judge
# ``now - written_at`` as "the daemon died". Kept > a couple heartbeat intervals so a live daemon
# actively encoding (which never blocks the lock-free heartbeat) never reads as stale.
HEARTBEAT_INTERVAL_SEC = 2.0
STATUS_STALE_SEC = 6.0


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


class _ProductionEmbeddingProvider:
    """Adapter that preserves the original ``agent_practice_docs.embed`` behavior exactly."""

    def __init__(self) -> None:
        # Client-side daemon configuration only needs the shared model facts above.
        from agent_practice_docs import embed

        self._runtime = embed

    @property
    def identity(self) -> ModelIdentity:
        return embed_daemon_files.production_identity()

    def ensure_loaded(self) -> bool:
        return self._runtime.ensure_loaded()

    def embed_query(self, text: str) -> list[float] | None:
        return self._runtime.embed_query(text)

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        return self._runtime.embed_documents(texts)

    def unload(self) -> None:
        self._runtime.unload()

    def model_device(self) -> str | None:
        return self._runtime.model_device()

    def model_revision(self) -> str:
        return self._runtime.model_revision()

    def last_error(self) -> str | None:
        return self._runtime.last_semantic_error()

    def degraded_reason(self) -> str | None:
        getter = getattr(self._runtime, "last_degraded_reason", None)
        if not callable(getter):
            return None
        try:
            value = getter()
        except Exception:  # pragma: no cover - defensive
            return None
        return value if isinstance(value, str) and value else None


# --- background model loader (runs inside the daemon process only) ---
# The status op must NOT load the model inside the 30s-bounded request; instead the model
# loads once in this background thread and status reports an explicit ready/loading/error
# state without blocking.
#
# The loader is a five-state machine: idle -> loading -> ready, ready -> unloaded (model-idle
# reaper), unloaded -> loading -> ready (re-armed on the next embed op or warm), and
# loading -> error (terminal). ``_loader_thread`` is the one-shot latch: nulling it (on unload)
# re-arms ``_start_loader`` so a fresh load can begin; a live thread keeps it idempotent while
# loading, and a finished (dead) thread keeps ``ready``/``error`` sticky until an unload re-arms.
_loader_lock = threading.Lock()
_loader_thread: threading.Thread | None = None
_loader_state = "idle"  # "idle" | "loading" | "ready" | "unloaded" | "error"
_loader_error: str | None = None
# Realized-load metadata recorded by ``_run_loader`` for the ``status`` op.
_loader_degraded_reason: str | None = None

# Model residency is a lifetime independent of the daemon process. ``_model_lock`` serializes
# the load-or-encode span (embed handlers) against the model-idle reaper's unload, so an unload
# can never race a request mid-encode. ``serve()`` is single-threaded for connections, so the
# reaper is the only other contender for this lock.
_model_lock = threading.Lock()
_last_embed_monotonic: float | None = None
# The model idle budget this process resolved at startup; status reports it, never a re-read.
_active_model_idle_sec = DEFAULT_UNLOAD_SEC
_active_device_policy = "auto"

# Set in ``serve()``'s teardown before the status file is unlinked, so a loader thread that
# completes AFTER shutdown cannot resurrect the file (it would otherwise leave a stale
# ``ready`` snapshot behind a clean exit). Checked at the top of ``_persist_status_file``.
_status_shutdown = threading.Event()


def _loader_snapshot() -> tuple[str, str | None]:
    with _loader_lock:
        return _loader_state, _loader_error


def _touch_last_embed() -> None:
    """Refresh the last-successful-embed timestamp used by the model-idle reaper."""
    global _last_embed_monotonic
    _last_embed_monotonic = time.monotonic()


def _build_status_snapshot(provider: EmbeddingProvider | None = None) -> JsonObject:
    """Build the one status snapshot served by both the ``status``/``ensure`` ops (and, later,
    the status file), so the wire and the file can never disagree.

    Pure read: it NEVER loads the model. It imports torch only to read resident VRAM, and only
    when the model is already CUDA-resident (state == ready + a cuda device), i.e. torch is
    already imported anyway — every other state answers torch-free.

    Lock discipline (load-bearing, non-reentrant): this self-locks via ``_loader_snapshot`` to
    read ``(state, error)`` atomically, so it MUST NOT be called while holding ``_loader_lock``.
    All request handlers call it without the lock; a future status-file writer must call it only
    after releasing ``_loader_lock`` (mirroring ``_persist_semantic_error``'s post-``with``
    placement).
    """
    active_provider = provider or _ProductionEmbeddingProvider()
    state, error = _loader_snapshot()
    resident = state == "ready"
    last = _last_embed_monotonic
    snapshot: JsonObject = {
        "state": state,
        "resident": resident,
        # ``available`` is RETAINED as a derived alias of ``resident`` (back-compat): the client
        # (embed.py) and existing tests still read it. Do not drop.
        "available": resident,
        "device": active_provider.model_device() if resident else None,
        "device_policy": _active_device_policy,
        "model_revision": active_provider.model_revision() if resident else "unknown",
        "last_embed_age_sec": (time.monotonic() - last) if last is not None else None,
        "degraded_reason": _loader_degraded_reason if resident else None,
        "model_idle_sec": _active_model_idle_sec,
    }
    if resident:
        device = snapshot["device"]
        if isinstance(device, str) and device.startswith("cuda"):
            try:
                import torch  # local: only reachable when the model is already CUDA-resident

                snapshot["resident_vram_bytes"] = int(torch.cuda.memory_allocated())
            except Exception:  # pragma: no cover - defensive; never fail status over a VRAM read
                pass
    if state == "error":
        snapshot["error"] = error
    return snapshot


def _start_loader(
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> None:
    """Start the background model load (non-blocking, re-armable, idempotent while loading)."""
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or embed_daemon_files.default_configuration()
    global _loader_thread, _loader_state
    with _loader_lock:
        if _loader_thread is not None:
            # Live thread => still loading; dead thread => ready/error sticky until unload re-arms.
            return
        _loader_state = "loading"
        thread = threading.Thread(
            target=_run_loader,
            args=(active_provider, active_configuration, path),
            name="agent-practice-docs-embed-loader",
            daemon=True,
        )
        _loader_thread = thread
    thread.start()
    # Publish the loading transition AFTER releasing _loader_lock (the snapshot builder self-locks).
    _persist_status_file(path, configuration=active_configuration, provider=active_provider)


def _run_loader(
    provider: EmbeddingProvider, configuration: DaemonConfiguration, path: Path | None = None
) -> None:
    global _loader_state, _loader_error, _loader_degraded_reason
    try:
        available = provider.ensure_loaded()
        if _status_shutdown.is_set():
            # Owner-stop happened while an experimental provider was starting its child. Do not
            # publish it ready after the socket is gone; unload the child this loader just owned.
            provider.unload()
            return
    except Exception as exc:  # pragma: no cover - defensive; ensure_loaded swallows most errors
        error = f"{type(exc).__name__}: {exc}"
        with _loader_lock:
            _loader_state = "error"
            _loader_error = error
        _persist_semantic_error(error, path=path, configuration=configuration)
        _persist_status_file(path, configuration=configuration, provider=provider)
        return
    if available:
        degraded = provider.degraded_reason()
        with _loader_lock:
            _loader_state = "ready"
            _loader_error = None
            _loader_degraded_reason = degraded
        # A freshly loaded model counts as "just used" so the idle timer measures from load.
        _touch_last_embed()
        _persist_semantic_error(None, path=path, configuration=configuration)
        _persist_status_file(path, configuration=configuration, provider=provider)
        return
    error = provider.last_error() or "semantic embeddings unavailable"
    with _loader_lock:
        _loader_state = "error"
        _loader_error = error
    _persist_semantic_error(error, path=path, configuration=configuration)
    _persist_status_file(path, configuration=configuration, provider=provider)


def _mark_unloaded(
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> None:
    """Transition ready -> unloaded and re-arm the loader latch (caller holds ``_model_lock``)."""
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or embed_daemon_files.default_configuration()
    global _loader_thread, _loader_state, _loader_error, _loader_degraded_reason
    global _last_embed_monotonic
    with _loader_lock:
        _loader_state = "unloaded"
        _loader_error = None
        _loader_degraded_reason = None
        _loader_thread = None  # re-arm: a later _start_loader() begins a fresh load
    _last_embed_monotonic = None
    # Publish the unloaded transition after _loader_lock is released (snapshot builder self-locks).
    # Safe under the caller's _model_lock: the snapshot builder never acquires _model_lock.
    _persist_status_file(path, configuration=active_configuration, provider=active_provider)


def _wait_for_loader(
    timeout_sec: float,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> tuple[str, str | None]:
    """Block until the loader reaches a terminal state or the budget elapses.

    Treats ``unloaded`` like ``idle``: ``_start_loader`` re-arms a fresh load, so an embed op
    arriving after a model-idle unload transparently reloads the one shared model.
    """
    _start_loader(provider, configuration, path)
    deadline = time.monotonic() + timeout_sec
    while True:
        state, error = _loader_snapshot()
        if state in {"ready", "error"}:
            return state, error
        if time.monotonic() >= deadline:
            return state, error
        time.sleep(0.05)


def _busy_response(state: str) -> JsonObject:
    """Busy envelope for an embed op that could not reach a ready model within
    ``SERVER_BUSY_WAIT_SEC``. The daemon is alive; a client should back off and retry rather
    than treat this as a failure (see ``request``'s and ``request_document_embeddings``'s busy
    retry loops).
    """
    return {
        "ok": False,
        "busy": True,
        "state": state,
        "retry_after_sec": embed_daemon_files.SERVER_BUSY_WAIT_SEC,
    }


@contextlib.contextmanager
def _model_ready_for_encode(
    budget_sec: float,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> Generator[str | None]:
    """Bounded replacement for ``with _model_lock: _wait_for_loader(EMBED_LOADER_WAIT_SEC)``.

    Tries to take ``_model_lock`` within ``budget_sec``, then waits for the loader within the
    SAME remaining budget — the two waits share one deadline rather than each getting the full
    budget. This exists because the unconditional 300s-bound ``_wait_for_loader`` wait used to
    run under ``_model_lock`` inside the 30s-bounded client request: the server would block for
    up to five minutes while the client had already given up and misread the still-live socket
    as busy. That production failure is why this budget is ``SERVER_BUSY_WAIT_SEC``, far inside
    any client timeout, rather than ``EMBED_LOADER_WAIT_SEC``.

    Yields ``None`` with ``_model_lock`` HELD for the caller's encode span, preserving the
    one-shared-model invariant (never encode without the lock); the lock is released when the
    ``with`` block exits. Yields the loader's non-ready ``state`` with the lock ALREADY
    RELEASED when either wait expires — the caller must not encode in that branch, since it
    never receives the lock.
    """
    deadline = time.monotonic() + budget_sec
    if not _model_lock.acquire(timeout=budget_sec):
        state, _error = _loader_snapshot()
        yield state
        return
    remaining = max(0.0, deadline - time.monotonic())
    state, _error = _wait_for_loader(remaining, provider, configuration, path)
    if state != "ready":
        _model_lock.release()
        yield state
        return
    try:
        yield None
    finally:
        _model_lock.release()


def _model_idle_sec() -> float:
    """Idle budget (seconds) before the model is unloaded from the device.

    Comes from the resolved semantic settings: ``AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC``, then
    the settings file's ``unload_after``, then 900s. Zero keeps the model resident.
    """
    return load_semantic_settings().unload_after_sec.value


def _start_model_idle_budget() -> float:
    """Resolve the idle budget once and remember it as the value this daemon runs with."""
    global _active_model_idle_sec
    _active_model_idle_sec = _model_idle_sec()
    return _active_model_idle_sec


def _start_device_policy() -> str:
    """Resolve the device policy once and remember it as the value this daemon runs with."""
    global _active_device_policy
    _active_device_policy = embed_daemon_files.device_policy()
    return _active_device_policy


def _maybe_unload_idle_model(
    idle_sec: float,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> bool:
    """Unload the model when ``ready`` and idle >= budget. Returns True when it unloaded.

    Cheap pre-check outside the lock, then an authoritative re-check under ``_model_lock`` so an
    in-flight embed op (which holds the lock for its load-or-encode span) is never unloaded
    mid-call: the reaper blocks on the lock until the encode finishes, then re-evaluates idle.
    """
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or embed_daemon_files.default_configuration()
    if idle_sec <= 0:
        return False
    state, _error = _loader_snapshot()
    if state != "ready":
        return False
    last = _last_embed_monotonic
    if last is None or time.monotonic() - last < idle_sec:
        return False
    with _model_lock:
        state, _error = _loader_snapshot()
        if state != "ready":
            return False
        last = _last_embed_monotonic
        if last is None or time.monotonic() - last < idle_sec:
            return False
        try:
            active_provider.unload()
        except Exception:  # pragma: no cover - defensive; keep the daemon alive, retry next cycle
            return False
        _mark_unloaded(active_provider, active_configuration, path)
    logger.info(
        "embed daemon: unloaded idle model after %.0fs of inactivity — freeing VRAM; "
        "the next embed reloads it (a one-time cold-load stall)",
        idle_sec,
    )
    return True


def _run_reaper(
    idle_sec: float,
    stop_event: threading.Event,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> None:
    """Model-idle reaper loop: unload the resident model after ``idle_sec`` of embed inactivity.

    A daemon thread that stops promptly when ``stop_event`` is set (serve shutdown / idle-TTL
    exit), so it never makes torch calls during interpreter shutdown.
    """
    interval = min(1.0, max(0.05, idle_sec / 4.0))
    while not stop_event.wait(interval):
        try:
            _maybe_unload_idle_model(idle_sec, provider, configuration, path)
        except Exception:  # pragma: no cover - defensive; a reaper crash must not kill the daemon
            continue


def _persist_semantic_error(
    error: str | None,
    *,
    path: Path | None = None,
    configuration: DaemonConfiguration | None = None,
) -> None:
    """Persist (or clear) the daemon's last semantic error for lightweight, no-torch reads."""
    try:
        target = path or (
            embed_daemon_files.socket_path()
            if configuration is None
            else embed_daemon_files.socket_path_for_configuration(configuration)
        )
        marker = embed_daemon_files.semantic_error_path(target)
    except OSError:
        return
    if error is None:
        try:
            marker.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(marker, flags, 0o600)
    except OSError:
        return
    try:
        os.write(
            fd, error.encode("utf-8", errors="replace")[: embed_daemon_files.MAX_METADATA_BYTES]
        )
    finally:
        os.close(fd)


def _status_file_body(
    socket_target: Path,
    configuration: DaemonConfiguration | None = None,
    provider: EmbeddingProvider | None = None,
) -> JsonObject:
    """The status-file payload: the ONE shared snapshot (C3) plus observer liveness fields.

    Serializes ``_build_status_snapshot()`` — the same builder the ``status``/``ensure`` ops use,
    so the wire and the file can never disagree — and stamps the liveness fields a host-side
    observer needs to detect a dead/stale daemon (``written_at`` is wall-clock ``time.time()``).
    """
    active_configuration = configuration or embed_daemon_files.default_configuration()
    active_provider = provider or _ProductionEmbeddingProvider()
    now = time.time()
    body = _build_status_snapshot(
        active_provider
    )  # self-locks _loader_lock; never call under that lock
    body["schema_version"] = 1
    body["pid"] = os.getpid()
    body["protocol"] = active_configuration.protocol_version
    body["socket"] = str(socket_target)
    body["written_at"] = now
    body["written_at_iso"] = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat()
    return body


def _persist_status_file(
    path: Path | None = None,
    *,
    configuration: DaemonConfiguration | None = None,
    provider: EmbeddingProvider | None = None,
) -> None:
    """Atomically (re)write the daemon status file for lock-free host-side observers.

    Atomic + concurrent-safe (C4): a UNIQUE temp file in the SAME directory -> ``fsync`` ->
    ``os.replace`` onto the final path, so a reader never sees a partial file and two concurrent
    writers cannot corrupt each other. The file is ``0o600``; ``mkstemp`` already opens O_EXCL +
    O_NOFOLLOW with a non-inheritable (close-on-exec) fd, matching ``_persist_semantic_error``'s
    defensiveness without its non-atomic in-place ``O_TRUNC`` write.

    Lock discipline (load-bearing): ``_build_status_snapshot`` self-locks the non-reentrant
    ``_loader_lock``, so this MUST be called only AFTER that lock is released (mirror the
    post-``with`` placement of the existing ``_persist_semantic_error`` calls).

    Failures swallow-AND-log-at-debug: a status-file hiccup must never crash the daemon or fail
    an in-flight op.

    No-ops once ``serve()`` has begun teardown (``_status_shutdown`` set): a late loader-thread
    write must not resurrect a file the shutdown path already unlinked.
    """
    active_configuration = configuration or embed_daemon_files.default_configuration()
    active_provider = provider or _ProductionEmbeddingProvider()
    if _status_shutdown.is_set():
        return
    try:
        socket_target = path or embed_daemon_files.socket_path_for_configuration(
            active_configuration
        )
    except OSError as exc:  # pragma: no cover - defensive; socket_path rarely raises
        logger.debug("embed daemon: could not resolve status file path: %s", exc)
        return
    status_path = embed_daemon_files.status_file_path(
        socket_target, configuration=active_configuration
    )
    tmp_name: str | None = None
    try:
        data = (
            json.dumps(
                _status_file_body(socket_target, active_configuration, active_provider),
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
        )
        fd, tmp_name = tempfile.mkstemp(
            dir=str(status_path.parent), prefix=f"{status_path.name}.", suffix=".tmp"
        )
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_name, status_path)
        tmp_name = None  # ownership transferred to the final path; nothing to clean up
    except Exception as exc:  # noqa: BLE001 - never let a status-file write break the daemon
        logger.debug("embed daemon: could not write status file %s: %s", status_path, exc)
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:  # pragma: no cover - defensive
                pass


def _run_heartbeat(
    path: Path,
    stop_event: threading.Event,
    configuration: DaemonConfiguration | None = None,
    provider: EmbeddingProvider | None = None,
) -> None:
    """Refresh the status file every HEARTBEAT_INTERVAL_SEC so observers can detect staleness.

    Runs on its OWN thread in EVERY mode (never riding the reaper): it must NOT acquire
    ``_model_lock``, so a multi-second encode holding that lock cannot stall the heartbeat into
    false staleness (``_build_status_snapshot`` only ever takes the brief ``_loader_lock``). It
    rewrites the file even when the loader state is unchanged, advancing ``written_at``. Stops
    promptly when ``stop_event`` is set (serve shutdown / idle-TTL exit).
    """
    while not stop_event.wait(HEARTBEAT_INTERVAL_SEC):
        _persist_status_file(path, configuration=configuration, provider=provider)


def serve(
    path: Path,
    *,
    idle_ttl_sec: float = embed_daemon_files.DEFAULT_IDLE_TTL_SEC,
    expected_nonce: str | None = None,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
) -> int:
    active_configuration = configuration or embed_daemon_files.default_configuration()
    active_provider = provider or _ProductionEmbeddingProvider()
    if active_provider.identity != active_configuration.identity:
        raise ValueError("embedding provider identity does not match daemon configuration")
    embed_daemon_files.prepare_runtime_dir(path.parent)
    embed_daemon_files.remove_stale_socket_or_raise(path)
    # Fresh teardown latch for this serve run (module-level; a prior serve in the same process
    # may have left it set).
    _status_shutdown.clear()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    last_used = time.monotonic()
    # Model-idle reaper: the ONLY new thread. It frees VRAM after inactivity while the process
    # (and its socket) stay alive. Off by default (idle 0). Stopped cleanly in the finally below
    # so it never makes torch calls during interpreter shutdown.
    _start_device_policy()
    model_idle_sec = _start_model_idle_budget()
    reaper_stop = threading.Event()
    reaper: threading.Thread | None = None
    if model_idle_sec > 0:
        reaper = threading.Thread(
            target=_run_reaper,
            args=(model_idle_sec, reaper_stop, active_provider, active_configuration, path),
            name="agent-practice-docs-embed-reaper",
            daemon=True,
        )
        reaper.start()
    # Dedicated status-file heartbeat: runs in ALL modes (even idle 0, when no reaper runs), on its
    # own thread so it never blocks behind a _model_lock-holding encode. Started after bind below.
    heartbeat_stop = threading.Event()
    heartbeat: threading.Thread | None = None
    try:
        old_umask = os.umask(0o177)
        try:
            server.bind(str(path))
        finally:
            os.umask(old_umask)
        os.chmod(path, 0o600)
        server.listen(16)
        # The socket is now live: publish the initial ``idle`` snapshot and start the heartbeat
        # (both need the bound path, so they must come AFTER listen, not before the bind).
        _persist_status_file(path, configuration=active_configuration, provider=active_provider)
        heartbeat = threading.Thread(
            target=_run_heartbeat,
            args=(path, heartbeat_stop, active_configuration, active_provider),
            name="agent-practice-docs-embed-heartbeat",
            daemon=True,
        )
        heartbeat.start()
        while True:
            now = time.monotonic()
            idle_for = now - last_used
            if idle_ttl_sec >= 0 and idle_for >= idle_ttl_sec:
                return 0
            timeout = 0.1
            if idle_ttl_sec >= 0:
                timeout = max(0.001, min(timeout, idle_ttl_sec - idle_for))
            server.settimeout(timeout)
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            with conn:
                try:
                    result = _serve_connection(
                        conn,
                        expected_nonce=expected_nonce,
                        provider=active_provider,
                        configuration=active_configuration,
                        path=path,
                    )
                except OSError:
                    continue
            if result == "shutdown":
                return 0
            if result:
                last_used = time.monotonic()
    finally:
        # Suppress any further status-file writes BEFORE unlinking, so a loader thread that
        # finishes during teardown cannot recreate the file after we remove it.
        _status_shutdown.set()
        reaper_stop.set()
        if reaper is not None:
            reaper.join(timeout=2.0)
        heartbeat_stop.set()
        if heartbeat is not None:
            heartbeat.join(timeout=2.0)
        if active_configuration.cleanup_provider_on_stop:
            # A trial provider can own a separate llama.cpp child. Its loader may still be in
            # ensure_loaded() when owner-stop arrives; wait for that loader to see
            # _status_shutdown and unload its just-started child before this daemon exits.
            # Protocol 4 keeps its prior process-exit behavior because its in-process provider
            # does not have a separately owned child to orphan.
            with _loader_lock:
                loader = _loader_thread
            if loader is not None and loader is not threading.current_thread():
                loader.join()
            with _model_lock:
                active_provider.unload()
            _mark_unloaded(active_provider, active_configuration, path)
        server.close()
        if path.exists():
            path.unlink()
        status_file = embed_daemon_files.status_file_path(path, configuration=active_configuration)
        try:
            status_file.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:  # pragma: no cover - defensive; keep shutdown resilient
            logger.debug("embed daemon: could not unlink status file %s: %s", status_file, exc)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the agent-practice-docs embedding daemon.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--socket", type=Path, required=True)
    serve_parser.add_argument("--idle-ttl-sec", type=float, default=None)
    serve_parser.add_argument("--nonce")
    args = parser.parse_args()
    if args.command == "serve":
        return serve(
            cast(Path, args.socket),
            idle_ttl_sec=(
                embed_daemon_files.idle_ttl_sec()
                if args.idle_ttl_sec is None
                else cast(float, args.idle_ttl_sec)
            ),
            expected_nonce=cast(str | None, args.nonce),
        )
    return 2


def _serve_connection(
    conn: socket.socket,
    *,
    expected_nonce: str | None = None,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> bool | str:
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or embed_daemon_files.default_configuration()
    try:
        embed_daemon_files.verify_peer_uid(conn)
        line = embed_daemon_files.read_line_limited(
            conn,
            max_bytes=embed_daemon_files.MAX_REQUEST_BYTES,
            timeout_sec=SERVER_READ_TIMEOUT_SEC,
            discard_after_limit=embed_daemon_files.MAX_REQUEST_BYTES,
        )
    except TimeoutError:
        return False
    except Exception as exc:
        error_response: JsonObject = {"ok": False, "error": str(exc)}
        _send_response(conn, error_response)
        return False
    if not line:
        return False
    response: JsonObject
    request: JsonObject | None = None
    try:
        raw_request: object = json.loads(line.decode("utf-8"))
        request = embed_daemon_files.json_object(raw_request)
        if request.get("op") == "shutdown" and expected_nonce is None:
            raise PermissionError("embedding daemon shutdown requires nonce")
        if expected_nonce is not None and request.get("nonce") != expected_nonce:
            raise PermissionError("invalid embedding daemon nonce")
        response = _handle_request(request, active_provider, active_configuration, path)
    except Exception as exc:
        response = {"ok": False, "error": str(exc)}
    _send_response(conn, response)
    if response.get("ok") is True and request is not None and request.get("op") == "shutdown":
        return "shutdown"
    return True


def _send_response(conn: socket.socket, response: JsonObject) -> None:
    try:
        conn.sendall(json.dumps(response).encode("utf-8") + b"\n")
    except OSError:
        return


def _handle_request(
    message: JsonObject,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> JsonObject:
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or embed_daemon_files.default_configuration()
    op = message.get("op")
    if op == "status":
        # Pure read: report explicit loader state WITHOUT loading the model or re-arming the
        # loader. Safe at any poll rate — kicking the load is the ``ensure`` op's job.
        return {"ok": True, "result": _build_status_snapshot(active_provider)}
    if op == "ensure":
        # Kick the one-shot background load (non-blocking, re-armable, idempotent) and report the
        # snapshot; a slow load reports "loading". Callers then poll the pure ``status`` op.
        _start_loader(active_provider, active_configuration, path)
        return {"ok": True, "result": _build_status_snapshot(active_provider)}
    if op in {"embed_query", "embed_documents"} and not active_configuration.supports_embeddings:
        raise ValueError("embedding operations are unavailable for this daemon configuration")
    if op == "embed_query":
        text = message.get("text")
        if not isinstance(text, str):
            raise TypeError("embed_query text must be a string")
        # Bounded acquisition (SERVER_BUSY_WAIT_SEC), NOT the unconditional 300s
        # EMBED_LOADER_WAIT_SEC wait: a live-but-busy daemon must answer well inside the
        # client's own timeout, and the one-shared-model invariant (never encode without
        # _model_lock) still holds — _model_ready_for_encode only yields None WITH the lock held.
        with _model_ready_for_encode(
            embed_daemon_files.SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
        ) as busy_state:
            if busy_state is not None:
                return _busy_response(busy_state)
            result_value = active_provider.embed_query(text)
            if result_value is not None:
                _touch_last_embed()
        return {"ok": result_value is not None, "result": result_value}
    if op == "embed_documents":
        raw_texts = message.get("texts")
        if not isinstance(raw_texts, list):
            raise TypeError("embed_documents texts must be a string list")
        texts: list[str] = []
        for item in cast(list[object], raw_texts):
            if not isinstance(item, str):
                raise TypeError("embed_documents texts must be a string list")
            texts.append(item)
        with _model_ready_for_encode(
            embed_daemon_files.SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
        ) as busy_state:
            if busy_state is not None:
                return _busy_response(busy_state)
            documents_result = active_provider.embed_documents(texts)
            if documents_result is not None:
                _touch_last_embed()
        return {"ok": documents_result is not None, "result": documents_result}
    if op == "rerank" and active_configuration.supports_rerank:
        if not isinstance(active_provider, RerankingEmbeddingProvider):
            raise RuntimeError("experimental rerank configuration lacks a reranking provider")
        query = message.get("query")
        raw_documents = message.get("documents")
        if not isinstance(query, str) or not _is_object_list(raw_documents):
            raise TypeError("rerank requires a query string and document string list")
        documents: list[str] = []
        for document in raw_documents:
            if not isinstance(document, str):
                raise TypeError("rerank requires a query string and document string list")
            documents.append(document)
        with _model_ready_for_encode(
            embed_daemon_files.SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
        ) as busy_state:
            if busy_state is not None:
                return _busy_response(busy_state)
            scores = active_provider.rerank(query, documents)
            if scores is not None:
                _touch_last_embed()
        return {"ok": scores is not None, "result": scores}
    if op == "shutdown":
        return {"ok": True, "result": {"stopping": True}}
    raise ValueError(f"unknown embedding daemon operation: {op!r}")


if __name__ == "__main__":
    raise SystemExit(main())
