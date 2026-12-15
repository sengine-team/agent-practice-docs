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

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic import daemon_files
from agent_practice_docs.semantic.settings import document_batch_limit

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_files import JsonObject
    from agent_practice_docs.semantic.settings import RemoteEndpoint, SemanticSettings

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


class DaemonUnavailableError(RuntimeError):
    """The embedding daemon could not be started or contacted at all (empty)."""


class DaemonBusyError(RuntimeError):
    """The embedding daemon socket is alive but did not answer the request (busy)."""


class RemoteConnectError(OSError):
    """Failed to open a TCP connection to the configured remote embedding daemon."""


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
class RequestOutcome:
    """Parsed result of one daemon round trip: ok+result, busy+hint, or error."""

    ok: bool
    result: object | None = None
    busy: bool = False
    retry_after_sec: float | None = None
    state: str | None = None
    error: str | None = None


_RequestOutcome = RequestOutcome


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


def _embed_request_timeout_sec(frame_bytes: int) -> float:
    scaled = EMBED_REQUEST_BASE_SEC + frame_bytes / EMBED_REQUEST_BYTES_PER_SEC
    return min(max(scaled, EMBED_REQUEST_MIN_SEC), _embed_request_max_sec())


def client_timeout_sec(op: str, message: JsonObject, *, nonce: str | None) -> float:
    """Per-request client timeout: size-scaled for embed ops, flat for control ops."""
    if op not in {"embed_query", "embed_documents"}:
        return CLIENT_REQUEST_TIMEOUT_SEC
    return _embed_request_timeout_sec(len(_encode_request(message, nonce=nonce)))


def _busy_retry_sleep_sec(attempt: int, retry_after_sec: float | None) -> float:
    base = retry_after_sec if retry_after_sec is not None else daemon_files.SERVER_BUSY_WAIT_SEC
    backoff = min(base * (2 ** (attempt - 1)), BUSY_RETRY_MAX_SLEEP_SEC)
    return backoff + backoff * random.uniform(0.0, 0.5)


def _retry_busy(
    call: Callable[[float], _RequestOutcome],
    *,
    timeout_sec: float,
    deadline_sec: float,
    started: float,
) -> object | None:
    busy_responses = 0
    while True:
        search_budget.check()
        elapsed = time.monotonic() - started
        if elapsed >= deadline_sec:
            raise DaemonBusyError(
                f"embedding daemon is busy: {elapsed:.1f}s elapsed across {busy_responses} busy responses"
            )
        outcome = call(search_budget.remaining_timeout(min(timeout_sec, deadline_sec - elapsed)))
        search_budget.check()
        if outcome.ok:
            return outcome.result
        if not outcome.busy:
            return None
        busy_responses += 1
        remaining = deadline_sec - (time.monotonic() - started)
        if remaining > 0:
            search_budget.sleep(
                min(_busy_retry_sleep_sec(busy_responses, outcome.retry_after_sec), remaining)
            )


def send_embed_frame(
    path: Path,
    message: JsonObject,
    *,
    nonce: str | None,
    timeout_sec: float,
    deadline_sec: float,
    started: float,
) -> object | None:
    return _retry_busy(
        lambda t: request_once(path, message, nonce=nonce, timeout_sec=t),
        timeout_sec=timeout_sec,
        deadline_sec=deadline_sec,
        started=started,
    )


def send_remote_frame(
    endpoint: RemoteEndpoint,
    message: JsonObject,
    *,
    token: str | None,
    timeout_sec: float,
    deadline_sec: float,
    started: float,
) -> object | None:
    return _retry_busy(
        lambda t: request_once_remote(endpoint, message, token=token, timeout_sec=t),
        timeout_sec=timeout_sec,
        deadline_sec=deadline_sec,
        started=started,
    )


def _encode_request(message: JsonObject, *, nonce: str | None) -> bytes:
    outbound = dict(message)
    if nonce is not None:
        outbound["nonce"] = nonce
    return json.dumps(outbound).encode("utf-8") + b"\n"


def document_request_batches(
    texts: Sequence[str], *, nonce: str | None, start_index: int = 0
) -> list[list[str]]:
    document_limit = document_batch_limit()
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
        if candidate_size > daemon_files.MAX_REQUEST_BYTES:
            if not current_batch:
                raise DaemonRequestTooLargeError(
                    f"embedding daemon document at index {index} needs {candidate_size} bytes; "
                    f"maximum request is {daemon_files.MAX_REQUEST_BYTES} bytes"
                )
            message: JsonObject = {"op": "embed_documents", "texts": current_batch}
            if len(_encode_request(message, nonce=nonce)) > daemon_files.MAX_REQUEST_BYTES:
                raise RuntimeError("embedding daemon document batch exceeds request bound")
            batches.append(current_batch)
            singleton_size = empty_frame_size + encoded_text_size
            if singleton_size > daemon_files.MAX_REQUEST_BYTES:
                raise DaemonRequestTooLargeError(
                    f"embedding daemon document at index {index} needs {singleton_size} bytes; "
                    f"maximum request is {daemon_files.MAX_REQUEST_BYTES} bytes"
                )
            current_batch = [text]
            batch_size = singleton_size
            continue
        current_batch.append(text)
        batch_size = candidate_size

    if current_batch:
        message = {"op": "embed_documents", "texts": current_batch}
        if len(_encode_request(message, nonce=nonce)) > daemon_files.MAX_REQUEST_BYTES:
            raise RuntimeError("embedding daemon document batch exceeds request bound")
        batches.append(current_batch)
    return batches


