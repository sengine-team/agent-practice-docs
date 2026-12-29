"""Embed daemon server: status and ensure ops, error marker, idle TTL and the serve loop."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import os
import socket
import stat
import threading
import time
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import daemon_connect, daemon_framing, daemon_names, daemon_stale
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.embedding import connections, requests, server_status
from agent_practice_docs.semantic.embedding import server as daemon
from agent_practice_docs.semantic.provider import DaemonConfiguration
from tests.semantic.daemon_support import _noop_loader_start

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.semantic.conftest import MakeHost


def _record_loader_start(started: list[bool]) -> Callable[..., None]:
    def record(*_args: object) -> None:
        started.append(True)

    return record


def test_status_op_reports_state_without_synchronous_model_load(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    started: list[bool] = []
    host = make_host()
    monkeypatch.setattr(host, "start_loading", _record_loader_start(started))
    monkeypatch.setattr(host, "loader_state", lambda: ("loading", None))

    def fail_load(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("status op must not load the model inside the request")

    monkeypatch.setattr(embed, "ensure_loaded", fail_load)
    monkeypatch.setattr(embed, "_load", fail_load)

    response = requests.handle({"op": "status"}, host)

    assert response["ok"] is True
    result = response["result"]
    assert isinstance(result, dict)
    assert result["state"] == "loading"
    assert result["available"] is False
    # ``status`` is now a pure read: it must NOT re-arm the background loader (that is ``ensure``).
    assert started == []


def test_ensure_op_kicks_loader_without_blocking(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    started: list[bool] = []
    host = make_host()
    monkeypatch.setattr(host, "start_loading", _record_loader_start(started))
    monkeypatch.setattr(host, "loader_state", lambda: ("loading", None))

    def fail_load(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ensure op must not load the model synchronously in the request")

    monkeypatch.setattr(embed, "ensure_loaded", fail_load)
    monkeypatch.setattr(embed, "_load", fail_load)

    response = requests.handle({"op": "ensure"}, host)

    assert response["ok"] is True
    result = response["result"]
    assert isinstance(result, dict)
    # ``ensure`` kicks the one-shot loader (re-arm) but reports without blocking on the load.
    assert started == [True]
    assert result["state"] == "loading"
    assert result["available"] is False


def test_default_protocol_four_configuration_rejects_experimental_rerank(
    make_host: MakeHost,
) -> None:
    configuration = daemon_names.default_configuration()

    assert configuration.protocol_version == daemon_names.PROTOCOL_VERSION
    assert configuration.supports_embeddings is True
    assert configuration.supports_rerank is False
    host = make_host()
    with pytest.raises(ValueError, match="unknown embedding daemon operation"):
        requests.handle({"op": "rerank", "query": "q", "documents": ["document"]}, host)


def test_status_op_reports_ready_state(
    make_host: MakeHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    host = make_host()
    monkeypatch.setattr(host, "start_loading", _noop_loader_start)
    monkeypatch.setattr(host, "loader_state", lambda: ("ready", None))
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1234")
    monkeypatch.setattr(embed, "model_device", lambda: "cuda:0")

    response = requests.handle({"op": "status"}, host)
    result = response["result"]
    assert isinstance(result, dict)
    assert result["state"] == "ready"
    assert result["available"] is True
    assert result["model_revision"] == "rev-1234"
    assert result["device"] == "cuda:0"


def test_status_op_reports_error_state_with_message(
    make_host: MakeHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = make_host()
    monkeypatch.setattr(host, "start_loading", _noop_loader_start)
    monkeypatch.setattr(host, "loader_state", lambda: ("error", "model load failed: boom"))

    response = requests.handle({"op": "status"}, host)
    result = response["result"]
    assert isinstance(result, dict)
    assert result["state"] == "error"
    assert result["available"] is False
    assert result["error"] == "model load failed: boom"


def test_read_semantic_error_returns_none_when_no_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)

    assert daemon_names.read_semantic_error() is None


def test_persist_and_read_semantic_error_round_trips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)

    server_status.persist_semantic_error(
        "model load failed: kaboom", path=daemon_names.socket_path()
    )
    assert daemon_names.read_semantic_error() == "model load failed: kaboom"

    server_status.persist_semantic_error(None, path=daemon_names.socket_path())
    assert daemon_names.read_semantic_error() is None


def test_loader_semantic_marker_uses_experimental_socket_and_preserves_production_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """Experimental loader failures and recovery never mutate the production marker."""
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    production_marker = daemon_names.semantic_error_path()
    server_status.persist_semantic_error("production failure", path=daemon_names.socket_path())
    production = daemon_names.default_configuration()
    experimental = DaemonConfiguration(
        identity=production.identity,
        protocol_version="test-experimental",
        socket_partition="test-experimental",
        device_component="cpu",
        command_builder=production.command_builder,
    )
    experimental_socket = tmp_path / "experimental.sock"
    experimental_marker = daemon_names.semantic_error_path(experimental_socket)
    monkeypatch.setattr(embed, "ensure_loaded", lambda: False)
    monkeypatch.setattr(embed, "last_error", lambda: "experimental failure")

    make_host(experimental_socket, experimental).load()

    assert production_marker.read_text(encoding="utf-8") == "production failure"
    assert experimental_marker.read_text(encoding="utf-8") == "experimental failure"

    monkeypatch.setattr(embed, "ensure_loaded", lambda: True)
    monkeypatch.setattr(embed, "degraded_reason", lambda: None, raising=False)
    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "test")
    make_host(experimental_socket, experimental).load()

    assert production_marker.read_text(encoding="utf-8") == "production failure"
    assert not experimental_marker.exists()


def test_read_semantic_error_is_none_when_semantic_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    server_status.persist_semantic_error("stale error", path=daemon_names.socket_path())
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")

    assert daemon_names.read_semantic_error() is None


def test_read_semantic_error_heals_stale_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marker older than the idle TTL is stale and must not keep surfacing.

    A transient daemon error persists the marker; the daemon then exits after its
    idle TTL and a later lexical reindex never refreshes it. read_semantic_error
    self-heals by ignoring a marker older than the idle TTL.
    """
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", raising=False)

    server_status.persist_semantic_error(
        "model load failed: transient", path=daemon_names.socket_path()
    )
    # Fresh marker still surfaces.
    assert daemon_names.read_semantic_error() == "model load failed: transient"

    # Backdate the marker well beyond the idle TTL: now stale and de-surfaced.
    marker = daemon_names.semantic_error_path()
    old = time.time() - (daemon_names.DEFAULT_IDLE_TTL_SEC + 60.0)
    os.utime(marker, (old, old))
    assert daemon_names.read_semantic_error() is None


