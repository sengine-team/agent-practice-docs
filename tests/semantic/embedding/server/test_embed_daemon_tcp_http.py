"""Tests for remote TCP and HTTP embedding daemon serving, auth and shutdown refusal."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.embedding import server as daemon
from agent_practice_docs.semantic.settings_values import RemoteEndpoint

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.semantic.provider import ModelIdentity


class _StubProvider:
    def __init__(self) -> None:
        self.loaded = False

    @property
    def identity(self) -> ModelIdentity:
        return daemon_names.production_identity()

    def ensure_loaded(self) -> bool:
        self.loaded = True
        return True

    def embed_query(self, text: str) -> list[float] | None:
        return [float(len(text)), 1.0]

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        return [[float(len(t)), 2.0] for t in texts]

    def unload(self) -> None:
        self.loaded = False

    def model_device(self) -> str | None:
        return "cuda:0" if self.loaded else None

    def model_revision(self) -> str:
        return "rev-server"

    def last_error(self) -> str | None:
        return None

    def degraded_reason(self) -> str | None:
        return None


def _start_tcp_server(
    token: str = "server-secret", idle_ttl_sec: float = 0.4
) -> tuple[int, threading.Thread]:
    bound: list[int] = []
    ready = threading.Event()
    provider = _StubProvider()

    def _on_bound(addr: tuple[str, int]) -> None:
        bound.append(addr[1])
        ready.set()

    thread = threading.Thread(
        target=daemon.serve_tcp,
        args=(("127.0.0.1", 0),),
        kwargs={
            "idle_ttl_sec": idle_ttl_sec,
            "expected_nonce": token,
            "provider": provider,
            "on_bound": _on_bound,
        },
        daemon=True,
    )
    thread.start()
    assert ready.wait(timeout=5.0), "TCP daemon did not bind in time"
    return bound[0], thread


def _wait_ready(endpoint: RemoteEndpoint, token: str) -> None:
    embed_client.request_once_remote(endpoint, {"op": "ensure"}, token=token)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        out = embed_client.request_once_remote(endpoint, {"op": "status"}, token=token)
        if out.ok and isinstance(out.result, dict):
            payload = cast("dict[str, object]", out.result)
            if payload.get("state") == "ready":
                return
        time.sleep(0.02)
    raise AssertionError("remote daemon did not become ready")


@pytest.mark.parametrize("scheme", ["tcp", "http"])
def test_tcp_and_http_serve_embeddings_and_reject_bad_auth_and_shutdown(
    scheme: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")
    port, thread = _start_tcp_server(token="server-secret", idle_ttl_sec=0.35)
    endpoint = RemoteEndpoint(
        scheme="tcp" if scheme == "tcp" else "http", host="127.0.0.1", port=port
    )
    try:
        _wait_ready(endpoint, "server-secret")
        query_out = embed_client.request_once_remote(
            endpoint, {"op": "embed_query", "text": "GET /doc HTTP/1.1"}, token="server-secret"
        )
        assert query_out.ok is True
        assert query_out.result == [17.0, 1.0]

        docs_out = embed_client.request_once_remote(
            endpoint, {"op": "embed_documents", "texts": ["a", "bc"]}, token="server-secret"
        )
        assert docs_out.ok is True
        assert docs_out.result == [[1.0, 2.0], [2.0, 2.0]]

        bad_auth = embed_client.request_once_remote(endpoint, {"op": "status"}, token="wrong-token")
        assert bad_auth.ok is False
        assert bad_auth.error is not None
        assert "nonce" in bad_auth.error

        shutdown_out = embed_client.request_once_remote(
            endpoint, {"op": "shutdown"}, token="server-secret"
        )
        assert shutdown_out.ok is False
        assert shutdown_out.error is not None
        assert "not permitted" in shutdown_out.error

        still_alive = embed_client.request_once_remote(
            endpoint, {"op": "status"}, token="server-secret"
        )
        assert still_alive.ok is True
    finally:
        thread.join(timeout=3.0)


def _exchange(port: int, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as conn:
        conn.sendall(request)
        return conn.recv(4096)


def test_http_get_status_requires_bearer_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")
    port, thread = _start_tcp_server(token="server-secret", idle_ttl_sec=0.35)
    try:
        raw = _exchange(
            port,
            b"GET /status HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Authorization: Bearer server-secret\r\nConnection: close\r\n\r\n",
        )
        assert b"HTTP/1.1 200 OK" in raw
        body = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
        assert body["ok"] is True

        without_token = b"GET /status HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        assert b"403 Forbidden" in _exchange(port, without_token)

        put = b"PUT / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        assert b"405 Method Not Allowed" in _exchange(port, put)
    finally:
        thread.join(timeout=3.0)


def test_deeply_nested_request_does_not_stop_the_server() -> None:
    port, thread = _start_tcp_server()
    assert b'"ok": false' in _exchange(port, b"[" * 200_000 + b"\n")
    assert thread.is_alive(), "the request stopped the server"


def test_serve_tcp_requires_token_and_cli_reads_token_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="authentication token"):
        daemon.serve_tcp(("127.0.0.1", 0), expected_nonce="   ")

    token_file = tmp_path / "embed.token"
    token_file.write_text("  file-secret-token \n", encoding="utf-8")
    captured: list[tuple[str, int, str, float]] = []

    def fake_serve_tcp(
        address: tuple[str, int], *, idle_ttl_sec: float, expected_nonce: str
    ) -> int:
        captured.append((*address, expected_nonce, idle_ttl_sec))
        return 0

    monkeypatch.setattr(daemon, "serve_tcp", fake_serve_tcp)
    monkeypatch.setattr(
        "sys.argv",
        ["daemon", "serve", "--listen", "192.0.2.10:8742", "--token-file", str(token_file)],
    )
    assert daemon.main() == 0
    assert captured == [("192.0.2.10", 8742, "file-secret-token", float("inf"))]

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_TOKEN_FILE", raising=False)
    listen = ["daemon", "serve", "--listen", "127.0.0.1:8742"]
    for argv, environment_token in ((listen, ""), ([*listen, "--nonce", ""], "unused")):
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_TOKEN", environment_token)
        monkeypatch.setattr("sys.argv", argv)
        with pytest.raises(SystemExit) as raised:
            daemon.main()
        assert raised.value.code == 2
