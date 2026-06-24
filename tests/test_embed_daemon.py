from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from docgraph import embed_daemon


def test_socket_path_is_stable_and_keyed_by_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(tmp_path))
    monkeypatch.setenv("DOCGRAPH_EMBED_DEVICE", "cuda:0")

    first = embed_daemon.socket_path()
    second = embed_daemon.socket_path()

    assert first == second
    assert first.parent == tmp_path
    assert first.name.startswith("embed-")
    assert first.suffix == ".sock"

    monkeypatch.setenv("DOCGRAPH_EMBED_DEVICE", "cpu")
    assert embed_daemon.socket_path() != first


def test_ensure_daemon_starts_once_under_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    connectable = iter([False, False, True])
    starts: list[dict[str, Any]] = []

    class FakePopen:
        def __init__(self, command: list[str], **kwargs: Any) -> None:
            starts.append({"command": command, **kwargs})

    def fake_can_connect(_path: Path, *, timeout_sec: float = 0.05) -> bool:
        return next(connectable, True)

    monkeypatch.setattr(embed_daemon, "_can_connect", fake_can_connect)

    def no_wait(_path: Path, _timeout_sec: float) -> None:
        return None

    monkeypatch.setattr(embed_daemon, "_wait_for_socket", no_wait)
    monkeypatch.setattr(embed_daemon.subprocess, "Popen", FakePopen)

    embed_daemon.ensure_daemon(path)
    embed_daemon.ensure_daemon(path)

    assert len(starts) == 1
    start = starts[0]
    assert start["command"][:3] == [embed_daemon.sys.executable, "-m", "docgraph.embed_daemon"]
    env = start["env"]
    assert env["DOCGRAPH_EMBED_DAEMON"] == "1"
    assert env["DOCGRAPH_SEMANTIC_MODE"] == "inproc"


def test_request_round_trips_json_to_existing_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    received: list[dict[str, object]] = []
    ready = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        sock.listen(1)
        ready.set()
        conn, _ = sock.accept()
        with conn, sock:
            line = conn.makefile("rb").readline()
            payload = json.loads(line.decode("utf-8"))
            received.append(payload)
            conn.sendall(json.dumps({"ok": True, "result": [0.25, 0.75]}).encode() + b"\n")

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(timeout=1)

    monkeypatch.setattr(embed_daemon, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(embed_daemon, "ensure_daemon", no_ensure)

    result = embed_daemon.request("embed_query", {"text": "hello"})

    thread.join(timeout=1)
    assert received == [{"op": "embed_query", "text": "hello"}]
    assert result == [0.25, 0.75]


def test_readiness_probe_does_not_stop_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "probe.sock"

    def fake_handle(_message: dict[str, object]) -> dict[str, object]:
        return {"ok": True, "result": "alive"}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not path.exists():
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert embed_daemon._can_connect(path)
    assert embed_daemon._request_once(path, {"op": "status"}) == "alive"

    thread.join(timeout=1)
    assert not thread.is_alive()


def test_serve_exits_after_idle_without_requests(tmp_path: Path) -> None:
    path = tmp_path / "idle.sock"

    assert embed_daemon.serve(path, idle_ttl_sec=0.01) == 0
    assert not path.exists()


def test_embed_availability_uses_daemon_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docgraph import embed

    calls: list[tuple[str, dict[str, object]]] = []

    def fake_request(op: str, payload: dict[str, object]) -> object:
        calls.append((op, payload))
        return {"available": True, "model_revision": "test-rev", "device": "cuda:0"}

    def fail_inproc_load() -> bool:
        raise AssertionError("caller process must not load the model in daemon mode")

    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("DOCGRAPH_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("DOCGRAPH_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(embed_daemon, "request", fake_request)
    monkeypatch.setattr(embed, "_load", fail_inproc_load)
    monkeypatch.setattr(embed, "_load_attempted", False)
    monkeypatch.setattr(embed, "_STATE", embed._EmbedState())
    embed._set_available(False)
    embed._set_model_revision("unknown")

    assert embed.is_available(load=True) is True
    assert embed.model_revision() == "test-rev"
    assert embed.model_device() == "cuda:0"
    assert calls == [("status", {})]


def test_embed_query_uses_daemon_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed

    calls: list[tuple[str, dict[str, object]]] = []

    def fake_request(op: str, payload: dict[str, object]) -> object:
        calls.append((op, payload))
        return [0.5] * embed.DIM

    def fail_inproc_load() -> bool:
        raise AssertionError("caller process must not load the model in daemon mode")

    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("DOCGRAPH_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("DOCGRAPH_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(embed_daemon, "request", fake_request)
    monkeypatch.setattr(embed, "_load", fail_inproc_load)
    monkeypatch.setattr(embed, "_load_attempted", False)
    monkeypatch.setattr(embed, "_STATE", embed._EmbedState())
    embed._set_available(False)
    embed._set_model_revision("unknown")

    assert embed.embed_query("hello") == [0.5] * embed.DIM
    assert calls == [("embed_query", {"text": "hello"})]
