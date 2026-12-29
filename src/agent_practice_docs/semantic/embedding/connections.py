"""Read one request from a daemon connection, check who sent it, and write the reply."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import time
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.semantic import daemon_connect, daemon_framing
from agent_practice_docs.semantic.embedding import requests

if TYPE_CHECKING:
    import socket

    from agent_practice_docs.semantic.daemon_framing import FrameReader, JsonObject
    from agent_practice_docs.semantic.embedding.residency import ModelHost

logger = logging.getLogger(__name__)

SERVER_READ_TIMEOUT_SEC = 5.0

# "ignored" does not count as use of the daemon, so it does not put off the idle exit.
type Outcome = Literal["ignored", "served", "shutdown"]


def serve_local(conn: socket.socket, host: ModelHost, expected_nonce: str | None) -> Outcome:
    """Serve one Unix socket connection from this user."""
    try:
        daemon_connect.verify_peer_uid(conn)
        line = daemon_framing.read_line_limited(
            conn,
            max_bytes=daemon_framing.MAX_REQUEST_BYTES,
            timeout_sec=SERVER_READ_TIMEOUT_SEC,
            discard_after_limit=daemon_framing.MAX_REQUEST_BYTES,
        )
    except TimeoutError:
        return "ignored"
    except (OSError, ValueError) as exc:
        _send(conn, _refusal(exc))
        return "ignored"
    if not line:
        return "ignored"
    outcome, response = _answer_local(line, host, expected_nonce)
    _send(conn, response)
    return outcome


def _answer_local(
    line: bytes, host: ModelHost, expected_nonce: str | None
) -> tuple[Outcome, JsonObject]:
    try:
        request = daemon_framing.json_object(json.loads(line.decode("utf-8")))
        stopping = request.get("op") == "shutdown"
        if stopping and expected_nonce is None:
            raise PermissionError("embedding daemon shutdown requires nonce")
        daemon_connect.verify_token(request.get("nonce"), expected_nonce)
        response = requests.answer(request, host)
    except PermissionError as exc:
        return "ignored", _refusal(exc)
    except (ValueError, TypeError) as exc:
        return "served", _refusal(exc)
    except Exception as exc:
        logger.exception("embed daemon: a request failed")
        return "served", _refusal(exc)
    return "shutdown" if stopping and response.get("ok") is True else "served", response


def serve_remote(conn: socket.socket, host: ModelHost, expected_nonce: str | None) -> Outcome:
    """Serve one TCP connection: a JSON line, or an HTTP request with the same body."""
    reader = daemon_framing.FrameReader(conn, time.monotonic() + SERVER_READ_TIMEOUT_SEC)
    is_http = False
    try:
        line = reader.until(b"\n", max_bytes=daemon_framing.MAX_REQUEST_BYTES)
        if not line:
            return "ignored"
        is_http = re.match(rb"^[A-Z]+ \S+ HTTP/\d", line) is not None
        if is_http:
            request, token = _read_http_request(line, reader)
        else:
            request = daemon_framing.json_object(json.loads(line.decode("utf-8")))
            token = request.get("nonce")
        if request.get("op") == "shutdown":
            raise PermissionError("shutdown is not permitted over remote transport")
        daemon_connect.verify_token(token, expected_nonce)
    except TimeoutError:
        return "ignored"
    except (OSError, ValueError, TypeError, RecursionError, _HttpError) as exc:
        # Deeply nested JSON raises RecursionError.
        _refuse_remote(conn, exc, is_http=is_http)
        return "ignored"
    try:
        response = requests.answer(request, host)
    except (ValueError, TypeError) as exc:
        _refuse_remote(conn, exc, is_http=is_http)
        return "ignored"
    except Exception as exc:
        logger.exception("embed daemon: a remote request failed")
        _refuse_remote(conn, exc, is_http=is_http)
        return "ignored"
    if is_http:
        _send_http(conn, "200 OK", response)
    else:
        _send(conn, response)
    return "served"


class _HttpError(Exception):
    """An HTTP request that the daemon refuses with a status of its own."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


def _read_http_request(request_line: bytes, reader: FrameReader) -> tuple[JsonObject, object]:
    """Return the request and the token it carries."""
    method, target, *_version = request_line.decode("iso-8859-1").split(" ")
    # Put back the request line's end, so a request without headers still ends in a blank line.
    reader.pending[:0] = b"\r\n"
    headers = daemon_framing.parse_http_headers(
        reader.until(
            b"\r\n\r\n", max_bytes=daemon_framing.MAX_HTTP_HEADER_BYTES, require_marker=True
        )
    )
    if method == "GET":
        if target not in {"/status", "/health"}:
            raise _HttpError("404 Not Found", "not found")
        request: JsonObject = {"op": "status"}
    elif method == "POST":
        length = int(headers.get("content-length", "0"))
        if not (0 <= length <= daemon_framing.MAX_REQUEST_BYTES):
            raise _HttpError("413 Payload Too Large", "request too large")
        request = daemon_framing.json_object(json.loads(reader.exactly(length).decode("utf-8")))
    else:
        raise _HttpError("405 Method Not Allowed", f"unsupported {method}")
    authorization = headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return request, authorization[7:].strip()
    return request, request.get("nonce")


def _refusal(exc: Exception) -> JsonObject:
    return {"ok": False, "error": str(exc)}


def _refuse_remote(conn: socket.socket, exc: Exception, *, is_http: bool) -> None:
    if not is_http:
        _send(conn, _refusal(exc))
    elif isinstance(exc, _HttpError):
        _send_http(conn, exc.status, _refusal(exc))
    else:
        status = "403 Forbidden" if isinstance(exc, PermissionError) else "400 Bad Request"
        _send_http(conn, status, _refusal(exc))


def _send(conn: socket.socket, response: JsonObject) -> None:
    _send_bytes(conn, json.dumps(response).encode("utf-8") + b"\n")


def _send_http(conn: socket.socket, status: str, response: JsonObject) -> None:
    body = json.dumps(response).encode("utf-8") + b"\n"
    header = (
        f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    )
    _send_bytes(conn, header.encode("ascii") + body)


def _send_bytes(conn: socket.socket, data: bytes) -> None:
    with contextlib.suppress(OSError):
        conn.settimeout(SERVER_READ_TIMEOUT_SEC)
        conn.sendall(data)