def test_read_semantic_error_surfaces_fresh_marker_within_ttl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marker written within the idle TTL still surfaces (no false healing)."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", raising=False)

    server_status.persist_semantic_error(
        "model load failed: recent", path=daemon_names.socket_path()
    )
    marker = daemon_names.semantic_error_path()
    recent = time.time() - (daemon_names.DEFAULT_IDLE_TTL_SEC / 2.0)
    os.utime(marker, (recent, recent))
    assert daemon_names.read_semantic_error() == "model load failed: recent"


def test_idle_ttl_negative_means_never_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A negative idle TTL resolves to +inf, not 0.

    The documented owner recipe sets AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC=-1 to keep the daemon
    process alive as a stable rendezvous. The old parser clamped -1 to 0.0, which
    serve() reads as "exit after 0s idle" — the daemon died on startup. Guard against
    that regression: -1 must mean never exit.
    """
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "-1")
    assert daemon_names.idle_ttl_sec() == float("inf")
    # serve()'s idle-exit guard (idle_ttl_sec >= 0 and idle_for >= idle_ttl_sec) can
    # never fire against +inf, so the process stays up.
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "-0.5")
    assert daemon_names.idle_ttl_sec() == float("inf")


def test_idle_ttl_never_exit_marker_is_not_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under a never-exit daemon, an old semantic-error marker still surfaces.

    read_semantic_error() treats a marker older than the idle TTL as stale (the writing
    daemon has since exited). A never-exit daemon has an infinite lifetime, so its errors
    are never stale and must keep surfacing.
    """
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "-1")

    server_status.persist_semantic_error(
        "model load failed: persistent", path=daemon_names.socket_path()
    )
    marker = daemon_names.semantic_error_path()
    ancient = time.time() - (daemon_names.DEFAULT_IDLE_TTL_SEC * 1000.0)
    os.utime(marker, (ancient, ancient))
    assert daemon_names.read_semantic_error() == "model load failed: persistent"