def _parse_outcome(line: bytes) -> _RequestOutcome:
    if not line:
        return _RequestOutcome(
            ok=False, error="embedding daemon closed the connection without a response"
        )
    response = daemon_files.json_object(json.loads(line.decode("utf-8")))
    if response.get("ok") is True:
        return _RequestOutcome(ok=True, result=response.get("result"))
    if response.get("busy") is True:
        raw_retry_after, raw_state = response.get("retry_after_sec"), response.get("state")
        retry_after_sec = (
            float(raw_retry_after)
            if isinstance(raw_retry_after, int | float)
            else daemon_files.SERVER_BUSY_WAIT_SEC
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


def read_remote_token(settings: SemanticSettings) -> str | None:
    if settings.token.value is not None:
        return settings.token.value
    return (
        daemon_files.read_token_file(settings.token_file.value)
        if settings.token_file.value is not None
        else None
    )


def can_connect_remote(endpoint: RemoteEndpoint, *, timeout_sec: float | None = None) -> bool:
    timeout = remote_connect_timeout_sec() if timeout_sec is None else timeout_sec
    return daemon_files.can_connect_remote(endpoint.host, endpoint.port, timeout_sec=timeout)


def _encode_checked(message: JsonObject, *, nonce: str | None) -> bytes:
    outbound = _encode_request(message, nonce=nonce)
    if len(outbound) > daemon_files.MAX_REQUEST_BYTES:
        raise DaemonRequestTooLargeError(
            f"embedding daemon request needs {len(outbound)} bytes; "
            f"maximum request is {daemon_files.MAX_REQUEST_BYTES} bytes"
        )
    return outbound


def request_once_remote(
    endpoint: RemoteEndpoint,
    message: JsonObject,
    *,
    token: str | None = None,
    timeout_sec: float = CLIENT_REQUEST_TIMEOUT_SEC,
    connect_timeout_sec: float | None = None,
) -> _RequestOutcome:
    """Send one Protocol 4 request to a remote ``tcp://`` or ``http://`` embedding daemon."""
    search_budget.check()
    outbound = _encode_checked(message, nonce=token)
    connect_timeout = (
        remote_connect_timeout_sec() if connect_timeout_sec is None else connect_timeout_sec
    )
    try:
        conn = socket.create_connection(
            (endpoint.host, endpoint.port), timeout=search_budget.remaining_timeout(connect_timeout)
        )
    except OSError as exc:
        search_budget.check()
        raise RemoteConnectError(f"cannot connect to {endpoint.url}: {exc}") from exc
    try:
        req_timeout = search_budget.remaining_timeout(timeout_sec)
        conn.settimeout(req_timeout)
        if endpoint.scheme == "http":
            raw = daemon_files.exchange_http_json(
                conn,
                host=endpoint.host,
                port=endpoint.port,
                path=endpoint.path,
                body=outbound,
                token=token,
                deadline=time.monotonic() + req_timeout,
            )
        else:
            conn.sendall(outbound)
            raw = daemon_files.read_line_limited(
                conn, max_bytes=daemon_files.MAX_RESPONSE_BYTES, timeout_sec=req_timeout
            )
    except TimeoutError:
        search_budget.check()
        raise
    finally:
        conn.close()
    return _parse_outcome(raw)


def request_once(
    path: Path,
    message: JsonObject,
    *,
    nonce: str | None = None,
    timeout_sec: float = CLIENT_REQUEST_TIMEOUT_SEC,
) -> _RequestOutcome:
    search_budget.check()
    outbound = _encode_checked(message, nonce=nonce)
    if not hasattr(socket, "AF_UNIX"):
        return _RequestOutcome(ok=False, error="embedding daemon IPC requires Unix domain sockets")
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.connect(str(path))
        daemon_files.verify_peer_uid(client)
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.sendall(outbound)
        line = daemon_files.read_line_limited(
            client,
            max_bytes=daemon_files.MAX_RESPONSE_BYTES,
            timeout_sec=search_budget.remaining_timeout(timeout_sec),
        )
    except TimeoutError:
        search_budget.check()
        raise
    finally:
        client.close()
    return _parse_outcome(line)
