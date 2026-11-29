from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import logging
import os
import random
import secrets
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, TypeIs, cast

from docgraph import search_budget
from docgraph.embed_provider import (
    PRODUCTION_DIM,
    PRODUCTION_MODEL_ID,
    PRODUCTION_PINNED_REVISION,
    DaemonConfiguration,
    EmbeddingProvider,
    ModelIdentity,
    RerankingEmbeddingProvider,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence

logger = logging.getLogger(__name__)

# Bumped to "3" for the side-effect-free wire contract: ``status`` became a pure read (it no
# longer loads the model) and the new ``ensure`` op is the sole loader kick. A pre-bump ("2")
# client polled ``status`` expecting it to start the load, so the two must not rendezvous — the
# digest partition leaves a stale-protocol daemon to idle-exit rather than serving a client that
# would never see the model load. (The "2" bump was the socket-identity digest change: normalized
# device policy + the DOCGRAPH_EMBED_SOCKET_ID pin.)
# Bumped to "4" for the busy-reply wire contract: a slow-loading embed op now answers within
# SERVER_BUSY_WAIT_SEC with an honest ``{"ok": False, "busy": True, ...}`` envelope instead of
# holding the connection open for up to EMBED_LOADER_WAIT_SEC, and ``_request_once`` returns a
# small result object instead of collapsing every non-ok reply to bare ``None``. A pre-bump ("3")
# client cannot parse a busy envelope and would misread it as an empty response, so the two must
# not rendezvous — the digest partition leaves a stale-protocol daemon to idle-exit rather than
# serving a client that would never understand a busy reply.
PROTOCOL_VERSION = "4"
DEFAULT_IDLE_TTL_SEC = 300.0
STARTUP_TIMEOUT_SEC = 30.0
CLIENT_REQUEST_TIMEOUT_SEC = 30.0
SERVER_READ_TIMEOUT_SEC = 5.0
DAEMON_CONTROL_TIMEOUT_SEC = 2.0
# Bound for an embed op to wait on the background model loader; > a cold load so the one
# shared model can finish loading instead of the op racing an unfinished load.
EMBED_LOADER_WAIT_SEC = 300.0
# Server-side budget for one embed op to (a) acquire _model_lock and (b) see the loader reach
# a terminal state, split across both waits. Bounds the connection well inside a client's
# request timeout so a client that gives up sees an honest busy reply instead of a live socket
# that never answers — the production failure this file fixes.
SERVER_BUSY_WAIT_SEC = 2.0
# Size-scaled client socket-read budget for one embed_query/embed_documents frame:
# clamp(BASE + bytes/BYTES_PER_SEC, MIN, MAX). A flat CLIENT_REQUEST_TIMEOUT_SEC starved a
# large document batch into a false "busy" classification; control ops (status/ensure/shutdown)
# keep the flat timeout since their frames never scale with a document batch.
EMBED_REQUEST_BASE_SEC = 15.0
EMBED_REQUEST_BYTES_PER_SEC = 8192.0
EMBED_REQUEST_MIN_SEC = 30.0
EMBED_REQUEST_MAX_SEC = 300.0
# Overall wall-clock budget for a client's busy-retry loop (sleep-and-retry on a busy daemon
# reply, with exponential backoff and jitter) before giving up and raising DaemonBusyError.
# Documents get the long budget: an index build is background work and would rather wait than
# lose a group. A QUERY does not, because embed_query sits on the interactive search path and a
# ten-minute hang there is worse than a lexical answer — the caller degrades to BM25 instead.
EMBED_REQUEST_DEADLINE_SEC = 600.0
EMBED_QUERY_DEADLINE_SEC = 60.0
# Ceiling on one busy-retry backoff sleep. Without it the doubling reaches ~17 minutes by the
# tenth attempt, so a single sleep would overshoot the deadline it is meant to respect.
BUSY_RETRY_MAX_SLEEP_SEC = 30.0
# Timeout for probe_embedding()'s single no-retry embed_query round trip.
PROBE_TIMEOUT_SEC = 10.0
MAX_REQUEST_BYTES = 1_048_576
MAX_RESPONSE_BYTES = 67_108_864
MAX_METADATA_BYTES = 16_384

# Status-file heartbeat cadence and the observer-side staleness threshold. The daemon only
# WRITES the status file (an initial ``idle`` at listen, every loader transition, and a dedicated
# heartbeat thread that refreshes ``written_at`` every HEARTBEAT_INTERVAL_SEC in ALL modes).
# STATUS_STALE_SEC has NO daemon-side reader — it is the window a host-side observer uses to judge
# ``now - written_at`` as "the daemon died". Kept > a couple heartbeat intervals so a live daemon
# actively encoding (which never blocks the lock-free heartbeat) never reads as stale.
HEARTBEAT_INTERVAL_SEC = 2.0
STATUS_STALE_SEC = 6.0

type JsonObject = dict[str, object]


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _production_identity() -> ModelIdentity:
    """Describe the unchanged sentence-transformers provider behind protocol 4."""
    return ModelIdentity(
        model_id=PRODUCTION_MODEL_ID,
        revision=PRODUCTION_PINNED_REVISION or "latest",
        artifact_sha256=None,
        artifact_format="sentence-transformers",
        dimensions=PRODUCTION_DIM,
        preprocessing="normalize_embeddings=true",
    )


class _ProductionEmbeddingProvider:
    """Adapter that preserves the original ``docgraph.embed`` behavior exactly."""

    def __init__(self) -> None:
        # Client-side daemon configuration only needs the shared model facts above.
        from docgraph import embed

        self._runtime = embed

    @property
    def identity(self) -> ModelIdentity:
        return _production_identity()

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


def _production_command(socket_target: Path, idle_ttl_sec: float, nonce: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "docgraph.embed_daemon",
        "serve",
        "--socket",
        str(socket_target),
        "--idle-ttl-sec",
        str(idle_ttl_sec),
        "--nonce",
        nonce,
    ]


def _default_configuration() -> DaemonConfiguration:
    """Return the legacy protocol-4 configuration without changing its socket identity."""
    device_component = "pinned" if _socket_id_pinned() else _device_policy()
    return DaemonConfiguration(
        identity=_production_identity(),
        protocol_version=PROTOCOL_VERSION,
        socket_partition=_socket_identity(),
        device_component=device_component,
        command_builder=_production_command,
    )


def _socket_path_for_configuration(configuration: DaemonConfiguration) -> Path:
    """Resolve a configuration without changing legacy zero-argument socket callers."""
    if configuration == _default_configuration():
        return socket_path()
    return socket_path(configuration)


class DaemonUnavailableError(RuntimeError):
    """The embedding daemon could not be started or contacted at all (empty)."""


class DaemonBusyError(RuntimeError):
    """The embedding daemon socket is alive but did not answer the request (busy)."""


class DaemonRequestTooLargeError(ValueError):
    """An outbound daemon frame cannot fit within the protocol request bound."""


@dataclass(frozen=True, slots=True)
class _RequestOutcome:
    """The parsed result of one ``_request_once`` round trip, replacing the old contract where
    every non-ok reply (busy, error, or an empty line) collapsed to bare ``None`` — discarding
    the daemon's own error text and making a busy signal unreachable by any caller.

    Exactly one of the following describes a given instance: ``ok`` true carries ``result``;
    ``busy`` true carries ``retry_after_sec`` and ``state`` (a live daemon that cannot answer
    yet, not a failure); otherwise ``error`` carries the daemon's own error text, or a
    client-side reason when the socket produced no parseable envelope at all.
    """

    ok: bool
    result: object | None = None
    busy: bool = False
    retry_after_sec: float | None = None
    state: str | None = None
    error: str | None = None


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

# Set in ``serve()``'s teardown before the status file is unlinked, so a loader thread that
# completes AFTER shutdown cannot resurrect the file (it would otherwise leave a stale
# ``ready`` snapshot behind a clean exit). Checked at the top of ``_persist_status_file``.
_status_shutdown = threading.Event()


def _loader_snapshot() -> tuple[str, str | None]:
    with _loader_lock:
        return _loader_state, _loader_error


def _device_policy() -> str:
    """Requested device policy (auto|cuda|cpu) from env — torch-free, safe when cold."""
    raw = os.environ.get("DOCGRAPH_EMBED_DEVICE", "auto").strip().lower()
    if raw in {"auto", "cuda", "cpu"}:
        return raw
    return "auto"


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
        "device_policy": _device_policy(),
        "model_revision": active_provider.model_revision() if resident else "unknown",
        "last_embed_age_sec": (time.monotonic() - last) if last is not None else None,
        "degraded_reason": _loader_degraded_reason if resident else None,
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
    active_configuration = configuration or _default_configuration()
    global _loader_thread, _loader_state
    with _loader_lock:
        if _loader_thread is not None:
            # Live thread => still loading; dead thread => ready/error sticky until unload re-arms.
            return
        _loader_state = "loading"
        thread = threading.Thread(
            target=_run_loader,
            args=(active_provider, active_configuration, path),
            name="docgraph-embed-loader",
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
    active_configuration = configuration or _default_configuration()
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
    return {"ok": False, "busy": True, "state": state, "retry_after_sec": SERVER_BUSY_WAIT_SEC}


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


_DEFAULT_MODEL_IDLE_SEC = 900.0


def _model_idle_sec() -> float:
    """Idle budget (seconds) before the model is unloaded from the device.

    Defaults to 900s (15 min) so an idle daemon frees VRAM without exiting; set
    ``DOCGRAPH_EMBED_MODEL_IDLE_SEC=0`` to keep the model resident for the process lifetime.
    """
    raw = os.environ.get("DOCGRAPH_EMBED_MODEL_IDLE_SEC")
    if raw is None:
        return _DEFAULT_MODEL_IDLE_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning(
            "embed daemon: unparseable DOCGRAPH_EMBED_MODEL_IDLE_SEC=%r — using default %.0fs "
            "(set '0' to keep the model resident)",
            raw,
            _DEFAULT_MODEL_IDLE_SEC,
        )
        return _DEFAULT_MODEL_IDLE_SEC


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
    active_configuration = configuration or _default_configuration()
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


def _semantic_error_path(path: Path | None = None) -> Path:
    target = path or socket_path()
    return target.with_name(f"{target.name}.semantic-error")


def _persist_semantic_error(
    error: str | None,
    *,
    path: Path | None = None,
    configuration: DaemonConfiguration | None = None,
) -> None:
    """Persist (or clear) the daemon's last semantic error for lightweight, no-torch reads."""
    try:
        target = path or (
            socket_path()
            if configuration is None
            else _socket_path_for_configuration(configuration)
        )
        marker = _semantic_error_path(target)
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
        os.write(fd, error.encode("utf-8", errors="replace")[:MAX_METADATA_BYTES])
    finally:
        os.close(fd)


def _status_file_path(
    path: Path | None = None, *, configuration: DaemonConfiguration | None = None
) -> Path:
    """Sibling of the socket, like ``.meta`` / ``.semantic-error`` (cf. ``_semantic_error_path``)."""
    target = path or (
        socket_path() if configuration is None else _socket_path_for_configuration(configuration)
    )
    return target.with_name(f"{target.name}.status.json")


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
    active_configuration = configuration or _default_configuration()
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
    active_configuration = configuration or _default_configuration()
    active_provider = provider or _ProductionEmbeddingProvider()
    if _status_shutdown.is_set():
        return
    try:
        socket_target = path or _socket_path_for_configuration(active_configuration)
    except OSError as exc:  # pragma: no cover - defensive; socket_path rarely raises
        logger.debug("embed daemon: could not resolve status file path: %s", exc)
        return
    status_path = _status_file_path(socket_target, configuration=active_configuration)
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


def read_semantic_error(path: Path | None = None) -> str | None:
    """Read the daemon's persisted last semantic error without importing torch or spawning.

    Returns None when semantic is explicitly disabled, when no error has been recorded,
    or when the marker is STALE. A marker older than the daemon idle-TTL is stale: the
    daemon that wrote it has since exited (it lives at most one idle-TTL without use) and
    a later lexical-only reindex never refreshes it, so it must self-heal rather than keep
    surfacing a transient error through ``status``.
    """
    if os.environ.get("DOCGRAPH_DISABLE_SEMANTIC") == "1":
        return None
    try:
        marker = _semantic_error_path(path)
    except OSError:
        return None
    try:
        marker_stat = marker.stat()
    except OSError:
        return None
    if time.time() - marker_stat.st_mtime > _idle_ttl_sec():
        return None  # stale: predates the writing daemon's lifetime
    try:
        data = marker.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    data = data.strip()
    return data or None


def socket_path(configuration: DaemonConfiguration | None = None) -> Path:
    active_configuration = configuration or _default_configuration()
    parent = _socket_dir()
    # A pinned SOCKET_ID subsumes both the install identity and the device policy: every
    # container with the same token rendezvous on one daemon regardless of install path OR
    # requested device (the daemon serves whatever device it loaded; a client whose policy
    # differs is warned, not split onto a separate socket). Model/revision/dim still partition,
    # since those change the vectors themselves.
    key = "|".join(
        [
            str(_uid()),
            active_configuration.device_component,
            active_configuration.identity.model_id,
            active_configuration.identity.revision,
            str(active_configuration.identity.dimensions),
            active_configuration.protocol_version,
            active_configuration.socket_partition,
        ]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return parent / f"embed-{digest}.sock"


def _socket_id_pinned() -> bool:
    return bool(os.environ.get("DOCGRAPH_EMBED_SOCKET_ID", "").strip())


def _socket_identity() -> str:
    """The per-install component of the socket digest.

    Defaults to ``_install_identity()`` (source path + interpreter), which makes containers
    with different install layouts land on different sockets. Set ``DOCGRAPH_EMBED_SOCKET_ID``
    to an explicit shared token to pin the rendezvous name across containers regardless of
    install path — every sharer sets the SAME value and the same uid.
    """
    explicit = os.environ.get("DOCGRAPH_EMBED_SOCKET_ID", "").strip()
    return f"id:{explicit}" if explicit else _install_identity()


def _connect_only() -> bool:
    """Client role that never spawns a daemon: connect to a shared owner or degrade honestly."""
    return os.environ.get("DOCGRAPH_EMBED_CONNECT_ONLY") == "1"


def _connect_wait_sec() -> float:
    """How long a connect-only client polls for a mid-boot owner socket; 0 = check once."""
    raw = os.environ.get("DOCGRAPH_EMBED_CONNECT_WAIT_SEC")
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
    if _can_connect(target):
        return
    wait = _connect_wait_sec()
    if wait > 0:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if _can_connect(target):
                return
            search_budget.sleep(0.05)
        if _can_connect(target):
            return
    raise DaemonUnavailableError("connect-only: daemon not reachable")


def ensure_daemon(
    path: Path | None = None, *, configuration: DaemonConfiguration | None = None
) -> None:
    search_budget.check()
    active_configuration = configuration or _default_configuration()
    target = path or _socket_path_for_configuration(active_configuration)
    if _connect_only():
        _ensure_connect_only(target)
        return

    import fcntl

    _prepare_runtime_dir(target.parent)
    if _can_connect(target):
        return

    lock_path = target.with_suffix(".lock")
    with _open_private_lock(lock_path) as lock_file:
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
            if _can_connect(target):
                return
            # Capture the recorded pid before stale cleanup may remove the metadata file.
            _pid_to_reap: int | None = None
            try:
                _pid_to_reap = _read_metadata(target).pid
            except Exception:
                pass
            if _lstat(target) is None:
                _remove_stale_metadata_or_raise(target)
            _remove_stale_socket_or_raise(target)
            # Reap any zombie left by the previous daemon before spawning a replacement.
            _reap_recorded_daemon(_pid_to_reap)
            nonce = secrets.token_urlsafe(32)
            env = dict(os.environ)
            env["DOCGRAPH_EMBED_DAEMON"] = "1"
            env["DOCGRAPH_SEMANTIC_MODE"] = "inproc"
            command = active_configuration.command_for(target, _idle_ttl_sec(), nonce)
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            _write_metadata(
                target,
                nonce=nonce,
                pid=getattr(process, "pid", None),
                command=command,
            )
            _wait_for_socket(target, STARTUP_TIMEOUT_SEC)
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _embed_request_max_sec() -> float:
    """Upper clamp for the size-scaled embed-request client budget; env-overridable."""
    raw = os.environ.get("DOCGRAPH_EMBED_REQUEST_MAX_SEC")
    if raw is None:
        return EMBED_REQUEST_MAX_SEC
    try:
        return max(EMBED_REQUEST_MIN_SEC, float(raw))
    except ValueError:
        logger.warning(
            "embed daemon: unparseable DOCGRAPH_EMBED_REQUEST_MAX_SEC=%r — using default %.0fs",
            raw,
            EMBED_REQUEST_MAX_SEC,
        )
        return EMBED_REQUEST_MAX_SEC


def _embed_request_deadline_sec() -> float:
    """Overall wall-clock budget for a document client's busy-retry loop; env-overridable."""
    raw = os.environ.get("DOCGRAPH_EMBED_REQUEST_DEADLINE_SEC")
    if raw is None:
        return EMBED_REQUEST_DEADLINE_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning(
            "embed daemon: unparseable DOCGRAPH_EMBED_REQUEST_DEADLINE_SEC=%r — using "
            "default %.0fs",
            raw,
            EMBED_REQUEST_DEADLINE_SEC,
        )
        return EMBED_REQUEST_DEADLINE_SEC


def _embed_query_deadline_sec() -> float:
    """Overall busy-retry budget for a single query embedding; env-overridable.

    Deliberately far shorter than the document budget. ``embed_query`` runs on the interactive
    search path, where waiting ten minutes for a busy daemon is worse than returning the BM25
    result the caller already has.
    """
    raw = os.environ.get("DOCGRAPH_EMBED_QUERY_DEADLINE_SEC")
    if raw is None:
        return EMBED_QUERY_DEADLINE_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning(
            "embed daemon: unparseable DOCGRAPH_EMBED_QUERY_DEADLINE_SEC=%r — using default %.0fs",
            raw,
            EMBED_QUERY_DEADLINE_SEC,
        )
        return EMBED_QUERY_DEADLINE_SEC


def _client_deadline_sec(op: str) -> float:
    """Busy-retry budget for one op: short for a query, long for a document batch."""
    return _embed_query_deadline_sec() if op == "embed_query" else _embed_request_deadline_sec()


def _embed_request_timeout_sec(frame_bytes: int) -> float:
    """Size-scaled client socket-read budget for one already-encoded embed frame."""
    scaled = EMBED_REQUEST_BASE_SEC + frame_bytes / EMBED_REQUEST_BYTES_PER_SEC
    return min(max(scaled, EMBED_REQUEST_MIN_SEC), _embed_request_max_sec())


def _client_timeout_sec(op: str, message: JsonObject, *, nonce: str | None) -> float:
    """Per-request client timeout: size-scaled for embed ops, flat for control ops.

    Control ops (``status``/``ensure``/``shutdown``) never carry a document batch, so they
    keep the flat ``CLIENT_REQUEST_TIMEOUT_SEC`` that bounded every request before this change.
    """
    if op not in {"embed_query", "embed_documents"}:
        return CLIENT_REQUEST_TIMEOUT_SEC
    return _embed_request_timeout_sec(len(_encode_request(message, nonce=nonce)))


def _busy_retry_sleep_sec(attempt: int, retry_after_sec: float | None) -> float:
    """Backoff delay before retrying a busy embed request.

    ``retry_after_sec`` (the daemon's own busy hint, normally ``SERVER_BUSY_WAIT_SEC``) seeds
    the first retry; each further attempt doubles it. Jitter is required, not cosmetic:
    ``_model_lock`` is a plain ``threading.Lock`` with no fairness guarantee, so lockstep
    retries from many containers would starve a long document batch behind short queries.
    """
    base = retry_after_sec if retry_after_sec is not None else SERVER_BUSY_WAIT_SEC
    backoff = min(base * (2 ** (attempt - 1)), BUSY_RETRY_MAX_SLEEP_SEC)
    return backoff + backoff * random.uniform(0.0, 0.5)


def _send_embed_frame(
    path: Path,
    message: JsonObject,
    *,
    nonce: str | None,
    timeout_sec: float,
    deadline_sec: float,
    started: float,
) -> object | None:
    """Send one embed frame, retrying a busy daemon with backoff and jitter until
    ``deadline_sec`` (wall-clock seconds since ``started``) elapses.

    A busy reply is not a failure: the daemon is alive and asked for patience. A transport
    error (dead or unreachable socket) is NOT handled here — it propagates to the caller's
    existing dead-socket respawn-and-retry path unchanged.
    """
    busy_responses = 0
    while True:
        search_budget.check()
        elapsed = time.monotonic() - started
        if elapsed >= deadline_sec:
            raise DaemonBusyError(
                f"embedding daemon is busy: {elapsed:.1f}s elapsed across {busy_responses} "
                "busy responses"
            )
        remaining = deadline_sec - elapsed
        outcome = _request_once(
            path,
            message,
            nonce=nonce,
            timeout_sec=search_budget.remaining_timeout(min(timeout_sec, remaining)),
        )
        search_budget.check()
        if outcome.ok:
            return outcome.result
        if not outcome.busy:
            return None
        busy_responses += 1
        elapsed = time.monotonic() - started
        if elapsed >= deadline_sec:
            raise DaemonBusyError(
                f"embedding daemon is busy: {elapsed:.1f}s elapsed across {busy_responses} "
                "busy responses"
            )
        # Never sleep past the deadline this loop exists to respect.
        remaining = deadline_sec - elapsed
        search_budget.sleep(
            min(_busy_retry_sleep_sec(busy_responses, outcome.retry_after_sec), remaining)
        )


def request(op: str, payload: JsonObject) -> object | None:
    search_budget.check()
    path = socket_path()
    try:
        ensure_daemon(path)
    except search_budget.SearchDeadlineExceeded:
        raise
    except Exception as exc:
        raise DaemonUnavailableError(f"embedding daemon could not be started: {exc}") from exc
    message: JsonObject = {"op": op, **payload}
    try:
        nonce = _read_metadata(path).nonce
    except Exception:
        return None
    timeout_sec = _client_timeout_sec(op, message, nonce=nonce)
    deadline_sec = _client_deadline_sec(op)
    started = time.monotonic()
    try:
        return _send_embed_frame(
            path,
            message,
            nonce=nonce,
            timeout_sec=timeout_sec,
            deadline_sec=deadline_sec,
            started=started,
        )
    except search_budget.SearchDeadlineExceeded:
        raise
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        search_budget.check()
        # An alive (connectable) socket that fails the request is BUSY, not empty — surface
        # it as DaemonBusyError so callers do not collapse a mid-load daemon to "no result".
        if _can_connect(path):
            raise DaemonBusyError(f"embedding daemon is not responding: {exc}") from exc
        # Socket is dead: try a single respawn + retry; a still-dead socket is unavailable.
        try:
            ensure_daemon(path)
        except search_budget.SearchDeadlineExceeded:
            raise
        except Exception as respawn_exc:
            raise DaemonUnavailableError(
                f"embedding daemon could not be restarted: {respawn_exc}"
            ) from respawn_exc
        try:
            nonce = _read_metadata(path).nonce
            return _send_embed_frame(
                path,
                message,
                nonce=nonce,
                timeout_sec=timeout_sec,
                deadline_sec=deadline_sec,
                started=started,
            )
        except search_budget.SearchDeadlineExceeded:
            raise
        except (OSError, ValueError, json.JSONDecodeError):
            search_budget.check()
            return None


def _encode_request(message: JsonObject, *, nonce: str | None) -> bytes:
    outbound = dict(message)
    if nonce is not None:
        outbound["nonce"] = nonce
    return json.dumps(outbound).encode("utf-8") + b"\n"


def _document_request_batches(
    texts: Sequence[str], *, nonce: str | None, start_index: int = 0
) -> list[list[str]]:
    raw_limit = os.environ.get("DOCGRAPH_EMBED_DOCUMENT_BATCH_SIZE")
    document_limit = int(raw_limit) if raw_limit is not None else None
    if document_limit is not None and document_limit <= 0:
        raise ValueError("DOCGRAPH_EMBED_DOCUMENT_BATCH_SIZE must be a positive integer")
    empty_message: JsonObject = {"op": "embed_documents", "texts": []}
    empty_frame_size = len(_encode_request(empty_message, nonce=nonce))
    list_separator_size = len(b", ")
    batch_size = empty_frame_size
    current_batch: list[str] = []
    batches: list[list[str]] = []

    for index, text in enumerate(texts, start=start_index):
        if current_batch and document_limit is not None and len(current_batch) >= document_limit:
            batches.append(current_batch)
            current_batch = []
            batch_size = empty_frame_size
        encoded_text_size = len(json.dumps(text).encode("utf-8"))
        separator_size = list_separator_size if current_batch else 0
        candidate_size = batch_size + separator_size + encoded_text_size
        if candidate_size > MAX_REQUEST_BYTES:
            if not current_batch:
                raise DaemonRequestTooLargeError(
                    f"embedding daemon document at index {index} needs {candidate_size} bytes; "
                    f"maximum request is {MAX_REQUEST_BYTES} bytes"
                )
            message: JsonObject = {"op": "embed_documents", "texts": current_batch}
            if len(_encode_request(message, nonce=nonce)) > MAX_REQUEST_BYTES:
                raise RuntimeError("embedding daemon document batch exceeds request bound")
            batches.append(current_batch)
            singleton_size = empty_frame_size + encoded_text_size
            if singleton_size > MAX_REQUEST_BYTES:
                raise DaemonRequestTooLargeError(
                    f"embedding daemon document at index {index} needs {singleton_size} bytes; "
                    f"maximum request is {MAX_REQUEST_BYTES} bytes"
                )
            current_batch = [text]
            batch_size = singleton_size
            continue
        current_batch.append(text)
        batch_size = candidate_size

    if current_batch:
        message = {"op": "embed_documents", "texts": current_batch}
        if len(_encode_request(message, nonce=nonce)) > MAX_REQUEST_BYTES:
            raise RuntimeError("embedding daemon document batch exceeds request bound")
        batches.append(current_batch)
    return batches


def request_document_embeddings(texts: Sequence[str]) -> list[object] | None:
    """Request ordered document vectors without ever returning a partial result."""
    search_budget.check()
    pending_texts = list(texts)
    if not pending_texts:
        return []

    path = socket_path()
    try:
        ensure_daemon(path)
    except search_budget.SearchDeadlineExceeded:
        raise
    except Exception as exc:
        raise DaemonUnavailableError(f"embedding daemon could not be started: {exc}") from exc
    try:
        nonce = _read_metadata(path).nonce
    except Exception:
        return None

    deadline_sec = _embed_request_deadline_sec()
    started = time.monotonic()
    completed: list[object] = []
    pending_start_index = 0
    recovered = False
    while pending_texts:
        batches = _document_request_batches(
            pending_texts,
            nonce=nonce,
            start_index=pending_start_index,
        )
        consumed = 0
        retry_with_replacement_nonce = False
        for batch in batches:
            search_budget.check()
            message: JsonObject = {"op": "embed_documents", "texts": batch}
            timeout_sec = _client_timeout_sec("embed_documents", message, nonce=nonce)
            try:
                result = _send_embed_frame(
                    path,
                    message,
                    nonce=nonce,
                    timeout_sec=timeout_sec,
                    deadline_sec=deadline_sec,
                    started=started,
                )
            except search_budget.SearchDeadlineExceeded:
                raise
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                search_budget.check()
                if _can_connect(path):
                    raise DaemonBusyError(f"embedding daemon is not responding: {exc}") from exc
                if recovered:
                    return None
                recovered = True
                pending_texts = pending_texts[consumed:]
                pending_start_index += consumed
                try:
                    ensure_daemon(path)
                except search_budget.SearchDeadlineExceeded:
                    raise
                except Exception as recovery_exc:
                    raise DaemonUnavailableError(
                        f"embedding daemon could not be restarted: {recovery_exc}"
                    ) from recovery_exc
                try:
                    nonce = _read_metadata(path).nonce
                except Exception:
                    return None
                retry_with_replacement_nonce = True
                break
            if not isinstance(result, list):
                return None
            batch_result = cast(list[object], result)
            if len(batch_result) != len(batch):
                return None
            completed.extend(batch_result)
            consumed += len(batch)
        if not retry_with_replacement_nonce:
            return completed
    return completed


_PROBE_TEXT = "docgraph embed daemon probe"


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

    path = socket_path()
    try:
        nonce = _read_metadata(path).nonce
    except Exception as exc:
        return _result(ok=False, error=f"embedding daemon metadata is unavailable: {exc}")
    message: JsonObject = {"op": "embed_query", "text": _PROBE_TEXT}
    try:
        outcome = _request_once(path, message, nonce=nonce, timeout_sec=timeout_sec)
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
        "device_policy": _device_policy(),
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

    ``spawn`` resolves from ``DOCGRAPH_EMBED_CONNECT_ONLY`` when ``None`` (connect-only => no
    spawn). ``spawn=True`` starts the daemon if needed, then polls ``status`` to ready/error
    within ``timeout_sec`` (kicking the background loader). ``spawn=False`` waits for the socket
    per connect-only rules and polls, but never spawns. Returns the final status object (or a
    synthesized ``{"state": "unavailable", ...}`` when the daemon cannot be reached).
    """
    if spawn is None:
        spawn = not _connect_only()
    target = socket_path()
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

    Only reachable when a shared rendezvous is pinned via ``DOCGRAPH_EMBED_SOCKET_ID`` (otherwise
    a differing policy lands on a different socket and never connects). The daemon serves correct
    vectors regardless, so this surfaces a config smell without breaking a working share.
    """
    if status.get("state") not in {"ready", "loading"}:
        return
    daemon_policy = status.get("device_policy")
    requested = _device_policy()
    if isinstance(daemon_policy, str) and daemon_policy != requested:
        logger.warning(
            "embed daemon device policy %r differs from this client's requested %r; "
            "using the shared daemon as-is (set DOCGRAPH_EMBED_DEVICE to match, or clear "
            "DOCGRAPH_EMBED_SOCKET_ID to isolate)",
            daemon_policy,
            requested,
        )


def daemon_status(path: Path | None = None) -> JsonObject:
    target = path or socket_path()
    metadata_path = _metadata_path(target)
    socket_stat = _lstat(target)
    metadata_stat = _lstat(metadata_path)
    connectable = _can_connect(target) if socket_stat is not None else False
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
        metadata = _read_metadata(target)
    except Exception as exc:
        status["metadata_error"] = str(exc)
        return status
    status["has_nonce"] = metadata.nonce is not None
    status["pid"] = metadata.pid
    binding_error = _metadata_binding_error(metadata, target) if metadata_stat is not None else None
    if binding_error is not None:
        status["metadata_binding_error"] = binding_error
    if _connect_only():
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
    pid_alive = _pid_is_alive(metadata.pid)
    status["pid_alive"] = pid_alive
    if metadata.command is not None:
        actual_command = _process_command(metadata.pid)
        command_matches = actual_command == metadata.command
        status["command_matches"] = command_matches
        if binding_error is None:
            status["running"] = connectable or (pid_alive and command_matches)
    return status


def loader_status(path: Path | None = None) -> JsonObject:
    """Read the existing daemon's loader state.

    Never spawns the daemon, never loads the model, never removes stale sockets or
    metadata, and never kills anything. It is not a zero-filesystem-write read: resolving
    the default socket path can create/chmod the runtime directory, and probing the
    connection can chmod a non-private socket to ``0o600``. Any failure along the way
    (including a runtime directory the caller cannot use) degrades to an ``unavailable``
    status instead of raising.
    """
    try:
        target = path or socket_path()
        if not _can_connect(target):
            return _unavailable_status("embedding daemon socket is not connectable")
        metadata = _read_metadata(target)
        binding_error = _metadata_binding_error(metadata, target)
        if binding_error is not None:
            return _unavailable_status(binding_error)
        if metadata.nonce is None:
            return _unavailable_status("embedding daemon metadata has no nonce")
        outcome = _request_once(target, {"op": "status"}, nonce=metadata.nonce)
    except (OSError, TypeError, UnicodeError, ValueError) as exc:
        return _unavailable_status(f"embedding daemon status is unavailable: {exc}")
    if not outcome.ok:
        reason = outcome.error or "embedding daemon returned invalid status"
        return _unavailable_status(reason)
    if not isinstance(outcome.result, dict):
        return _unavailable_status("embedding daemon returned invalid status")
    return cast(JsonObject, outcome.result)


def stop_daemon(
    path: Path | None = None,
    *,
    timeout_sec: float = DAEMON_CONTROL_TIMEOUT_SEC,
) -> JsonObject:
    target = path or socket_path()
    if _connect_only():
        # A connect-only client does not own the shared daemon and does not share its PID
        # namespace; refuse before poking any recorded pid (see kill_daemon for the os.kill hazard).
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
        metadata = _read_metadata(target)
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
        outcome = _request_once(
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
        ack = _json_object(outcome.result)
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
    target = path or socket_path()
    if _connect_only():
        # Never signal a recorded pid from a connect-only client: that pid belongs to the owner's
        # PID namespace and could name an unrelated local process here. Owner-only, refuse early.
        return {
            "ok": False,
            "killed": False,
            "reason": "connect-only client: the shared daemon is owner-only (kill it in the owner)",
        }
    before = daemon_status(target)
    try:
        metadata = _read_metadata(target)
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
    if not _pid_is_alive(metadata.pid):
        stale_cleanup_error: str | None = None
        try:
            if _lstat(target) is None:
                _remove_stale_metadata_or_raise(target)
            else:
                _remove_stale_socket_or_raise(target)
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
    if not _recorded_daemon_is_alive(metadata):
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
            if _lstat(target) is None:
                _remove_stale_metadata_or_raise(target)
            else:
                _remove_stale_socket_or_raise(target)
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
    ``docgraph_status``) so an idle-TTL exit does not leave a zombie until the next
    ``ensure_daemon`` or ``daemon_status`` call.

    No-op for a connect-only client. The recorded pid belongs to the owner's PID
    namespace, so waiting on that number here could reap a real child this process
    spawned, taking it from asyncio's SIGCHLD watcher. A client has no daemon child to
    reap anyway: only the owner can leave one behind. ``daemon_status`` skips the same
    pid work for the same reason.
    """
    if _connect_only():
        return
    try:
        pid = _read_metadata(socket_path()).pid
    except Exception:
        return
    _reap_recorded_daemon(pid)


def serve(
    path: Path,
    *,
    idle_ttl_sec: float = DEFAULT_IDLE_TTL_SEC,
    expected_nonce: str | None = None,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
) -> int:
    active_configuration = configuration or _default_configuration()
    active_provider = provider or _ProductionEmbeddingProvider()
    if active_provider.identity != active_configuration.identity:
        raise ValueError("embedding provider identity does not match daemon configuration")
    _prepare_runtime_dir(path.parent)
    _remove_stale_socket_or_raise(path)
    # Fresh teardown latch for this serve run (module-level; a prior serve in the same process
    # may have left it set).
    _status_shutdown.clear()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    last_used = time.monotonic()
    # Model-idle reaper: the ONLY new thread. It frees VRAM after inactivity while the process
    # (and its socket) stay alive. Off by default (idle 0). Stopped cleanly in the finally below
    # so it never makes torch calls during interpreter shutdown.
    model_idle_sec = _model_idle_sec()
    reaper_stop = threading.Event()
    reaper: threading.Thread | None = None
    if model_idle_sec > 0:
        reaper = threading.Thread(
            target=_run_reaper,
            args=(model_idle_sec, reaper_stop, active_provider, active_configuration, path),
            name="docgraph-embed-reaper",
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
            name="docgraph-embed-heartbeat",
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
        status_file = _status_file_path(path, configuration=active_configuration)
        try:
            status_file.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:  # pragma: no cover - defensive; keep shutdown resilient
            logger.debug("embed daemon: could not unlink status file %s: %s", status_file, exc)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the docgraph embedding daemon.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--socket", type=Path, required=True)
    serve_parser.add_argument("--idle-ttl-sec", type=float, default=DEFAULT_IDLE_TTL_SEC)
    serve_parser.add_argument("--nonce")
    args = parser.parse_args()
    if args.command == "serve":
        return serve(
            cast(Path, args.socket),
            idle_ttl_sec=cast(float, args.idle_ttl_sec),
            expected_nonce=cast(str | None, args.nonce),
        )
    return 2


def _socket_dir() -> Path:
    configured = os.environ.get("DOCGRAPH_EMBED_SOCKET_DIR")
    if configured:
        return _prepare_runtime_dir(Path(configured).expanduser())
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return _prepare_runtime_dir(Path(runtime_dir).expanduser() / "docgraph")
    return _prepare_runtime_dir(Path("/tmp") / f"docgraph-{_uid()}")


def _uid() -> int:
    if hasattr(os, "getuid"):
        return os.getuid()
    return 0


def _idle_ttl_sec() -> float:
    raw = os.environ.get("DOCGRAPH_EMBED_IDLE_TTL_SEC")
    if raw is None:
        return DEFAULT_IDLE_TTL_SEC
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_IDLE_TTL_SEC
    # A negative TTL means "never exit": the daemon stays alive as a stable rendezvous
    # while the model unloads on its own timer (DOCGRAPH_EMBED_MODEL_IDLE_SEC). Represent
    # it as +inf so the daemon never idles out (serve's idle check) AND a semantic-error
    # marker written by a never-exit daemon is never judged stale (read_semantic_error).
    # Clamping to 0.0 instead — the old behavior — made -1 mean "exit immediately", the
    # exact opposite of the documented owner recipe.
    if value < 0:
        return float("inf")
    return max(0.0, value)


def _install_identity() -> str:
    source = Path(__file__).resolve()
    executable = Path(sys.executable).resolve()
    return f"{source}:{executable}"


def _metadata_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.meta")


class _DaemonMetadata:
    def __init__(
        self,
        *,
        nonce: str | None,
        pid: int | None,
        command: list[str] | None,
        socket_path: str | None,
        source: str | None,
    ) -> None:
        self.nonce = nonce
        self.pid = pid
        self.command = command
        self.socket_path = socket_path
        self.source = source


class _MetadataState:
    def __init__(
        self,
        *,
        metadata: _DaemonMetadata | None = None,
        removable: bool = False,
        unsafe_error: Exception | None = None,
    ) -> None:
        self.metadata = metadata
        self.removable = removable
        self.unsafe_error = unsafe_error


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _is_owned_by_current_user(st_result: os.stat_result) -> bool:
    if not hasattr(os, "getuid"):
        return True
    return st_result.st_uid == _uid()


def _prepare_runtime_dir(path: Path) -> Path:
    st_result = _lstat(path)
    if st_result is None:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        st_result = path.lstat()
    if stat.S_ISLNK(st_result.st_mode) or not stat.S_ISDIR(st_result.st_mode):
        raise PermissionError(f"embedding daemon runtime path is not a directory: {path}")
    if not _is_owned_by_current_user(st_result):
        raise PermissionError(
            f"embedding daemon runtime directory is not owned by this user: {path}"
        )
    mode = stat.S_IMODE(st_result.st_mode)
    if mode & 0o077:
        os.chmod(path, 0o700)
    return path


def _open_private_lock(path: Path) -> BinaryIO:
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise PermissionError(f"could not open embedding daemon lock safely: {path}") from exc
    try:
        st_result = os.fstat(fd)
        if not stat.S_ISREG(st_result.st_mode):
            raise PermissionError(f"embedding daemon lock is not a regular file: {path}")
        if not _is_owned_by_current_user(st_result):
            raise PermissionError(f"embedding daemon lock is not owned by this user: {path}")
        if stat.S_IMODE(st_result.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return cast(BinaryIO, os.fdopen(fd, "r+b"))
    except Exception:
        os.close(fd)
        raise


def _open_metadata_fd(path: Path) -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        return os.open(path, flags)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise PermissionError(f"could not open embedding daemon metadata safely: {path}") from exc


def _write_metadata(
    path: Path,
    *,
    nonce: str,
    pid: int | None,
    command: list[str] | None = None,
) -> None:
    metadata_path = _metadata_path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(metadata_path, flags, 0o600)
    try:
        st_result = os.fstat(fd)
        if not stat.S_ISREG(st_result.st_mode):
            raise PermissionError(
                f"embedding daemon metadata is not a regular file: {metadata_path}"
            )
        if not _is_owned_by_current_user(st_result):
            raise PermissionError(
                f"embedding daemon metadata is not owned by this user: {metadata_path}"
            )
        if stat.S_IMODE(st_result.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        payload = {
            "command": command,
            "nonce": nonce,
            "pid": pid,
            "protocol": PROTOCOL_VERSION,
            "socket": str(path),
            "source": str(Path(__file__).resolve()),
        }
        os.write(fd, json.dumps(payload, sort_keys=True).encode("utf-8"))
        os.write(fd, b"\n")
    finally:
        os.close(fd)


def _read_metadata(path: Path) -> _DaemonMetadata:
    metadata_path = _metadata_path(path)
    try:
        fd = _open_metadata_fd(metadata_path)
    except FileNotFoundError:
        return _DaemonMetadata(
            nonce=None,
            pid=None,
            command=None,
            socket_path=None,
            source=None,
        )
    try:
        st_result = os.fstat(fd)
        if not stat.S_ISREG(st_result.st_mode):
            raise PermissionError(
                f"embedding daemon metadata is not a regular file: {metadata_path}"
            )
        if not _is_owned_by_current_user(st_result):
            raise PermissionError(
                f"embedding daemon metadata is not owned by this user: {metadata_path}"
            )
        if stat.S_IMODE(st_result.st_mode) & 0o077:
            raise PermissionError(f"embedding daemon metadata is not private: {metadata_path}")
        if st_result.st_size > MAX_METADATA_BYTES:
            raise ValueError(f"embedding daemon metadata is too large: {metadata_path}")
        raw_bytes = os.read(fd, MAX_METADATA_BYTES + 1)
        if len(raw_bytes) > MAX_METADATA_BYTES:
            raise ValueError(f"embedding daemon metadata is too large: {metadata_path}")
        raw = json.loads(raw_bytes.decode("utf-8"))
        metadata = _json_object(raw)
        if metadata.get("protocol") != PROTOCOL_VERSION:
            raise ValueError(f"embedding daemon metadata protocol mismatch: {metadata_path}")
        nonce = metadata.get("nonce")
        pid = metadata.get("pid")
        raw_command = metadata.get("command")
        raw_socket = metadata.get("socket")
        raw_source = metadata.get("source")
        command: list[str] | None = None
        if isinstance(raw_command, list):
            command_items = cast(list[object], raw_command)
            if all(isinstance(item, str) for item in command_items):
                command = cast(list[str], command_items)
        return _DaemonMetadata(
            nonce=nonce if isinstance(nonce, str) and nonce else None,
            pid=pid if isinstance(pid, int) and pid > 0 else None,
            command=command if command else None,
            socket_path=raw_socket if isinstance(raw_socket, str) and raw_socket else None,
            source=raw_source if isinstance(raw_source, str) and raw_source else None,
        )
    finally:
        os.close(fd)


def _private_runtime_dir(path: Path) -> bool:
    try:
        st_result = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISDIR(st_result.st_mode)
        and _is_owned_by_current_user(st_result)
        and not (stat.S_IMODE(st_result.st_mode) & 0o077)
    )


def _metadata_for_stale_cleanup(path: Path) -> _MetadataState:
    metadata_path = _metadata_path(path)
    try:
        st_result = metadata_path.lstat()
    except FileNotFoundError:
        return _MetadataState()
    except OSError:
        return _MetadataState(
            unsafe_error=PermissionError(
                f"could not inspect embedding daemon metadata safely: {metadata_path}"
            )
        )
    if not _is_owned_by_current_user(st_result):
        return _MetadataState(
            unsafe_error=PermissionError(
                f"embedding daemon metadata is not owned by this user: {metadata_path}"
            )
        )
    if stat.S_ISLNK(st_result.st_mode):
        if _private_runtime_dir(metadata_path.parent):
            return _MetadataState(removable=True)
        return _MetadataState(
            unsafe_error=PermissionError(
                f"embedding daemon metadata symlink is not in a private runtime directory: {metadata_path}"
            )
        )
    if not stat.S_ISREG(st_result.st_mode):
        return _MetadataState(
            unsafe_error=PermissionError(
                f"embedding daemon metadata is not a regular file: {metadata_path}"
            )
        )
    try:
        metadata = _read_metadata(path)
    except (
        PermissionError,
        ValueError,
        json.JSONDecodeError,
        TypeError,
        UnicodeDecodeError,
    ):
        return _MetadataState(removable=True)
    if metadata.nonce is None or metadata.pid is None or metadata.command is None:
        return _MetadataState(removable=True)
    return _MetadataState(metadata=metadata, removable=True)


def _unlink_removable_metadata(path: Path) -> None:
    metadata_path = _metadata_path(path)
    try:
        st_result = metadata_path.lstat()
    except FileNotFoundError:
        return
    if not _is_owned_by_current_user(st_result):
        raise PermissionError(
            f"embedding daemon metadata is not owned by this user: {metadata_path}"
        )
    if not (stat.S_ISREG(st_result.st_mode) or stat.S_ISLNK(st_result.st_mode)):
        raise PermissionError(f"embedding daemon metadata is not safely removable: {metadata_path}")
    metadata_path.unlink()


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0 or not hasattr(os, "kill"):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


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


def _process_command(pid: int) -> list[str] | None:
    cmdline_path = Path("/proc") / str(pid) / "cmdline"
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return None
    parts = [part.decode("utf-8", errors="surrogateescape") for part in raw.split(b"\0") if part]
    return parts or None


def _recorded_daemon_is_alive(metadata: _DaemonMetadata) -> bool:
    if metadata.nonce is None:
        return False
    if metadata.pid is None or not _pid_is_alive(metadata.pid):
        return False
    if metadata.command is None:
        return False
    actual_command = _process_command(metadata.pid)
    if actual_command is None:
        return False
    return actual_command == metadata.command


def _metadata_binding_error(metadata: _DaemonMetadata, path: Path) -> str | None:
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


def _metadata_signal_binding_error(metadata: _DaemonMetadata, path: Path) -> str | None:
    """Check that metadata was written for this socket path AND this installation.

    Used by the destructive callers (``stop_daemon``, ``kill_daemon``): they signal the
    recorded pid, so refusing to act on metadata recorded by a different installation's
    ``embed_daemon.py`` is a legitimate safety property, on top of the socket check.
    """
    binding_error = _metadata_binding_error(metadata, path)
    if binding_error is not None:
        return binding_error
    if metadata.source != str(Path(__file__).resolve()):
        return "daemon metadata does not match source"
    return None


def _remove_stale_metadata_or_raise(path: Path) -> None:
    metadata_state = _metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and _recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is missing but recorded daemon pid is still alive: {metadata.pid}"
        )
    if metadata_state.removable:
        _unlink_removable_metadata(path)


def _remove_stale_socket_or_raise(path: Path) -> None:
    st_result = _lstat(path)
    if st_result is None:
        return
    if stat.S_ISLNK(st_result.st_mode):
        raise PermissionError(f"embedding daemon socket path is a symlink: {path}")
    if not stat.S_ISSOCK(st_result.st_mode):
        raise RuntimeError(f"embedding daemon socket path exists but is not a socket: {path}")
    if not _is_owned_by_current_user(st_result):
        raise PermissionError(f"embedding daemon socket is not owned by this user: {path}")
    if _can_connect(path):
        raise RuntimeError(f"embedding daemon socket is already in use: {path}")
    metadata_state = _metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and _recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is unconnectable but recorded daemon pid is still alive: {metadata.pid}"
        )
    path.unlink()
    if metadata_state.removable:
        _unlink_removable_metadata(path)


def _can_connect(path: Path, *, timeout_sec: float = 0.05) -> bool:
    search_budget.check()
    st_result = _lstat(path)
    if st_result is None:
        return False
    if stat.S_ISLNK(st_result.st_mode) or not stat.S_ISSOCK(st_result.st_mode):
        return False
    if not _is_owned_by_current_user(st_result):
        return False
    if stat.S_IMODE(st_result.st_mode) & 0o077:
        try:
            os.chmod(path, 0o600)
        except OSError:
            return False
    if not hasattr(socket, "AF_UNIX"):
        return False
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.connect(str(path))
    except OSError:
        search_budget.check()
        return False
    finally:
        client.close()
    return True


def _wait_for_socket(path: Path, timeout_sec: float) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _can_connect(path):
            return
        search_budget.sleep(0.05)
    raise RuntimeError(f"embedding daemon did not start: {path}")


def _wait_for_path_absent(path: Path, timeout_sec: float) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _lstat(path) is None:
            return True
        time.sleep(0.02)
    return _lstat(path) is None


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
    return not _pid_is_alive(pid)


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
    return rest.split(maxsplit=1)[0] == "Z"


def _request_once(
    path: Path,
    message: JsonObject,
    *,
    nonce: str | None = None,
    timeout_sec: float = CLIENT_REQUEST_TIMEOUT_SEC,
) -> _RequestOutcome:
    search_budget.check()
    outbound = _encode_request(message, nonce=nonce)
    if len(outbound) > MAX_REQUEST_BYTES:
        raise DaemonRequestTooLargeError(
            f"embedding daemon request needs {len(outbound)} bytes; "
            f"maximum request is {MAX_REQUEST_BYTES} bytes"
        )
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.connect(str(path))
        _verify_peer_uid(client)
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.sendall(outbound)
        line = _read_line_limited(
            client,
            max_bytes=MAX_RESPONSE_BYTES,
            timeout_sec=search_budget.remaining_timeout(timeout_sec),
        )
    except TimeoutError:
        search_budget.check()
        raise
    finally:
        client.close()
    if not line:
        return _RequestOutcome(
            ok=False, error="embedding daemon closed the connection without a response"
        )
    raw_response: object = json.loads(line.decode("utf-8"))
    response = _json_object(raw_response)
    if response.get("ok") is True:
        return _RequestOutcome(ok=True, result=response.get("result"))
    if response.get("busy") is True:
        raw_retry_after = response.get("retry_after_sec")
        raw_state = response.get("state")
        retry_after_sec = (
            float(raw_retry_after)
            if isinstance(raw_retry_after, int | float)
            else SERVER_BUSY_WAIT_SEC
        )
        return _RequestOutcome(
            ok=False,
            busy=True,
            retry_after_sec=retry_after_sec,
            state=raw_state if isinstance(raw_state, str) else None,
        )
    raw_error = response.get("error")
    return _RequestOutcome(
        ok=False,
        error=raw_error if isinstance(raw_error, str) else "embedding daemon returned an error",
    )


def _serve_connection(
    conn: socket.socket,
    *,
    expected_nonce: str | None = None,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> bool | str:
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or _default_configuration()
    try:
        _verify_peer_uid(conn)
        line = _read_line_limited(
            conn,
            max_bytes=MAX_REQUEST_BYTES,
            timeout_sec=SERVER_READ_TIMEOUT_SEC,
            discard_after_limit=MAX_REQUEST_BYTES,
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
        request = _json_object(raw_request)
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


def _read_line_limited(
    conn: socket.socket,
    *,
    max_bytes: int,
    timeout_sec: float,
    discard_after_limit: int = 0,
) -> bytes:
    deadline = time.monotonic() + timeout_sec
    chunks: list[bytes] = []
    total = 0
    oversized = False
    total_limit = max_bytes + discard_after_limit
    while True:
        search_budget.check()
        remaining_timeout = deadline - time.monotonic()
        if remaining_timeout <= 0:
            raise TimeoutError("embedding daemon message read timed out")
        timeout = search_budget.remaining_timeout(remaining_timeout)
        if search_budget.current_budget() is not None:
            timeout = min(timeout, 0.05)
        conn.settimeout(timeout)
        remaining = total_limit - total
        if remaining <= 0:
            raise ValueError("embedding daemon message too large")
        try:
            chunk = conn.recv(min(4096, remaining))
        except TimeoutError:
            search_budget.check()
            if search_budget.current_budget() is not None and time.monotonic() < deadline:
                continue
            raise
        if not chunk:
            if oversized:
                raise ValueError("embedding daemon message too large")
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            oversized = True
            chunks.clear()
        if not oversized:
            chunks.append(chunk)
        if b"\n" in chunk:
            if oversized:
                raise ValueError("embedding daemon message too large")
            line = b"".join(chunks)
            line, _separator, _rest = line.partition(b"\n")
            return line


def _verify_peer_uid(conn: socket.socket) -> None:
    peer_uid = _peer_uid(conn)
    if peer_uid is None:
        raise PermissionError("embedding daemon peer uid could not be verified")
    if peer_uid != _uid():
        raise PermissionError("embedding daemon peer uid mismatch")


def _peer_uid(conn: socket.socket) -> int | None:
    if not hasattr(socket, "SO_PEERCRED"):
        return None
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except OSError:
        return None
    _pid, uid, _gid = struct.unpack("3i", raw)
    return uid


def _handle_request(
    message: JsonObject,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    path: Path | None = None,
) -> JsonObject:
    active_provider = provider or _ProductionEmbeddingProvider()
    active_configuration = configuration or _default_configuration()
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
            SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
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
            SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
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
            SERVER_BUSY_WAIT_SEC, active_provider, active_configuration, path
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


def _json_object(value: object) -> JsonObject:
    if not isinstance(value, dict):
        raise TypeError("embedding daemon message must be a JSON object")
    return cast(JsonObject, value)


if __name__ == "__main__":
    raise SystemExit(main())
