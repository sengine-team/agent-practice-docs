from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import re
import socket
import threading
import time
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, TypeIs, cast

from agent_practice_docs.core import version
from agent_practice_docs.semantic import daemon_files
from agent_practice_docs.semantic.embedding import server_status
from agent_practice_docs.semantic.embedding.server_status import (
    persist_semantic_error as _persist_semantic_error,
)
from agent_practice_docs.semantic.provider import (
    DaemonConfiguration,
    EmbeddingProvider,
    ModelIdentity,
    RerankingEmbeddingProvider,
)
from agent_practice_docs.semantic.settings import DEFAULT_UNLOAD_SEC, load_semantic_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from agent_practice_docs.semantic.daemon_files import JsonObject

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
    """Adapter that preserves the behavior of the ``embed`` module exactly."""

    def __init__(self) -> None:
        # Client-side daemon configuration only needs the shared model facts above.
        from agent_practice_docs.semantic.embedding import embed

        self._runtime = embed

    @property
    def identity(self) -> ModelIdentity:
        return daemon_files.production_identity()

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
# Disabled during ``serve_tcp()`` so remote TCP/HTTP servers never touch local Unix socket files.
_persist_files_enabled = True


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
        "version": version.__version__,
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
    active_configuration = configuration or daemon_files.default_configuration()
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
        _record_semantic_error(error, path=path, configuration=configuration)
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
        _record_semantic_error(None, path=path, configuration=configuration)
        _persist_status_file(path, configuration=configuration, provider=provider)
        return
    error = provider.last_error() or "semantic embeddings unavailable"
    with _loader_lock:
        _loader_state = "error"
        _loader_error = error
    _record_semantic_error(error, path=path, configuration=configuration)
    _persist_status_file(path, configuration=configuration, provider=provider)