def test_private_socket_is_created_with_owner_only_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "private.sock"

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True}

    monkeypatch.setattr(requests, "handle", fake_handle)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600

    thread.join(timeout=1)
    assert not thread.is_alive()


def test_serve_rejects_wrong_nonce(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "nonce.sock"

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True, "result": "accepted"}

    monkeypatch.setattr(requests, "handle", fake_handle)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=0.2, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(1)
        client.connect(str(path))
        client.sendall(json.dumps({"op": "status", "nonce": "wrong"}).encode("utf-8") + b"\n")
        line = client.recv(4096)
    finally:
        client.close()

    response = json.loads(line.decode("utf-8"))
    assert response["ok"] is False
    assert "nonce" in response["error"]

    assert embed_client.request_once(path, {"op": "status"}, nonce="secret").result == "accepted"
    thread.join(timeout=1)
    assert not thread.is_alive()


def test_readiness_probe_does_not_stop_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "probe.sock"

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True, "result": "alive"}

    monkeypatch.setattr(requests, "handle", fake_handle)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert daemon_connect.can_connect(path)
    assert embed_client.request_once(path, {"op": "status"}).result == "alive"

    thread.join(timeout=1)
    assert not thread.is_alive()


def test_stalled_connection_is_not_counted_as_daemon_activity(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    server, client = socket.socketpair()
    monkeypatch.setattr(connections, "SERVER_READ_TIMEOUT_SEC", 0.01)

    try:
        assert connections.serve_local(server, make_host(), None) == "ignored"
    finally:
        server.close()
        client.close()


def test_serve_stalled_client_does_not_block_accept_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "stalled.sock"

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True, "result": "alive"}

    monkeypatch.setattr(requests, "handle", fake_handle)
    monkeypatch.setattr(connections, "SERVER_READ_TIMEOUT_SEC", 0.05)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=0.3),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    stalled = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stalled.connect(str(path))
    stalled.sendall(b'{"op": "status"')

    result: list[object] = []

    def second_request() -> None:
        try:
            result.append(embed_client.request_once(path, {"op": "status"}).result)
        except Exception as exc:  # pragma: no cover - assertion reports the exception
            result.append(exc)

    requester = threading.Thread(target=second_request)
    requester.start()
    requester.join(timeout=0.2)
    completed_before_cleanup = not requester.is_alive()
    stalled.close()
    requester.join(timeout=1)
    thread.join(timeout=1)

    assert completed_before_cleanup
    assert result == ["alive"]
    assert not thread.is_alive()


def test_serve_drops_oversized_requests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "oversized.sock"
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", 32)

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True}

    monkeypatch.setattr(requests, "handle", fake_handle)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(1)
        client.connect(str(path))
        client.sendall(b'{"op":"' + b"x" * 64 + b'"}\n')
        line = client.recv(4096)
    finally:
        client.close()

    response = json.loads(line.decode("utf-8"))
    assert response["ok"] is False
    assert "too large" in response["error"]
    thread.join(timeout=1)
    assert not thread.is_alive()


