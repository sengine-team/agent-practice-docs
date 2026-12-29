"""Wait until the shared daemon has loaded its model."""

from __future__ import annotations

import contextlib
import os
import time
from dataclasses import dataclass
from typing import cast

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic.daemon_client import client, control

_POLL_INTERVAL_SEC = 0.05

# How long ONE caller waits for the daemon's one shared model before it reports unavailable. It
# does not stop the load: the daemon's background loader keeps going. So a first load that takes
# longer, because it downloads the model, is safe: this caller falls back to lexical search, and
# the next one finds the model ready. A normal cold load finishes within the default; raise
# AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC only for an unusually slow first download.
LOAD_TIMEOUT_DEFAULT_SEC = 300.0


class ModelNotReadyError(RuntimeError):
    """The daemon answered, or was busy, but has no usable model for this caller."""


@dataclass(frozen=True, slots=True)
class DaemonModel:
    """The model a ready daemon serves."""

    revision: str
    device: str | None


def load_timeout_sec() -> float:
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC")
    if raw is None:
        return LOAD_TIMEOUT_DEFAULT_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        return LOAD_TIMEOUT_DEFAULT_SEC


def wait_until_ready() -> DaemonModel:
    """Start the daemon's loader, then poll its status until the model is ready.

    ``status`` never loads the model, so a cold or idle-unloaded daemon would report ``idle`` or
    ``unloaded`` forever. ``ensure`` starts the background load; its reply is ignored, because
    ``status`` is the source of truth. A busy daemon is alive and may be loading, so it is asked
    again until the time is up.
    """
    deadline = time.monotonic() + load_timeout_sec()
    with contextlib.suppress(client.DaemonBusyError):
        control.request("ensure", {})
    while True:
        search_budget.check()
        model = _poll_status(deadline)
        if model is not None:
            return model
        search_budget.sleep(_POLL_INTERVAL_SEC)


def _poll_status(deadline: float) -> DaemonModel | None:
    """Read the daemon's status once; ``None`` means wait and ask again before *deadline*."""
    try:
        result = control.request("status", {})
    except client.DaemonBusyError as exc:
        if time.monotonic() < deadline:
            return None
        raise ModelNotReadyError(f"semantic daemon busy: {exc}") from exc
    if not isinstance(result, dict):
        raise ModelNotReadyError("semantic daemon returned no status")
    status = cast("dict[str, object]", result)
    state = status.get("state")
    # ``idle`` and ``unloaded`` are not final: ``ensure`` has just started the loader.
    if state in {"loading", "idle", "unloaded"}:
        if time.monotonic() < deadline:
            return None
        raise ModelNotReadyError(_error_text(status) or "semantic model still loading")
    # An older daemon sends only ``available``.
    if state != "ready" and status.get("available") is not True:
        raise ModelNotReadyError(_error_text(status) or "semantic embeddings unavailable")
    revision, device = status.get("model_revision"), status.get("device")
    return DaemonModel(
        revision=revision if isinstance(revision, str) else "unknown",
        device=device if isinstance(device, str) else None,
    )


def _error_text(status: dict[str, object]) -> str | None:
    error = status.get("error")
    return error if isinstance(error, str) else None