def _mark_unloaded(
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> None:
    """Transition ready -> unloaded and re-arm the loader latch (caller holds ``_model_lock``)."""
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or daemon_files.default_configuration()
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
        "retry_after_sec": daemon_files.SERVER_BUSY_WAIT_SEC,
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
    _active_device_policy = daemon_files.device_policy()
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
    active_configuration = configuration or daemon_files.default_configuration()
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


def _record_semantic_error(
    error: str | None, *, path: Path | None = None, configuration: DaemonConfiguration | None = None
) -> None:
    if _persist_files_enabled:
        _persist_semantic_error(error, path=path, configuration=configuration)


def _persist_status_file(
    path: Path | None = None,
    *,
    configuration: DaemonConfiguration | None = None,
    provider: EmbeddingProvider | None = None,
) -> None:
    if _persist_files_enabled and not _status_shutdown.is_set():
        active_configuration = configuration or daemon_files.default_configuration()
        active_provider = provider or _ProductionEmbeddingProvider()
        server_status.persist_status_file(
            path,
            configuration=active_configuration,
            snapshot=partial(_build_status_snapshot, active_provider),
        )


def _serve_loop(
    server: socket.socket,
    *,
    idle_ttl_sec: float,
    expected_nonce: str | None,
    provider: EmbeddingProvider,
    configuration: DaemonConfiguration,
    path: Path | None,
    tcp: bool,
) -> int:
    last_used = time.monotonic()
    while True:
        idle_for = time.monotonic() - last_used
        if idle_ttl_sec >= 0 and idle_for >= idle_ttl_sec:
            return 0
        server.settimeout(
            0.1 if idle_ttl_sec < 0 else max(0.001, min(0.1, idle_ttl_sec - idle_for))
        )
        try:
            conn, _ = server.accept()
        except TimeoutError:
            continue
        with conn:
            try:
                result = _serve_connection(
                    conn,
                    expected_nonce=expected_nonce,
                    provider=provider,
                    configuration=configuration,
                    path=path,
                    tcp=tcp,
                )
            except OSError:
                continue
        if result == "shutdown":
            return 0
        if result:
            last_used = time.monotonic()


def _start_reaper(
    provider: EmbeddingProvider, configuration: DaemonConfiguration, path: Path | None
) -> tuple[threading.Event, threading.Thread | None]:
    _start_device_policy()
    model_idle_sec = _start_model_idle_budget()
    reaper_stop = threading.Event()
    if model_idle_sec <= 0:
        return reaper_stop, None
    reaper = threading.Thread(
        target=_run_reaper,
        args=(model_idle_sec, reaper_stop, provider, configuration, path),
        name="agent-practice-docs-embed-reaper",
        daemon=True,
    )
    reaper.start()
    return reaper_stop, reaper


def _cleanup_provider(
    provider: EmbeddingProvider, configuration: DaemonConfiguration, path: Path | None
) -> None:
    if not configuration.cleanup_provider_on_stop:
        return
    with _loader_lock:
        loader = _loader_thread
    if loader is not None and loader is not threading.current_thread():
        loader.join()
    with _model_lock:
        provider.unload()
    _mark_unloaded(provider, configuration, path)


def serve(
    path: Path,
    *,
    idle_ttl_sec: float = daemon_files.DEFAULT_IDLE_TTL_SEC,
    expected_nonce: str | None = None,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
) -> int:
    global _persist_files_enabled
    active_configuration = configuration or daemon_files.default_configuration()
    active_provider = provider or _ProductionEmbeddingProvider()
    if active_provider.identity != active_configuration.identity:
        raise ValueError("embedding provider identity does not match daemon configuration")
    daemon_files.prepare_runtime_dir(path.parent)
    daemon_files.remove_stale_socket_or_raise(path)
    _status_shutdown.clear()
    _persist_files_enabled = True
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    reaper_stop, reaper = _start_reaper(active_provider, active_configuration, path)
    heartbeat_stop = threading.Event()
    heartbeat: threading.Thread | None = None
    try:
        old_umask = os.umask(0o177)
        try:
            server.bind(str(path))
        finally:
            os.umask(old_umask)
        path.chmod(0o600)
        server.listen(16)
        _persist_status_file(path, configuration=active_configuration, provider=active_provider)
        heartbeat = threading.Thread(
            target=server_status.run_heartbeat,
            args=(
                heartbeat_stop,
                HEARTBEAT_INTERVAL_SEC,
                partial(
                    _persist_status_file,
                    path,
                    configuration=active_configuration,
                    provider=active_provider,
                ),
            ),
            name="agent-practice-docs-embed-heartbeat",
            daemon=True,
        )
        heartbeat.start()
        return _serve_loop(
            server,
            idle_ttl_sec=idle_ttl_sec,
            expected_nonce=expected_nonce,
            provider=active_provider,
            configuration=active_configuration,
            path=path,
            tcp=False,
        )
    finally:
        _status_shutdown.set()
        reaper_stop.set()
        if reaper is not None:
            reaper.join(timeout=2.0)
        heartbeat_stop.set()
        if heartbeat is not None:
            heartbeat.join(timeout=2.0)
        _cleanup_provider(active_provider, active_configuration, path)
        server.close()
        if path.exists():
            path.unlink()
        status_file = daemon_files.status_file_path(path, configuration=active_configuration)
        try:
            status_file.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:  # pragma: no cover - defensive; keep shutdown resilient
            logger.debug("embed daemon: could not unlink status file %s: %s", status_file, exc)


def serve_tcp(
    host: str,
    port: int,
    *,
    idle_ttl_sec: float = float("inf"),
    expected_nonce: str,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    on_bound: Callable[[tuple[str, int]], None] | None = None,
) -> int:
    """Serve Protocol 4 (line-delimited JSON and HTTP POST) over TCP with shared-token auth."""
    global _persist_files_enabled
    token = expected_nonce.strip()
    if not token:
        raise ValueError("TCP/HTTP listen mode requires a non-empty authentication token")
    active_configuration = configuration or daemon_files.default_configuration()
    active_provider = provider or _ProductionEmbeddingProvider()
    if active_provider.identity != active_configuration.identity:
        raise ValueError("embedding provider identity does not match daemon configuration")
    _status_shutdown.clear()
    previous_persist = _persist_files_enabled
    server: socket.socket | None = None
    reaper_stop: threading.Event | None = None
    reaper: threading.Thread | None = None
    try:
        _persist_files_enabled = False
        server = daemon_files.bind_tcp_socket(host, port)
        reaper_stop, reaper = _start_reaper(active_provider, active_configuration, None)
        if on_bound is not None:
            host_bound, port_bound = server.getsockname()[:2]
            on_bound((str(host_bound), int(port_bound)))
        return _serve_loop(
            server,
            idle_ttl_sec=idle_ttl_sec,
            expected_nonce=token,
            provider=active_provider,
            configuration=active_configuration,
            path=None,
            tcp=True,
        )
    finally:
        _status_shutdown.set()
        if reaper_stop is not None:
            reaper_stop.set()
        if reaper is not None:
            reaper.join(timeout=2.0)
        _cleanup_provider(active_provider, active_configuration, None)
        if server is not None:
            server.close()
        _persist_files_enabled = previous_persist


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the agent-practice-docs embedding daemon.")
    serve_parser = parser.add_subparsers(dest="command", required=True).add_parser("serve")
    target_group = serve_parser.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--socket", type=Path)
    target_group.add_argument("--listen", type=str, help="Bind TCP/HTTP server on HOST:PORT")
    serve_parser.add_argument("--idle-ttl-sec", type=float, default=None)
    serve_parser.add_argument("--nonce")
    serve_parser.add_argument("--token-file", type=Path, help="File containing shared auth token")
    args = parser.parse_args()
    if args.command != "serve":
        return 2
    token = (
        daemon_files.read_token_file(cast("Path", args.token_file))
        if args.token_file is not None
        else cast("str | None", args.nonce)
    )
    if args.listen is not None:
        if token is None:
            env_file = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_TOKEN_FILE", "").strip()
            token = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_TOKEN", "").strip() or (
                daemon_files.read_token_file(Path(env_file).expanduser()) if env_file else None
            )
        if not token:
            parser.error(
                "--listen requires --token-file, --nonce, or AGENT_PRACTICE_DOCS_EMBED_TOKEN[_FILE]"
            )
        host, port = daemon_files.parse_listen_address(cast("str", args.listen))
        ttl = float("inf") if args.idle_ttl_sec is None else cast("float", args.idle_ttl_sec)
        return serve_tcp(host, port, idle_ttl_sec=ttl, expected_nonce=token)
    ttl = (
        daemon_files.idle_ttl_sec()
        if args.idle_ttl_sec is None
        else cast("float", args.idle_ttl_sec)
    )
    return serve(cast("Path", args.socket), idle_ttl_sec=ttl, expected_nonce=token)


