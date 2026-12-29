"""Request and recovery logic for the embedding daemon client."""

from __future__ import annotations

import json
import logging
import socket
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic import daemon_connect, daemon_framing
from agent_practice_docs.semantic.daemon_client import timeouts

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.settings_values import RemoteEndpoint, SemanticSettings

logger = logging.getLogger(__name__)


class DaemonUnavailableError(RuntimeError):
    """The embedding daemon could not be started or contacted at all (empty)."""


class DaemonBusyError(RuntimeError):
    """The embedding daemon socket is alive but did not answer the request (busy)."""


# What a failed exchange with a daemon raises. ``SearchDeadlineExceeded`` is one of these too, so
# code that must let it through catches it first.
TRANSPORT_ERRORS = (OSError, ValueError)


class RemoteConnectError(OSError):
    """Failed to open a TCP connection to the configured remote embedding daemon."""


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


def client_timeout_sec(message: JsonObject, *, nonce: str | None) -> float:
    """Per-request client timeout: size-scaled for embed ops, flat for control ops."""
    if message.get("op") not in {"embed_query", "embed_documents"}:
        return timeouts.CLIENT_REQUEST_TIMEOUT_SEC
    return timeouts.embed_request_timeout_sec(len(encode_request(message, nonce=nonce)))


def _retry_busy(
    call: Callable[[float], RequestOutcome], *, timeout_sec: float, budget: timeouts.RetryBudget
) -> object | None:
    busy_responses = 0
    while True:
        search_budget.check()
        elapsed = budget.elapsed()
        if elapsed >= budget.deadline_sec:
            raise DaemonBusyError(
                f"embedding daemon is busy: {elapsed:.1f}s elapsed across {busy_responses} busy responses"
            )
        outcome = call(
            search_budget.remaining_timeout(min(timeout_sec, budget.deadline_sec - elapsed))
        )
        search_budget.check()
        if outcome.ok:
            return outcome.result
        if not outcome.busy:
            return None
        busy_responses += 1
        remaining = budget.deadline_sec - budget.elapsed()
        if remaining > 0:
            pause = timeouts.busy_retry_sleep_sec(busy_responses, outcome.retry_after_sec)
            search_budget.sleep(min(pause, remaining))


def send_embed_frame(
    path: Path,
    message: JsonObject,
    *,
    nonce: str | None,
    timeout_sec: float,
    budget: timeouts.RetryBudget,
) -> object | None:
    return _retry_busy(
        lambda t: request_once(path, message, nonce=nonce, timeout_sec=t),
        timeout_sec=timeout_sec,
        budget=budget,
    )


def send_remote_frame(
    endpoint: RemoteEndpoint,
    message: JsonObject,
    *,
    token: str | None,
    timeout_sec: float,
    budget: timeouts.RetryBudget,
) -> object | None:
    return _retry_busy(
        lambda t: request_once_remote(endpoint, message, token=token, timeout_sec=t),
        timeout_sec=timeout_sec,
        budget=budget,
    )


def encode_request(message: JsonObject, *, nonce: str | None) -> bytes:
    outbound = dict(message)
    if nonce is not None:
        outbound["nonce"] = nonce
    return json.dumps(outbound).encode("utf-8") + b"\n"


def _parse_outcome(line: bytes) -> RequestOutcome:
    if not line:
        return RequestOutcome(
            ok=False, error="embedding daemon closed the connection without a response"
        )
    response = daemon_framing.json_object(json.loads(line.decode("utf-8")))
    if response.get("ok") is True:
        return RequestOutcome(ok=True, result=response.get("result"))
    if response.get("busy") is True:
        raw_retry_after, raw_state = response.get("retry_after_sec"), response.get("state")
        retry_after_sec = (
            float(raw_retry_after)
            if isinstance(raw_retry_after, int | float)
            else daemon_framing.SERVER_BUSY_WAIT_SEC
        )
        return RequestOutcome(
            ok=False,
            busy=True,
            retry_after_sec=retry_after_sec,
            state=raw_state if isinstance(raw_state, str) else None,
        )
    raw_error = response.get("error")
    return RequestOutcome(
        ok=False,
        error=raw_error if isinstance(raw_error, str) else "embedding daemon returned an error",
    )


def read_remote_token(settings: SemanticSettings) -> str | None:
    if settings.token.value is not None:
        return settings.token.value
    return (
        daemon_connect.read_token_file(settings.token_file.value)
        if settings.token_file.value is not None
        else None
    )


def can_connect_remote(endpoint: RemoteEndpoint, *, timeout_sec: float | None = None) -> bool:
    timeout = timeouts.remote_connect_timeout_sec() if timeout_sec is None else timeout_sec
    return daemon_connect.can_connect_remote(endpoint.host, endpoint.port, timeout_sec=timeout)


def _encode_checked(message: JsonObject, *, nonce: str | None) -> bytes:
    outbound = encode_request(message, nonce=nonce)
    if len(outbound) > daemon_framing.MAX_REQUEST_BYTES:
        raise DaemonRequestTooLargeError(
            f"embedding daemon request needs {len(outbound)} bytes; "
            f"maximum request is {daemon_framing.MAX_REQUEST_BYTES} bytes"
        )
    return outbound


def request_once_remote(
    endpoint: RemoteEndpoint,
    message: JsonObject,
    *,
    token: str | None = None,
    timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    connect_timeout_sec: float | None = None,
) -> RequestOutcome:
    """Send one Protocol 4 request to a remote ``tcp://`` or ``http://`` embedding daemon."""
    search_budget.check()
    outbound = _encode_checked(message, nonce=token)
    connect_timeout = (
        timeouts.remote_connect_timeout_sec()
        if connect_timeout_sec is None
        else connect_timeout_sec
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
            raw = daemon_framing.exchange_http_json(
                conn,
                endpoint,
                outbound,
                token=token,
                deadline=time.monotonic() + req_timeout,
            )
        else:
            conn.sendall(outbound)
            raw = daemon_framing.read_line_limited(
                conn, max_bytes=daemon_framing.MAX_RESPONSE_BYTES, timeout_sec=req_timeout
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
    timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
) -> RequestOutcome:
    search_budget.check()
    outbound = _encode_checked(message, nonce=nonce)
    if not hasattr(socket, "AF_UNIX"):
        return RequestOutcome(ok=False, error="embedding daemon IPC requires Unix domain sockets")
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.connect(str(path))
        daemon_connect.verify_peer_uid(client)
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.sendall(outbound)
        line = daemon_framing.read_line_limited(
            client,
            max_bytes=daemon_framing.MAX_RESPONSE_BYTES,
            timeout_sec=search_budget.remaining_timeout(timeout_sec),
        )
    except TimeoutError:
        search_budget.check()
        raise
    finally:
        client.close()
    return _parse_outcome(line)
