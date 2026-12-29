"""Record why the shared daemon could not serve a call, and fail loudly in forced daemon mode."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.core.search_budget import SearchDeadlineExceeded
from agent_practice_docs.semantic.embedding import serving_mode

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

# What a daemon request raises: transport and protocol failures, unusable replies, and the
# client's own errors. ``SearchDeadlineExceeded`` is a ``TimeoutError`` and must pass through.
REQUEST_ERRORS = (OSError, ValueError, TypeError, RuntimeError)

_serving_fallback: str | None = None


def record_serving_fallback(message: str | None) -> None:
    """Record or clear the most recent server-side serving fallback reason.

    PROCESS-GLOBAL, and deliberately so: ``status`` reports the last serving trouble this
    process saw, whichever repository caused it. Do NOT use this to describe a specific query.
    One variable is shared by every repository's backend through ``LazyTools``, and a
    concurrent search can overwrite it between another caller's search and its read, which
    would attribute one query's degradation to another. A per-query answer comes from the
    backend's own search call, which returns its retrieval report alongside the rows.
    """
    global _serving_fallback
    _serving_fallback = message


def last_serving_fallback() -> str | None:
    """Most recent server-side serving fallback reason, or None when serving is healthy.

    Process-global. See ``record_serving_fallback`` for why this must not be read as the
    answer for a particular query.
    """
    return _serving_fallback


def report_failure(action: str, exc: Exception) -> None:
    message = f"semantic daemon request failed during {action}: {exc}"
    logger.warning("embed: %s", message)
    record_serving_fallback(message)
    if serving_mode.daemon_mode_forced():
        raise serving_mode.SemanticDaemonError(message) from exc


def report_no_result(action: str) -> None:
    if serving_mode.daemon_mode_forced():
        raise serving_mode.SemanticDaemonError(
            f"semantic daemon request returned no result during {action}"
        )


def ask_daemon[T](
    action: str, ask: Callable[[], object | None], read: Callable[[object], T]
) -> T | None:
    """Return what *read* makes of the daemon's reply; ``None``, or an error, when there is none."""
    try:
        reply = ask()
        if reply is not None:
            return read(reply)
    except SearchDeadlineExceeded:
        raise
    except REQUEST_ERRORS as exc:
        report_failure(action, exc)
        return None
    report_no_result(action)
    return None