def _send_http_response(conn: socket.socket, status: str, response: JsonObject) -> None:
    body = json.dumps(response).encode("utf-8") + b"\n"
    header = (
        f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    with contextlib.suppress(OSError):
        conn.settimeout(SERVER_READ_TIMEOUT_SEC)
        conn.sendall(header + body)


def _serve_http_connection(
    conn: socket.socket,
    request_line: bytes,
    remainder: bytes,
    *,
    deadline: float,
    expected_nonce: str | None,
    provider: EmbeddingProvider,
    configuration: DaemonConfiguration,
) -> bool:
    def _fail(status: str, error: str) -> bool:
        _send_http_response(conn, status, {"ok": False, "error": error})
        return False

    try:
        parts = request_line.rstrip(b"\r").decode("iso-8859-1").split(" ")
        if len(parts) < 2:
            return _fail("400 Bad Request", "malformed HTTP line")
        method, target = parts[0], parts[1]
        header_block, tail = daemon_files.recv_until(
            conn,
            b"\r\n\r\n",
            buf=bytearray(b"\r\n" + remainder),
            max_bytes=daemon_files.MAX_HTTP_HEADER_BYTES,
            deadline=deadline,
            require_marker=True,
        )
        headers = daemon_files.parse_http_headers(header_block)
        auth = headers.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        if method == "GET":
            if target not in {"/status", "/health"}:
                return _fail("404 Not Found", "not found")
            request: JsonObject = {"op": "status"}
        elif method == "POST":
            length = int(headers.get("content-length", "0"))
            if not (0 <= length <= daemon_files.MAX_REQUEST_BYTES):
                return _fail("413 Payload Too Large", "request too large")
            body = daemon_files.recv_exact(conn, length, initial=tail, deadline=deadline)
            request = daemon_files.json_object(json.loads(body.decode("utf-8")))
        else:
            return _fail("405 Method Not Allowed", f"unsupported {method}")
        if request.get("op") == "shutdown":
            raise PermissionError("shutdown is not permitted over remote transport")
        daemon_files.verify_token(
            bearer if bearer is not None else request.get("nonce"), expected_nonce
        )
        response = _handle_request(request, provider, configuration, None)
    except TimeoutError:
        return False
    except Exception as exc:
        return _fail(
            "403 Forbidden" if isinstance(exc, PermissionError) else "400 Bad Request", str(exc)
        )
    _send_http_response(conn, "200 OK", response)
    return True


def _dispatch_json_line(
    line: bytes,
    *,
    expected_nonce: str | None,
    provider: EmbeddingProvider,
    configuration: DaemonConfiguration,
    path: Path | None,
    tcp: bool,
) -> tuple[JsonObject, bool, bool]:
    try:
        request = daemon_files.json_object(json.loads(line.decode("utf-8")))
        if request.get("op") == "shutdown":
            if tcp:
                raise PermissionError("shutdown is not permitted over remote transport")
            if expected_nonce is None:
                raise PermissionError("embedding daemon shutdown requires nonce")
        daemon_files.verify_token(request.get("nonce"), expected_nonce)
        response = _handle_request(request, provider, configuration, path)
    except PermissionError as exc:
        return {"ok": False, "error": str(exc)}, False, False
    except Exception as exc:
        return {"ok": False, "error": str(exc)}, False, not tcp
    is_shutdown = not tcp and response.get("ok") is True and request.get("op") == "shutdown"
    return response, is_shutdown, True


def _serve_connection(
    conn: socket.socket,
    *,
    expected_nonce: str | None = None,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
    tcp: bool = False,
) -> bool | str:
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or daemon_files.default_configuration()
    deadline = time.monotonic() + SERVER_READ_TIMEOUT_SEC
    try:
        if tcp:
            line, remainder = daemon_files.recv_until(
                conn,
                b"\n",
                buf=bytearray(),
                max_bytes=daemon_files.MAX_REQUEST_BYTES,
                deadline=deadline,
            )
            if re.match(rb"^[A-Z]+ \S+ HTTP/\d", line):
                return _serve_http_connection(
                    conn,
                    line,
                    remainder,
                    deadline=deadline,
                    expected_nonce=expected_nonce,
                    provider=active_provider,
                    configuration=active_configuration,
                )
        else:
            daemon_files.verify_peer_uid(conn)
            line = daemon_files.read_line_limited(
                conn,
                max_bytes=daemon_files.MAX_REQUEST_BYTES,
                timeout_sec=SERVER_READ_TIMEOUT_SEC,
                discard_after_limit=daemon_files.MAX_REQUEST_BYTES,
            )
    except TimeoutError:
        return False
    except Exception as exc:
        _send_response(conn, {"ok": False, "error": str(exc)})
        return False
    if not line:
        return False
    response, is_shutdown, handled = _dispatch_json_line(
        line,
        expected_nonce=expected_nonce,
        provider=active_provider,
        configuration=active_configuration,
        path=path,
        tcp=tcp,
    )
    _send_response(conn, response)
    return "shutdown" if is_shutdown else handled


def _send_response(conn: socket.socket, response: JsonObject) -> None:
    with contextlib.suppress(OSError):
        conn.settimeout(SERVER_READ_TIMEOUT_SEC)
        conn.sendall(json.dumps(response).encode("utf-8") + b"\n")


def _handle_request(
    message: JsonObject,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> JsonObject:
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or daemon_files.default_configuration()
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
            daemon_files.SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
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
        for item in cast("list[object]", raw_texts):
            if not isinstance(item, str):
                raise TypeError("embed_documents texts must be a string list")
            texts.append(item)
        with _model_ready_for_encode(
            daemon_files.SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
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
            daemon_files.SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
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
