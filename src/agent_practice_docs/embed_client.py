"""Request and recovery logic for the embedding daemon client."""

from __future__ import annotations

import json
import logging
import os
import random
import socket
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, TypeIs

from agent_practice_docs import embed_daemon_files
from agent_practice_docs.core import search_budget
from agent_practice_docs.embed_daemon_files import JsonObject

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

logger = logging.getLogger(__name__)

CLIENT_REQUEST_TIMEOUT_SEC = 30.0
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


class DaemonUnavailableError(RuntimeError):
    """The embedding daemon could not be started or contacted at all (empty)."""


class DaemonBusyError(RuntimeError):
    """The embedding daemon socket is alive but did not answer the request (busy)."""


class _RequestTimeout(Protocol):
    def __call__(self, op: str, message: JsonObject, *, nonce: str | None) -> float: ...


class _SendFrame(Protocol):
    def __call__(
        self,
        path: Path,
        message: JsonObject,
        *,
        nonce: str | None,
        timeout_sec: float,
        deadline_sec: float,
        started: float,
    ) -> object | None: ...


class _DocumentBatches(Protocol):
    def __call__(
        self, texts: Sequence[str], *, nonce: str | None, start_index: int
    ) -> list[list[str]]: ...


@dataclass(frozen=True, slots=True)
class RequestTransport:
    """Operations supplied by the runtime owning sockets, metadata and frame exchange."""

    socket_path: Callable[[], Path]
    ensure_daemon: Callable[[Path], None]
    read_nonce: Callable[[Path], str | None]
    can_connect: Callable[[Path], bool]
    timeout_sec: _RequestTimeout
    deadline_sec: Callable[[str], float]
    send_frame: _SendFrame
    document_batches: _DocumentBatches


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def request(transport: RequestTransport, op: str, payload: JsonObject) -> object | None:
    search_budget.check()
    path = transport.socket_path()
    try:
        transport.ensure_daemon(path)
    except (search_budget.SearchDeadlineExceeded, DaemonUnavailableError):
        # A connect-only client raises DaemonUnavailableError with its own cause-specific text;
        # it never tried to start anything, so it is not re-labelled as a failed start.
        raise
    except Exception as exc:
        raise DaemonUnavailableError(f"embedding daemon could not be started: {exc}") from exc
    message: JsonObject = {"op": op, **payload}
    try:
        nonce = transport.read_nonce(path)
    except Exception:
        return None
    timeout_sec = transport.timeout_sec(op, message, nonce=nonce)
    deadline_sec = transport.deadline_sec(op)
    started = time.monotonic()
    try:
        return transport.send_frame(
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
        if transport.can_connect(path):
            raise DaemonBusyError(f"embedding daemon is not responding: {exc}") from exc
        # Socket is dead: try a single respawn + retry; a still-dead socket is unavailable.
        try:
            transport.ensure_daemon(path)
        except (search_budget.SearchDeadlineExceeded, DaemonUnavailableError):
            raise
        except Exception as respawn_exc:
            raise DaemonUnavailableError(
                f"embedding daemon could not be restarted: {respawn_exc}"
            ) from respawn_exc
        try:
            nonce = transport.read_nonce(path)
            return transport.send_frame(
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


def request_document_embeddings(
    transport: RequestTransport, texts: Sequence[str]
) -> list[object] | None:
    """Request ordered document vectors without ever returning a partial result."""
    search_budget.check()
    pending_texts = list(texts)
    if not pending_texts:
        return []

    path = transport.socket_path()
    try:
        transport.ensure_daemon(path)
    except (search_budget.SearchDeadlineExceeded, DaemonUnavailableError):
        # A connect-only client raises DaemonUnavailableError with its own cause-specific text;
        # it never tried to start anything, so it is not re-labelled as a failed start.
        raise
    except Exception as exc:
        raise DaemonUnavailableError(f"embedding daemon could not be started: {exc}") from exc
    try:
        nonce = transport.read_nonce(path)
    except Exception:
        return None

    deadline_sec = transport.deadline_sec("embed_documents")
    started = time.monotonic()
    completed: list[object] = []
    pending_start_index = 0
    recovered = False
    while pending_texts:
        batches = transport.document_batches(
            pending_texts,
            nonce=nonce,
            start_index=pending_start_index,
        )
        consumed = 0
        retry_with_replacement_nonce = False
        for batch in batches:
            search_budget.check()
            message: JsonObject = {"op": "embed_documents", "texts": batch}
            timeout_sec = transport.timeout_sec("embed_documents", message, nonce=nonce)
            try:
                result = transport.send_frame(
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
                if transport.can_connect(path):
                    raise DaemonBusyError(f"embedding daemon is not responding: {exc}") from exc
                if recovered:
                    return None
                recovered = True
                pending_texts = pending_texts[consumed:]
                pending_start_index += consumed
                try:
                    transport.ensure_daemon(path)
                except (search_budget.SearchDeadlineExceeded, DaemonUnavailableError):
                    raise
                except Exception as recovery_exc:
                    raise DaemonUnavailableError(
                        f"embedding daemon could not be restarted: {recovery_exc}"
                    ) from recovery_exc
                try:
                    nonce = transport.read_nonce(path)
                except Exception:
                    return None
                retry_with_replacement_nonce = True
                break
            if not _is_object_list(result):
                return None
            batch_result = result
            if len(batch_result) != len(batch):
                return None
            completed.extend(batch_result)
            consumed += len(batch)
        if not retry_with_replacement_nonce:
            return completed
    return completed


class DaemonRequestTooLargeError(ValueError):
    """An outbound daemon frame cannot fit within the protocol request bound."""


@dataclass(frozen=True, slots=True)
class _RequestOutcome:
    """The parsed result of one ``request_once`` round trip, replacing the old contract where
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


def _embed_request_max_sec() -> float:
    """Upper clamp for the size-scaled embed-request client budget; env-overridable."""
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_REQUEST_MAX_SEC")
    if raw is None:
        return EMBED_REQUEST_MAX_SEC
    try:
        return max(EMBED_REQUEST_MIN_SEC, float(raw))
    except ValueError:
        logger.warning(
            "embed daemon: unparseable AGENT_PRACTICE_DOCS_EMBED_REQUEST_MAX_SEC=%r — using default %.0fs",
            raw,
            EMBED_REQUEST_MAX_SEC,
        )
        return EMBED_REQUEST_MAX_SEC


def _embed_request_deadline_sec() -> float:
    """Overall wall-clock budget for a document client's busy-retry loop; env-overridable."""
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_REQUEST_DEADLINE_SEC")
    if raw is None:
        return EMBED_REQUEST_DEADLINE_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning(
            "embed daemon: unparseable AGENT_PRACTICE_DOCS_EMBED_REQUEST_DEADLINE_SEC=%r — using "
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
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_QUERY_DEADLINE_SEC")
    if raw is None:
        return EMBED_QUERY_DEADLINE_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning(
            "embed daemon: unparseable AGENT_PRACTICE_DOCS_EMBED_QUERY_DEADLINE_SEC=%r — using default %.0fs",
            raw,
            EMBED_QUERY_DEADLINE_SEC,
        )
        return EMBED_QUERY_DEADLINE_SEC


def client_deadline_sec(op: str) -> float:
    """Busy-retry budget for one op: short for a query, long for a document batch."""
    return _embed_query_deadline_sec() if op == "embed_query" else _embed_request_deadline_sec()


def _embed_request_timeout_sec(frame_bytes: int) -> float:
    """Size-scaled client socket-read budget for one already-encoded embed frame."""
    scaled = EMBED_REQUEST_BASE_SEC + frame_bytes / EMBED_REQUEST_BYTES_PER_SEC
    return min(max(scaled, EMBED_REQUEST_MIN_SEC), _embed_request_max_sec())


def client_timeout_sec(op: str, message: JsonObject, *, nonce: str | None) -> float:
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
    base = (
        retry_after_sec if retry_after_sec is not None else embed_daemon_files.SERVER_BUSY_WAIT_SEC
    )
    backoff = min(base * (2 ** (attempt - 1)), BUSY_RETRY_MAX_SLEEP_SEC)
    return backoff + backoff * random.uniform(0.0, 0.5)


def send_embed_frame(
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
        outcome = request_once(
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


def _encode_request(message: JsonObject, *, nonce: str | None) -> bytes:
    outbound = dict(message)
    if nonce is not None:
        outbound["nonce"] = nonce
    return json.dumps(outbound).encode("utf-8") + b"\n"


def document_request_batches(
    texts: Sequence[str], *, nonce: str | None, start_index: int = 0
) -> list[list[str]]:
    raw_limit = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE")
    document_limit = int(raw_limit) if raw_limit is not None else None
    if document_limit is not None and document_limit <= 0:
        raise ValueError("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE must be a positive integer")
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
        if candidate_size > embed_daemon_files.MAX_REQUEST_BYTES:
            if not current_batch:
                raise DaemonRequestTooLargeError(
                    f"embedding daemon document at index {index} needs {candidate_size} bytes; "
                    f"maximum request is {embed_daemon_files.MAX_REQUEST_BYTES} bytes"
                )
            message: JsonObject = {"op": "embed_documents", "texts": current_batch}
            if len(_encode_request(message, nonce=nonce)) > embed_daemon_files.MAX_REQUEST_BYTES:
                raise RuntimeError("embedding daemon document batch exceeds request bound")
            batches.append(current_batch)
            singleton_size = empty_frame_size + encoded_text_size
            if singleton_size > embed_daemon_files.MAX_REQUEST_BYTES:
                raise DaemonRequestTooLargeError(
                    f"embedding daemon document at index {index} needs {singleton_size} bytes; "
                    f"maximum request is {embed_daemon_files.MAX_REQUEST_BYTES} bytes"
                )
            current_batch = [text]
            batch_size = singleton_size
            continue
        current_batch.append(text)
        batch_size = candidate_size

    if current_batch:
        message = {"op": "embed_documents", "texts": current_batch}
        if len(_encode_request(message, nonce=nonce)) > embed_daemon_files.MAX_REQUEST_BYTES:
            raise RuntimeError("embedding daemon document batch exceeds request bound")
        batches.append(current_batch)
    return batches


def request_once(
    path: Path,
    message: JsonObject,
    *,
    nonce: str | None = None,
    timeout_sec: float = CLIENT_REQUEST_TIMEOUT_SEC,
) -> _RequestOutcome:
    search_budget.check()
    outbound = _encode_request(message, nonce=nonce)
    if len(outbound) > embed_daemon_files.MAX_REQUEST_BYTES:
        raise DaemonRequestTooLargeError(
            f"embedding daemon request needs {len(outbound)} bytes; "
            f"maximum request is {embed_daemon_files.MAX_REQUEST_BYTES} bytes"
        )
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.connect(str(path))
        embed_daemon_files.verify_peer_uid(client)
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.sendall(outbound)
        line = embed_daemon_files.read_line_limited(
            client,
            max_bytes=embed_daemon_files.MAX_RESPONSE_BYTES,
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
    response = embed_daemon_files.json_object(raw_response)
    if response.get("ok") is True:
        return _RequestOutcome(ok=True, result=response.get("result"))
    if response.get("busy") is True:
        raw_retry_after = response.get("retry_after_sec")
        raw_state = response.get("state")
        retry_after_sec = (
            float(raw_retry_after)
            if isinstance(raw_retry_after, int | float)
            else embed_daemon_files.SERVER_BUSY_WAIT_SEC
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
