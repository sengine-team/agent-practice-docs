"""Decide how long the embedding daemon client waits."""

from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass, field

from agent_practice_docs.semantic import daemon_framing

logger = logging.getLogger(__name__)

CLIENT_REQUEST_TIMEOUT_SEC = 30.0
EMBED_REQUEST_BASE_SEC = 15.0
EMBED_REQUEST_BYTES_PER_SEC = 8192.0
EMBED_REQUEST_MIN_SEC = 30.0
EMBED_REQUEST_MAX_SEC = 300.0
EMBED_REQUEST_DEADLINE_SEC = 600.0
EMBED_QUERY_DEADLINE_SEC = 60.0
BUSY_RETRY_MAX_SLEEP_SEC = 30.0
REMOTE_CONNECT_TIMEOUT_SEC = 1.0
REMOTE_RETRY_COOLDOWN_SEC = 30.0


def float_env(name: str, default: float, *, minimum: float = 0.0, warn: bool = False) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        if warn:
            logger.warning(
                "embed daemon: unparseable %s=%r — using default %.0fs", name, raw, default
            )
        return default


def _embed_request_max_sec() -> float:
    return float_env(
        "AGENT_PRACTICE_DOCS_EMBED_REQUEST_MAX_SEC",
        EMBED_REQUEST_MAX_SEC,
        minimum=EMBED_REQUEST_MIN_SEC,
        warn=True,
    )


def _embed_request_deadline_sec() -> float:
    return float_env(
        "AGENT_PRACTICE_DOCS_EMBED_REQUEST_DEADLINE_SEC", EMBED_REQUEST_DEADLINE_SEC, warn=True
    )


def _embed_query_deadline_sec() -> float:
    return float_env(
        "AGENT_PRACTICE_DOCS_EMBED_QUERY_DEADLINE_SEC", EMBED_QUERY_DEADLINE_SEC, warn=True
    )


def remote_connect_timeout_sec() -> float:
    return float_env(
        "AGENT_PRACTICE_DOCS_EMBED_REMOTE_CONNECT_TIMEOUT_SEC",
        REMOTE_CONNECT_TIMEOUT_SEC,
        minimum=0.05,
    )


def remote_cooldown_sec() -> float:
    return float_env("AGENT_PRACTICE_DOCS_EMBED_REMOTE_COOLDOWN_SEC", REMOTE_RETRY_COOLDOWN_SEC)


def client_deadline_sec(op: str) -> float:
    """Busy-retry budget for one op: short for a query, long for a document batch."""
    return _embed_query_deadline_sec() if op == "embed_query" else _embed_request_deadline_sec()


@dataclass(frozen=True, slots=True)
class RetryBudget:
    """How long one op may keep asking a busy daemon, over all of its requests."""

    deadline_sec: float
    started: float = field(default_factory=time.monotonic)

    def elapsed(self) -> float:
        return time.monotonic() - self.started


def embed_request_timeout_sec(frame_bytes: int) -> float:
    scaled = EMBED_REQUEST_BASE_SEC + frame_bytes / EMBED_REQUEST_BYTES_PER_SEC
    return min(max(scaled, EMBED_REQUEST_MIN_SEC), _embed_request_max_sec())


def busy_retry_sleep_sec(attempt: int, retry_after_sec: float | None) -> float:
    base = retry_after_sec if retry_after_sec is not None else daemon_framing.SERVER_BUSY_WAIT_SEC
    backoff = min(base * (2 ** (attempt - 1)), BUSY_RETRY_MAX_SLEEP_SEC)
    return backoff + backoff * random.uniform(0.0, 0.5)
