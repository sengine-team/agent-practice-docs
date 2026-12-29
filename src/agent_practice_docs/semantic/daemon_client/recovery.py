"""Ask the local daemon, and replace it once if it died."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core import search_budget
from agent_practice_docs.core.type_defs import is_list
from agent_practice_docs.semantic import daemon_connect, daemon_files, daemon_framing, daemon_names
from agent_practice_docs.semantic.daemon_client import client, timeouts
from agent_practice_docs.semantic.settings_environment import document_batch_limit

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LocalDaemon:
    """Which socket to ask, and how to make sure a daemon listens there."""

    ensure: Callable[[Path], None]
    socket_path: Callable[[], Path] = lambda: daemon_names.socket_path()


class _Session:
    """One op's connection details, including the single replacement of a dead daemon."""

    def __init__(self, daemon: LocalDaemon) -> None:
        self._ensure = daemon.ensure
        self._path = daemon.socket_path()
        self._recovered = False
        self.nonce: str | None = None

    def open(self) -> bool:
        """Make sure a daemon runs; return whether its metadata could be read."""
        return self._connect("started")

    def recover(self, exc: Exception) -> bool:
        """Replace a dead daemon once; return whether the request is worth repeating."""
        search_budget.check()
        # An alive (connectable) socket that fails the request is BUSY, not empty: surface it
        # so callers do not collapse a mid-load daemon to "no result".
        if daemon_connect.can_connect(self._path):
            raise client.DaemonBusyError(f"embedding daemon is not responding: {exc}") from exc
        if self._recovered:
            return False
        self._recovered = True
        return self._connect("restarted")

    def send(self, message: JsonObject, budget: timeouts.RetryBudget) -> object | None:
        return client.send_embed_frame(
            self._path,
            message,
            nonce=self.nonce,
            timeout_sec=client.client_timeout_sec(message, nonce=self.nonce),
            budget=budget,
        )

    def _connect(self, action: str) -> bool:
        try:
            self._ensure(self._path)
        except (search_budget.SearchDeadlineExceeded, client.DaemonUnavailableError):
            # A connect-only client raises DaemonUnavailableError with its own cause-specific
            # text; it never tried to start anything, so it is not re-labelled as a failed start.
            raise
        except Exception as exc:
            raise client.DaemonUnavailableError(
                f"embedding daemon could not be {action}: {exc}"
            ) from exc
        try:
            self.nonce = daemon_files.read_metadata(self._path).nonce
        except daemon_files.METADATA_ERRORS as exc:
            logger.debug("embed daemon: could not read metadata for %s: %s", self._path, exc)
            return False
        return True


def request(daemon: LocalDaemon, op: str, payload: JsonObject) -> object | None:
    search_budget.check()
    session = _Session(daemon)
    if not session.open():
        return None
    message: JsonObject = {"op": op, **payload}
    budget = timeouts.RetryBudget(timeouts.client_deadline_sec(op))
    try:
        return session.send(message, budget)
    except search_budget.SearchDeadlineExceeded:
        raise
    except client.TRANSPORT_ERRORS as exc:
        if not session.recover(exc):
            return None
    try:
        return session.send(message, budget)
    except search_budget.SearchDeadlineExceeded:
        raise
    except client.TRANSPORT_ERRORS as exc:
        search_budget.check()
        logger.debug("embed daemon: the restarted daemon did not answer %s: %s", op, exc)
        return None


def request_document_embeddings(daemon: LocalDaemon, texts: Sequence[str]) -> list[object] | None:
    """Request ordered document vectors without ever returning a partial result."""
    search_budget.check()
    if not texts:
        return []
    session = _Session(daemon)
    if not session.open():
        return None
    budget = timeouts.RetryBudget(timeouts.client_deadline_sec("embed_documents"))
    vectors: list[object] = []
    while len(vectors) < len(texts):
        batches = document_request_batches(
            texts[len(vectors) :], nonce=session.nonce, start_index=len(vectors)
        )
        try:
            if not embed_batches(batches, vectors, lambda m: session.send(m, budget)):
                return None
        except search_budget.SearchDeadlineExceeded:
            raise
        except client.TRANSPORT_ERRORS as exc:
            if not session.recover(exc):
                return None
    return vectors


def embed_batches(
    batches: Sequence[list[str]],
    vectors: list[object],
    send: Callable[[JsonObject], object | None],
) -> bool:
    """Append each batch's vectors to *vectors*; stop at a reply that is not one per text.

    When *send* raises, *vectors* still holds the finished batches, so the caller can go on
    from there.
    """
    for batch in batches:
        search_budget.check()
        result = send({"op": "embed_documents", "texts": batch})
        if not is_list(result) or len(result) != len(batch):
            return False
        vectors.extend(result)
    return True


def document_request_batches(
    texts: Sequence[str], *, nonce: str | None, start_index: int = 0
) -> list[list[str]]:
    """Group *texts* in order so that each request fits the frame bound and the count limit."""
    count_limit = document_batch_limit()
    empty_size = len(client.encode_request({"op": "embed_documents", "texts": []}, nonce=nonce))
    separator_size = len(b", ")
    batches: list[list[str]] = []
    frame_size = empty_size
    for index, text in enumerate(texts, start=start_index):
        text_size = len(json.dumps(text).encode("utf-8"))
        if empty_size + text_size > daemon_framing.MAX_REQUEST_BYTES:
            raise client.DaemonRequestTooLargeError(
                f"embedding daemon document at index {index} needs {empty_size + text_size} bytes; "
                f"maximum request is {daemon_framing.MAX_REQUEST_BYTES} bytes"
            )
        extended_size = frame_size + separator_size + text_size
        if (
            not batches
            or len(batches[-1]) == count_limit
            or extended_size > daemon_framing.MAX_REQUEST_BYTES
        ):
            batches.append([text])
            frame_size = empty_size + text_size
        else:
            batches[-1].append(text)
            frame_size = extended_size
    return batches
