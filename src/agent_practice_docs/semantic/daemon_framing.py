"""Frame and read the messages exchanged with the embedding daemon."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core import search_budget

if TYPE_CHECKING:
    import socket

    from agent_practice_docs.semantic.settings_values import RemoteEndpoint

type JsonObject = dict[str, object]


# Server-side budget for one embed op to (a) acquire the model lock and (b) see the loader reach
# a terminal state, split across both waits. Bounds the connection well inside a client's
# request timeout so a client that gives up sees an honest busy reply instead of a live socket
# that never answers. Clients also read it as the default busy-retry hint.
SERVER_BUSY_WAIT_SEC = 2.0


MAX_REQUEST_BYTES = 1_048_576


MAX_RESPONSE_BYTES = 67_108_864


MAX_HTTP_HEADER_BYTES = 16_384


def busy_reply(state: str) -> JsonObject:
    """Tell the client that the daemon is alive and to ask again, not that the request failed."""
    return {
        "ok": False,
        "busy": True,
        "state": state,
        "retry_after_sec": SERVER_BUSY_WAIT_SEC,
    }


def json_object(value: object) -> JsonObject:
    if not isinstance(value, dict):
        raise TypeError("embedding daemon message must be a JSON object")
    return cast("JsonObject", value)


def read_line_limited(
    conn: socket.socket,
    *,
    max_bytes: int,
    timeout_sec: float,
    discard_after_limit: int = 0,
) -> bytes:
    """Read up to the first newline or the end of the stream.

    An oversized message is still read for *discard_after_limit* more bytes before the error, so
    that the peer can finish sending and then read the reply.
    """
    deadline = time.monotonic() + timeout_sec
    received = bytearray()
    while (room := max_bytes + discard_after_limit - len(received)) > 0:
        chunk = _recv_chunk(conn, min(4096, room), deadline=deadline)
        received.extend(chunk)
        if not chunk or b"\n" in chunk:
            if len(received) > max_bytes:
                break
            return bytes(received).partition(b"\n")[0]
    raise ValueError("embedding daemon message too large")


def _recv_chunk(conn: socket.socket, size: int, *, deadline: float) -> bytes:
    while True:
        search_budget.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("embedding daemon message read timed out")
        timeout = search_budget.remaining_timeout(remaining)
        if search_budget.current_budget() is not None:
            timeout = min(timeout, 0.05)
        conn.settimeout(timeout)
        try:
            return conn.recv(size)
        except TimeoutError:
            search_budget.check()
            if search_budget.current_budget() is not None and time.monotonic() < deadline:
                continue
            raise


@dataclass(slots=True)
class FrameReader:
    """Read delimited and fixed-size parts of one message, keeping what follows each part."""

    conn: socket.socket
    deadline: float
    pending: bytearray = field(default_factory=bytearray)

    def until(self, marker: bytes, *, max_bytes: int, require_marker: bool = False) -> bytes:
        """Return the bytes before *marker*, or all of them when the stream ends without it."""
        while marker not in self.pending:
            if len(self.pending) > max_bytes:
                raise ValueError("embedding daemon message too large")
            room = max_bytes - len(self.pending) + len(marker)
            chunk = _recv_chunk(self.conn, min(4096, room), deadline=self.deadline)
            if not chunk:
                if require_marker:
                    raise ValueError("embedding daemon message truncated before delimiter")
                break
            self.pending.extend(chunk)
        head, _marker, tail = self.pending.partition(marker)
        if len(head) > max_bytes:
            raise ValueError("embedding daemon message too large")
        self.pending = tail
        return bytes(head)

    def exactly(self, length: int) -> bytes:
        while len(self.pending) < length:
            chunk = _recv_chunk(
                self.conn, min(4096, length - len(self.pending)), deadline=self.deadline
            )
            if not chunk:
                raise ValueError("embedding daemon HTTP body truncated")
            self.pending.extend(chunk)
        return bytes(self.pending[:length])


def parse_http_headers(header_block: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for raw_hdr in header_block.split(b"\r\n"):
        name, sep, val = raw_hdr.decode("iso-8859-1").partition(":")
        if sep:
            headers[name.strip().lower()] = val.strip()
    return headers


def exchange_http_json(
    conn: socket.socket,
    endpoint: RemoteEndpoint,
    body: bytes,
    *,
    token: str | None,
    deadline: float,
) -> bytes:
    host = f"[{endpoint.host}]" if ":" in endpoint.host else endpoint.host
    auth_hdr = (
        f"Authorization: Bearer {token}\r\n"
        if token and all(0x20 <= ord(ch) < 0x7F for ch in token)
        else ""
    )
    header = (
        f"POST {endpoint.path} HTTP/1.1\r\nHost: {host}:{endpoint.port}\r\n"
        f"Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n{auth_hdr}Connection: close\r\n\r\n"
    ).encode("ascii")
    conn.sendall(header + body)
    reader = FrameReader(conn, deadline)
    header_block = reader.until(b"\r\n\r\n", max_bytes=MAX_HTTP_HEADER_BYTES, require_marker=True)
    headers = parse_http_headers(header_block.partition(b"\r\n")[2])
    if "content-length" in headers:
        length = int(headers["content-length"])
        if not (0 <= length <= MAX_RESPONSE_BYTES):
            raise ValueError("embedding daemon HTTP response too large")
        return reader.exactly(length)
    return reader.until(b"\n", max_bytes=MAX_RESPONSE_BYTES)