def test_serve_connection_returns_error_after_draining_oversized_request(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", 32)
    server, client = socket.socketpair()

    host = make_host()

    def serve_connection() -> None:
        with server:
            connections.serve_local(server, host, None)

    thread = threading.Thread(target=serve_connection)
    thread.start()
    try:
        with client:
            frame = b'{"op":"' + b"x" * 40 + b'"}\n'
            client.settimeout(0.05)
            client.sendall(frame[:33])
            with pytest.raises(TimeoutError):
                client.recv(4096)
            client.settimeout(1.0)
            client.sendall(frame[33:])
            with client.makefile("rb") as replies:
                response = json.loads(replies.readline())
    finally:
        thread.join(timeout=1.0)

    assert response["ok"] is False
    assert "too large" in response["error"]
    assert not thread.is_alive()


def test_serve_bounds_oversized_request_without_newline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "oversized-without-newline.sock"
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", 32)
    handled_requests: list[dict[str, object]] = []

    def fake_handle(message: dict[str, object], *_args: object) -> dict[str, object]:
        handled_requests.append(message)
        return {"ok": True}

    monkeypatch.setattr(requests, "handle", fake_handle)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1.0
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.connect(str(path))
        client.sendall(b"x" * 65)
        thread.join(timeout=1.0)
        server_finished_while_peer_open = not thread.is_alive()
    finally:
        client.close()
    thread.join(timeout=1.0)

    assert handled_requests == []
    assert server_finished_while_peer_open
    assert not thread.is_alive()


def test_shutdown_requires_nonce_even_when_server_was_started_without_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "shutdown-no-nonce.sock"

    def fail_handle(_message: dict[str, object]) -> dict[str, object]:
        raise AssertionError("shutdown without a configured nonce must not reach handler")

    monkeypatch.setattr(requests, "handle", fail_handle)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=0.5),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(1)
        client.connect(str(path))
        client.sendall(json.dumps({"op": "shutdown"}).encode("utf-8") + b"\n")
        line = client.recv(4096)
    finally:
        client.close()

    response = json.loads(line.decode("utf-8"))
    assert response["ok"] is False
    assert "shutdown requires nonce" in response["error"]
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_read_line_limited_uses_total_timeout_not_per_recv() -> None:
    server, client = socket.socketpair()
    result: list[tuple[str, float]] = []

    def reader() -> None:
        start = time.monotonic()
        try:
            daemon_framing.read_line_limited(server, max_bytes=1024, timeout_sec=0.05)
            result.append(("returned", time.monotonic() - start))
        except Exception as exc:
            result.append((type(exc).__name__, time.monotonic() - start))

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        start = time.monotonic()
        while time.monotonic() - start < 0.15 and not result:
            client.sendall(b"x")
            time.sleep(0.02)
        thread.join(timeout=0.3)
    finally:
        client.close()
        server.close()

    assert result
    kind, elapsed = result[0]
    assert kind == "TimeoutError"
    assert elapsed < 0.12


def test_verify_peer_uid_rejects_unverifiable_peer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, client = socket.socketpair()

    def no_peer_uid(_conn: socket.socket) -> int | None:
        return None

    monkeypatch.setattr(daemon_connect, "_peer_uid", no_peer_uid)

    try:
        with pytest.raises(PermissionError, match="peer uid"):
            daemon_connect.verify_peer_uid(server)
    finally:
        server.close()
        client.close()


def test_serve_exits_after_idle_without_requests(tmp_path: Path) -> None:
    path = tmp_path / "idle.sock"

    assert daemon.serve(path, idle_ttl_sec=0.01) == 0
    assert not path.exists()


def test_failed_bind_leaves_the_other_daemons_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two daemons can race for one path; the loser must not delete the winner's socket."""
    path = tmp_path / "embed.sock"

    def ignore_socket(_path: Path) -> None:
        """Stand in for the race: the path was free when this daemon looked."""

    monkeypatch.setattr(daemon_stale, "remove_stale_socket_or_raise", ignore_socket)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as winner:
        winner.bind(str(path))
        winner.listen(1)
        with pytest.raises(OSError, match="in use"):
            daemon.serve(path, idle_ttl_sec=0.0)
        assert path.exists()
