"""Run the daemon's background threads while it serves: the idle unload and the heartbeat."""

from __future__ import annotations

import contextlib
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

    from agent_practice_docs.semantic.embedding.residency import ModelHost

# How often the status file's ``written_at`` is refreshed, in every mode.
HEARTBEAT_INTERVAL_SEC = 2.0


@contextlib.contextmanager
def running(host: ModelHost) -> Generator[None]:
    """Keep *host*'s threads running, then stop them and, if configured, free the model."""
    stop = threading.Event()
    host.publish_status()
    threads = [
        threading.Thread(target=target, args=(host, stop), name=name, daemon=True)
        for name, target, wanted in (
            ("agent-practice-docs-embed-reaper", watch_idle, host.model_idle_sec > 0),
            ("agent-practice-docs-embed-heartbeat", _heartbeat, host.path is not None),
        )
        if wanted
    ]
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        host.begin_shutdown()
        stop.set()
        for thread in threads:
            thread.join(timeout=2.0)
        if host.configuration.cleanup_provider_on_stop:
            host.release()


def watch_idle(host: ModelHost, stop: threading.Event) -> None:
    """Unload the model whenever it goes idle, until *stop* is set.

    Stopping before the interpreter exits keeps torch calls out of its shutdown.
    """
    interval = min(1.0, max(0.05, host.model_idle_sec / 4.0))
    while not stop.wait(interval):
        host.unload_if_idle(host.model_idle_sec)


def _heartbeat(host: ModelHost, stop: threading.Event) -> None:
    """Refresh the status file on its own thread, so a long encode never looks like a dead daemon."""
    while not stop.wait(HEARTBEAT_INTERVAL_SEC):
        host.publish_status()
