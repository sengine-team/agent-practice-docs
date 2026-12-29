"""Keep one model for the daemon: load it in the background, encode with it, free it when idle.

The loader is a five-state machine: idle -> loading -> ready, ready -> unloaded (idle too long),
unloaded -> loading -> ready (the next embed op or an ``ensure``), and loading -> error, which is
final. ``_thread`` is the latch: a live thread means still loading, a finished one keeps
``ready`` or ``error``, and only an unload clears it so that a fresh load can begin.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core import version
from agent_practice_docs.semantic import daemon_framing, daemon_names
from agent_practice_docs.semantic.embedding import embed, server_status
from agent_practice_docs.semantic.settings import load_semantic_settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.provider import DaemonConfiguration, EmbeddingProvider

logger = logging.getLogger(__name__)


class ModelHost:
    """One daemon's model, its loader state, and the files that report that state.

    *path* is the served socket; the status and error files sit beside it. A TCP server passes
    ``None``, so it never touches local daemon files.
    """

    def __init__(
        self,
        path: Path | None,
        *,
        provider: EmbeddingProvider | None = None,
        configuration: DaemonConfiguration | None = None,
    ) -> None:
        self.path = path
        self.provider: EmbeddingProvider = (
            cast("EmbeddingProvider", embed) if provider is None else provider
        )
        self.configuration = configuration or daemon_names.default_configuration()
        if self.provider.identity != self.configuration.identity:
            raise ValueError("embedding provider identity does not match daemon configuration")
        # Resolved once: status reports what this daemon runs with, even if the settings change.
        self._device_policy = daemon_names.device_policy()
        self.model_idle_sec = load_semantic_settings().unload_after_sec.value
        # Serializes the load-or-encode span against the idle unload, so an unload can never
        # race a request mid-encode.
        self.model_lock = threading.Lock()
        self._closing = threading.Event()
        self._last_embed: float | None = None
        self._unload_failed = False
        # Guards the four loader fields below. Not reentrant: never publish while holding it.
        self._loader_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state = "idle"  # "idle" | "loading" | "ready" | "unloaded" | "error"
        self._error: str | None = None
        self._degraded_reason: str | None = None

    def loader_state(self) -> tuple[str, str | None]:
        with self._loader_lock:
            return self._state, self._error

    def snapshot(self) -> JsonObject:
        """Build the status served by the ``status`` and ``ensure`` ops and the status file.

        Never loads the model. It reads resident VRAM only when the model is on CUDA, when torch
        is imported already.
        """
        state, error = self.loader_state()
        resident = state == "ready"
        device = self.provider.model_device() if resident else None
        last = self._last_embed
        snapshot: JsonObject = {
            "state": state,
            "resident": resident,
            # An alias of ``resident`` that clients still read. Do not drop.
            "available": resident,
            "device": device,
            "device_policy": self._device_policy,
            "model_revision": self.provider.model_revision() if resident else "unknown",
            "last_embed_age_sec": None if last is None else time.monotonic() - last,
            "degraded_reason": self._degraded_reason if resident else None,
            "model_idle_sec": self.model_idle_sec,
            "version": version.__version__,
        }
        if device is not None and device.startswith("cuda"):
            snapshot.update(server_status.resident_vram())
        if state == "error":
            snapshot["error"] = error
        return snapshot

    def publish_status(self) -> None:
        if self.path is not None and not self._closing.is_set():
            server_status.persist_status_file(
                self.path, configuration=self.configuration, snapshot=self.snapshot
            )

    def start_loading(self) -> None:
        """Start the background model load; do nothing when one runs or has finished."""
        with self._loader_lock:
            if self._thread is not None:
                return
            self._state = "loading"
            self._thread = threading.Thread(
                target=self.load, name="agent-practice-docs-embed-loader", daemon=True
            )
            self._thread.start()
        self.publish_status()

    def load(self) -> None:
        """Load the model and record the outcome; runs on the loader thread."""
        try:
            available = self.provider.ensure_loaded()
            if self._closing.is_set():
                # The daemon stopped while the provider was loading. Do not publish a model
                # whose socket is gone; free it.
                self.provider.unload()
                return
            degraded_reason = self.provider.degraded_reason() if available else None
        except Exception as exc:
            logger.exception("embed daemon: the model loader failed")
            self._finish_load(f"{type(exc).__name__}: {exc}")
            return
        if available:
            self._finish_load(None, degraded_reason)
        else:
            self._finish_load(self.provider.last_error() or "semantic embeddings unavailable")

    def _finish_load(self, error: str | None, degraded_reason: str | None = None) -> None:
        with self._loader_lock:
            self._state = "ready" if error is None else "error"
            self._error = error
            if error is None:
                self._degraded_reason = degraded_reason
                # A freshly loaded model counts as just used, so the idle time starts now.
                self._last_embed = time.monotonic()
        if self.path is not None:
            server_status.persist_semantic_error(error, path=self.path)
        self.publish_status()

    def wait_for_loader(self, timeout_sec: float) -> tuple[str, str | None]:
        """Load the model if needed; return the state once it is final or the time is up."""
        self.start_loading()
        deadline = time.monotonic() + timeout_sec
        while True:
            state, error = self.loader_state()
            if state in {"ready", "error"} or time.monotonic() >= deadline:
                return state, error
            time.sleep(0.05)

    def answer(self, compute: Callable[[], object | None]) -> JsonObject:
        """Reply with *compute*'s result, or with "busy" when the model is not ready in time.

        The waits for the lock and for the loader share ``SERVER_BUSY_WAIT_SEC``, far inside any
        client timeout: a client that gave up on a long wait used to misread the live socket.
        *compute* runs only while this holds the lock.
        """
        deadline = time.monotonic() + daemon_framing.SERVER_BUSY_WAIT_SEC
        if not self.model_lock.acquire(timeout=daemon_framing.SERVER_BUSY_WAIT_SEC):
            return daemon_framing.busy_reply(self.loader_state()[0])
        try:
            state, _error = self.wait_for_loader(max(0.0, deadline - time.monotonic()))
            if state != "ready":
                return daemon_framing.busy_reply(state)
            result = compute()
            if result is not None:
                self._last_embed = time.monotonic()
        finally:
            self.model_lock.release()
        return {"ok": result is not None, "result": result}

    def unload_if_idle(self, idle_sec: float) -> bool:
        """Free a ready model unused for *idle_sec*; return whether it did.

        The second check holds the lock, so it waits for a running encode and then sees that the
        model was just used.
        """
        if not self._idle_for(idle_sec):
            return False
        with self.model_lock:
            if not self._idle_for(idle_sec):
                return False
            try:
                self.provider.unload()
            except Exception:
                # The idle watch tries again within a second, so log only the first failure.
                if not self._unload_failed:
                    logger.exception("embed daemon: could not unload the idle model; retrying")
                self._unload_failed = True
                return False
            self._unload_failed = False
            self._mark_unloaded()
        logger.info(
            "embed daemon: unloaded idle model after %.0fs of inactivity — freeing VRAM; "
            "the next embed reloads it (a one-time cold-load stall)",
            idle_sec,
        )
        return True

    def _idle_for(self, idle_sec: float) -> bool:
        last = self._last_embed
        return (
            idle_sec > 0
            and self.loader_state()[0] == "ready"
            and last is not None
            and time.monotonic() - last >= idle_sec
        )

    def _mark_unloaded(self) -> None:
        with self._loader_lock:
            self._state = "unloaded"
            self._error = None
            self._degraded_reason = None
            self._thread = None
        self._last_embed = None
        self.publish_status()

    def begin_shutdown(self) -> None:
        """Stop publishing, so a load that finishes late cannot bring back the status file."""
        self._closing.set()

    def release(self) -> None:
        """Wait for a running load, then free the model."""
        with self._loader_lock:
            loader = self._thread
        if loader is not None:
            loader.join()
        with self.model_lock:
            self.provider.unload()
        self._mark_unloaded()
