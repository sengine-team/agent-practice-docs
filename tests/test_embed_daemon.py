from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from docgraph import embed_daemon


def _bound_stale_socket(path: Path) -> None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(path))
    finally:
        sock.close()


def _always_pid_alive(_pid: int) -> bool:
    return True


def _daemon_command(_pid: int) -> list[str]:
    return ["daemon"]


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


def test_socket_dir_creates_private_runtime_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(runtime_dir))

    path = embed_daemon.socket_path()

    assert path.parent == runtime_dir
    mode = stat.S_IMODE(runtime_dir.stat().st_mode)
    assert mode == 0o700


def test_socket_dir_repairs_overly_permissive_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(mode=0o777)
    os.chmod(runtime_dir, 0o777)
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(runtime_dir))

    embed_daemon.socket_path()

    mode = stat.S_IMODE(runtime_dir.stat().st_mode)
    assert mode == 0o700


def test_socket_dir_rejects_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    runtime_dir = tmp_path / "runtime-link"
    runtime_dir.symlink_to(real_dir, target_is_directory=True)
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(runtime_dir))

    with pytest.raises(PermissionError):
        embed_daemon.socket_path()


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


def test_ensure_daemon_does_not_unlink_non_socket_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    path.write_text("not a socket", encoding="utf-8")

    def cannot_connect(_path: Path, *, timeout_sec: float = 0.05) -> bool:
        return False

    monkeypatch.setattr(embed_daemon, "_can_connect", cannot_connect)

    with pytest.raises(RuntimeError, match="not a socket"):
        embed_daemon.ensure_daemon(path)

    assert path.exists()


def test_ensure_daemon_does_not_replace_socket_when_recorded_pid_is_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    command = embed_daemon._process_command(os.getpid())
    embed_daemon._write_metadata(path, nonce="secret", pid=os.getpid(), command=command)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn while recorded daemon pid is alive")

    monkeypatch.setattr(embed_daemon.subprocess, "Popen", FailPopen)

    try:
        with pytest.raises(RuntimeError, match="still alive"):
            embed_daemon.ensure_daemon(path)
        assert path.exists()
    finally:
        sock.close()


def test_ensure_daemon_does_not_spawn_when_live_metadata_exists_without_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    command = embed_daemon._process_command(os.getpid())
    assert command is not None
    embed_daemon._write_metadata(path, nonce="secret", pid=os.getpid(), command=command)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn while recorded daemon pid is alive")

    monkeypatch.setattr(embed_daemon.subprocess, "Popen", FailPopen)

    with pytest.raises(RuntimeError, match="still alive"):
        embed_daemon.ensure_daemon(path)

    assert embed_daemon._metadata_path(path).exists()


def test_ensure_daemon_replaces_socket_when_recorded_pid_command_mismatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    embed_daemon._write_metadata(
        path,
        nonce="secret",
        pid=os.getpid(),
        command=["/definitely/not/the/current/process"],
    )
    starts: list[list[str]] = []

    class FakePopen:
        pid = 123456

        def __init__(self, command: list[str], **_kwargs: object) -> None:
            starts.append(command)

    def no_wait(_path: Path, _timeout_sec: float) -> None:
        return None

    monkeypatch.setattr(embed_daemon.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(embed_daemon, "_wait_for_socket", no_wait)

    try:
        embed_daemon.ensure_daemon(path)
    finally:
        sock.close()

    assert len(starts) == 1


def test_remove_stale_socket_recovers_from_oversized_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    _bound_stale_socket(path)
    metadata_path.write_text("x" * (embed_daemon.MAX_METADATA_BYTES + 1), encoding="utf-8")
    os.chmod(metadata_path, 0o600)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_remove_stale_socket_recovers_from_invalid_json_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    _bound_stale_socket(path)
    metadata_path.write_text("{", encoding="utf-8")
    os.chmod(metadata_path, 0o600)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_missing_metadata_command_does_not_validate_live_pid(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    _bound_stale_socket(path)
    embed_daemon._write_metadata(path, nonce="secret", pid=os.getpid(), command=None)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_missing_nonce_metadata_does_not_validate_live_pid(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    command = embed_daemon._process_command(os.getpid())
    assert command is not None
    _bound_stale_socket(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": command,
                "pid": os.getpid(),
                "protocol": embed_daemon.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "test",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_non_private_metadata_is_recoverable_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    command = embed_daemon._process_command(os.getpid())
    assert command is not None
    _bound_stale_socket(path)
    embed_daemon._write_metadata(path, nonce="secret", pid=os.getpid(), command=command)
    os.chmod(metadata_path, 0o644)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_wrong_owner_metadata_raises_before_socket_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    _bound_stale_socket(path)
    embed_daemon._write_metadata(path, nonce="secret", pid=os.getpid(), command=["daemon"])
    metadata_identity = (metadata_path.lstat().st_dev, metadata_path.lstat().st_ino)
    is_owned_by_current_user = embed_daemon._is_owned_by_current_user

    def fake_is_owned_by_current_user(st_result: os.stat_result) -> bool:
        identity = (st_result.st_dev, st_result.st_ino)
        if identity == metadata_identity:
            return False
        return is_owned_by_current_user(st_result)

    monkeypatch.setattr(
        embed_daemon,
        "_is_owned_by_current_user",
        fake_is_owned_by_current_user,
    )

    with pytest.raises(PermissionError, match="metadata is not owned"):
        embed_daemon._remove_stale_socket_or_raise(path)

    assert path.exists()
    assert metadata_path.exists()


def test_read_metadata_rejects_symlink_without_following_target(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    target = tmp_path / "target.json"
    target.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": os.getpid(),
                "protocol": embed_daemon.PROTOCOL_VERSION,
            }
        ),
        encoding="utf-8",
    )
    metadata_path.symlink_to(target)

    with pytest.raises(PermissionError):
        embed_daemon._read_metadata(path)

    assert target.read_text(encoding="utf-8").startswith("{")


def test_stale_cleanup_unlinks_metadata_symlink_without_touching_target(
    tmp_path: Path,
) -> None:
    os.chmod(tmp_path, 0o700)
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    target = tmp_path / "target.json"
    target.write_text("keep", encoding="utf-8")
    _bound_stale_socket(path)
    metadata_path.symlink_to(target)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()
    assert target.read_text(encoding="utf-8") == "keep"


def test_open_private_lock_rejects_symlink(tmp_path: Path) -> None:
    lock_path = tmp_path / "embed.lock"
    target = tmp_path / "target.lock"
    target.write_bytes(b"")
    lock_path.symlink_to(target)

    with pytest.raises(PermissionError):
        embed_daemon._open_private_lock(lock_path)

    assert target.exists()


def test_unreadable_actual_command_does_not_validate_live_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    _bound_stale_socket(path)
    embed_daemon._write_metadata(
        path,
        nonce="secret",
        pid=os.getpid(),
        command=["/unreadable/daemon"],
    )

    def no_process_command(_pid: int) -> list[str] | None:
        return None

    monkeypatch.setattr(embed_daemon, "_process_command", no_process_command)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_non_regular_metadata_raises_before_socket_unlink(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    _bound_stale_socket(path)
    metadata_path.mkdir()

    with pytest.raises(PermissionError, match="metadata"):
        embed_daemon._remove_stale_socket_or_raise(path)

    assert path.exists()
    assert metadata_path.is_dir()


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


def test_request_does_not_replace_live_daemon_on_transport_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    path.write_text("placeholder", encoding="utf-8")
    ensure_calls: list[Path] = []

    monkeypatch.setattr(embed_daemon, "socket_path", lambda: path)

    def record_ensure(target: Path) -> None:
        ensure_calls.append(target)

    def can_connect(_path: Path, *, timeout_sec: float = 0.05) -> bool:
        return True

    monkeypatch.setattr(embed_daemon, "ensure_daemon", record_ensure)
    monkeypatch.setattr(embed_daemon, "_can_connect", can_connect)

    def raise_transport_error(*_args: object, **_kwargs: object) -> object:
        raise OSError("transient transport failure")

    monkeypatch.setattr(embed_daemon, "_request_once", raise_transport_error)

    # A connectable (alive) socket that fails the request is BUSY, not empty:
    # it must be surfaced as DaemonBusyError, never silently collapsed to None.
    with pytest.raises(embed_daemon.DaemonBusyError):
        embed_daemon.request("status", {})
    assert ensure_calls == [path]
    assert path.exists()


def test_request_raises_unavailable_when_daemon_cannot_be_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon, "socket_path", lambda: path)

    def fail_ensure(_target: Path) -> None:
        raise RuntimeError("embedding daemon did not start")

    monkeypatch.setattr(embed_daemon, "ensure_daemon", fail_ensure)

    with pytest.raises(embed_daemon.DaemonUnavailableError):
        embed_daemon.request("status", {})


def test_request_raises_busy_when_socket_alive_but_request_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"

    def no_ensure(_target: Path) -> None:
        return None

    def always_connectable(_path: Path, *, timeout_sec: float = 0.05) -> bool:
        return True

    monkeypatch.setattr(embed_daemon, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon, "ensure_daemon", no_ensure)
    monkeypatch.setattr(embed_daemon, "_can_connect", always_connectable)

    def raise_timeout(*_args: object, **_kwargs: object) -> object:
        raise TimeoutError("daemon busy loading model")

    monkeypatch.setattr(embed_daemon, "_request_once", raise_timeout)

    with pytest.raises(embed_daemon.DaemonBusyError):
        embed_daemon.request("status", {})


def test_status_op_reports_state_without_synchronous_model_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docgraph import embed

    started: list[bool] = []
    monkeypatch.setattr(embed_daemon, "_start_loader", lambda: started.append(True))
    monkeypatch.setattr(embed_daemon, "_loader_snapshot", lambda: ("loading", None))

    def fail_load(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("status op must not load the model inside the request")

    monkeypatch.setattr(embed, "ensure_loaded", fail_load)
    monkeypatch.setattr(embed, "_load", fail_load)

    response = embed_daemon._handle_request({"op": "status"})

    assert response["ok"] is True
    result = response["result"]
    assert isinstance(result, dict)
    assert result["state"] == "loading"
    assert result["available"] is False
    assert started == [True]


def test_status_op_reports_ready_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed

    monkeypatch.setattr(embed_daemon, "_start_loader", lambda: None)
    monkeypatch.setattr(embed_daemon, "_loader_snapshot", lambda: ("ready", None))
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1234")
    monkeypatch.setattr(embed, "model_device", lambda: "cuda:0")

    response = embed_daemon._handle_request({"op": "status"})
    result = response["result"]
    assert isinstance(result, dict)
    assert result["state"] == "ready"
    assert result["available"] is True
    assert result["model_revision"] == "rev-1234"
    assert result["device"] == "cuda:0"


def test_status_op_reports_error_state_with_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embed_daemon, "_start_loader", lambda: None)
    monkeypatch.setattr(
        embed_daemon, "_loader_snapshot", lambda: ("error", "model load failed: boom")
    )

    response = embed_daemon._handle_request({"op": "status"})
    result = response["result"]
    assert isinstance(result, dict)
    assert result["state"] == "error"
    assert result["available"] is False
    assert result["error"] == "model load failed: boom"


def test_read_semantic_error_returns_none_when_no_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)

    assert embed_daemon.read_semantic_error() is None


def test_persist_and_read_semantic_error_round_trips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)

    embed_daemon._persist_semantic_error("model load failed: kaboom")
    assert embed_daemon.read_semantic_error() == "model load failed: kaboom"

    embed_daemon._persist_semantic_error(None)
    assert embed_daemon.read_semantic_error() is None


def test_read_semantic_error_is_none_when_semantic_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    embed_daemon._persist_semantic_error("stale error")
    monkeypatch.setenv("DOCGRAPH_DISABLE_SEMANTIC", "1")

    assert embed_daemon.read_semantic_error() is None


def test_read_semantic_error_heals_stale_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marker older than the idle TTL is stale and must not keep surfacing.

    A transient daemon error persists the marker; the daemon then exits after its
    idle TTL and a later lexical reindex never refreshes it. read_semantic_error
    self-heals by ignoring a marker older than the idle TTL.
    """
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("DOCGRAPH_EMBED_IDLE_TTL_SEC", raising=False)

    embed_daemon._persist_semantic_error("model load failed: transient")
    # Fresh marker still surfaces.
    assert embed_daemon.read_semantic_error() == "model load failed: transient"

    # Backdate the marker well beyond the idle TTL: now stale and de-surfaced.
    marker = embed_daemon._semantic_error_path()
    old = time.time() - (embed_daemon.DEFAULT_IDLE_TTL_SEC + 60.0)
    os.utime(marker, (old, old))
    assert embed_daemon.read_semantic_error() is None


def test_read_semantic_error_surfaces_fresh_marker_within_ttl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marker written within the idle TTL still surfaces (no false healing)."""
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("DOCGRAPH_EMBED_IDLE_TTL_SEC", raising=False)

    embed_daemon._persist_semantic_error("model load failed: recent")
    marker = embed_daemon._semantic_error_path()
    recent = time.time() - (embed_daemon.DEFAULT_IDLE_TTL_SEC / 2.0)
    os.utime(marker, (recent, recent))
    assert embed_daemon.read_semantic_error() == "model load failed: recent"


def test_request_returns_none_for_invalid_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon._metadata_path(path)
    metadata_path.write_text("x" * (embed_daemon.MAX_METADATA_BYTES + 1), encoding="utf-8")
    request_calls: list[Path] = []

    monkeypatch.setattr(embed_daemon, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(embed_daemon, "ensure_daemon", no_ensure)

    def record_request_once(target: Path, *_args: object, **_kwargs: object) -> object:
        request_calls.append(target)
        return "unexpected"

    monkeypatch.setattr(embed_daemon, "_request_once", record_request_once)

    assert embed_daemon.request("status", {}) is None
    assert request_calls == []


def test_request_returns_none_for_oversized_daemon_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "oversized-response.sock"
    ready = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        sock.listen(1)
        ready.set()
        conn, _ = sock.accept()
        sock.close()
        with conn:
            conn.recv(4096)
            conn.sendall(b"x" * (embed_daemon.MAX_RESPONSE_BYTES + 1))

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(timeout=1)

    monkeypatch.setattr(embed_daemon, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(embed_daemon, "ensure_daemon", no_ensure)

    assert embed_daemon.request("status", {}) is None
    thread.join(timeout=1)


def test_private_socket_is_created_with_owner_only_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "private.sock"

    def fake_handle(_message: dict[str, object]) -> dict[str, object]:
        return {"ok": True}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600

    thread.join(timeout=1)
    assert not thread.is_alive()


def test_serve_rejects_wrong_nonce(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "nonce.sock"

    def fake_handle(_message: dict[str, object]) -> dict[str, object]:
        return {"ok": True, "result": "accepted"}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.2, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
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

    assert embed_daemon._request_once(path, {"op": "status"}, nonce="secret") == "accepted"
    thread.join(timeout=1)
    assert not thread.is_alive()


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
    while not embed_daemon._can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert embed_daemon._can_connect(path)
    assert embed_daemon._request_once(path, {"op": "status"}) == "alive"

    thread.join(timeout=1)
    assert not thread.is_alive()


def test_stalled_connection_is_not_counted_as_daemon_activity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, client = socket.socketpair()
    monkeypatch.setattr(embed_daemon, "SERVER_READ_TIMEOUT_SEC", 0.01)

    try:
        assert embed_daemon._serve_connection(server) is False
    finally:
        server.close()
        client.close()


def test_serve_stalled_client_does_not_block_accept_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "stalled.sock"

    def fake_handle(_message: dict[str, object]) -> dict[str, object]:
        return {"ok": True, "result": "alive"}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    monkeypatch.setattr(embed_daemon, "SERVER_READ_TIMEOUT_SEC", 0.05)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.3),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    stalled = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stalled.connect(str(path))
    stalled.sendall(b'{"op": "status"')

    result: list[object] = []

    def second_request() -> None:
        try:
            result.append(embed_daemon._request_once(path, {"op": "status"}))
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
    monkeypatch.setattr(embed_daemon, "MAX_REQUEST_BYTES", 32)

    def fake_handle(_message: dict[str, object]) -> dict[str, object]:
        return {"ok": True}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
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


def test_request_once_times_out_when_daemon_does_not_respond(tmp_path: Path) -> None:
    path = tmp_path / "silent.sock"
    ready = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        sock.listen(1)
        ready.set()
        conn, _ = sock.accept()
        with conn, sock:
            time.sleep(0.5)

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(timeout=1)

    start = time.monotonic()
    with pytest.raises(TimeoutError):
        embed_daemon._request_once(path, {"op": "status"}, timeout_sec=0.05)
    elapsed = time.monotonic() - start

    thread.join(timeout=1)
    assert elapsed < 0.3


def test_daemon_status_does_not_spawn_when_socket_is_missing(tmp_path: Path) -> None:
    path = tmp_path / "missing.sock"

    status = embed_daemon.daemon_status(path)

    assert status["socket"] == str(path)
    assert status["socket_exists"] is False
    assert status["connectable"] is False
    assert status["metadata_exists"] is False
    assert status["running"] is False
    assert "metadata_binding_error" not in status


def test_stop_daemon_sends_nonce_shutdown_without_spawning(tmp_path: Path) -> None:
    path = tmp_path / "shutdown.sock"
    embed_daemon._write_metadata(path, nonce="secret", pid=None, command=None)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    result = embed_daemon.stop_daemon(path, timeout_sec=1.0)

    thread.join(timeout=1)
    assert result["ok"] is True
    assert result["stopped"] is True
    assert not thread.is_alive()
    assert not path.exists()
    assert not embed_daemon._metadata_path(path).exists()


def test_stop_daemon_refuses_metadata_for_different_socket(tmp_path: Path) -> None:
    path = tmp_path / "shutdown-target.sock"
    other_path = tmp_path / "shutdown-other.sock"
    metadata_path = embed_daemon._metadata_path(path)
    embed_daemon._write_metadata(other_path, nonce="secret", pid=None, command=None)
    embed_daemon._metadata_path(other_path).replace(metadata_path)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    try:
        result = embed_daemon.stop_daemon(path, timeout_sec=0.2)

        assert result["ok"] is False
        assert result["stopped"] is False
        assert "does not match socket" in str(result["reason"])
        assert thread.is_alive()
    finally:
        if thread.is_alive() and path.exists():
            embed_daemon._request_once(
                path,
                {"op": "shutdown"},
                nonce="secret",
                timeout_sec=1.0,
            )
        thread.join(timeout=1)
        metadata_path.unlink(missing_ok=True)


def test_stop_daemon_refuses_metadata_for_different_source(tmp_path: Path) -> None:
    path = tmp_path / "shutdown-source.sock"
    metadata_path = embed_daemon._metadata_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": None,
                "nonce": "secret",
                "pid": None,
                "protocol": embed_daemon.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-docgraph/embed_daemon.py",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    try:
        result = embed_daemon.stop_daemon(path, timeout_sec=0.2)

        assert result["ok"] is False
        assert result["stopped"] is False
        assert "does not match source" in str(result["reason"])
        assert thread.is_alive()
    finally:
        if thread.is_alive() and path.exists():
            embed_daemon._request_once(
                path,
                {"op": "shutdown"},
                nonce="secret",
                timeout_sec=1.0,
            )
        thread.join(timeout=1)
        metadata_path.unlink(missing_ok=True)


def test_stop_daemon_requires_shutdown_ack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "shutdown-no-ack.sock"
    _bound_stale_socket(path)
    embed_daemon._write_metadata(path, nonce="secret", pid=None, command=None)

    def fake_can_connect(_path: Path, *, timeout_sec: float = 0.05) -> bool:
        return True

    def no_ack_request(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_daemon.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> object | None:
        return None

    def fake_wait_for_path_absent(_path: Path, _timeout_sec: float) -> bool:
        return True

    monkeypatch.setattr(embed_daemon, "_can_connect", fake_can_connect)
    monkeypatch.setattr(embed_daemon, "_request_once", no_ack_request)
    monkeypatch.setattr(embed_daemon, "_wait_for_path_absent", fake_wait_for_path_absent)

    result = embed_daemon.stop_daemon(path, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["stopped"] is False
    assert "shutdown was not acknowledged" in str(result["reason"])


def test_daemon_status_does_not_report_running_from_mismatched_metadata(
    tmp_path: Path,
) -> None:
    path = tmp_path / "status-target.sock"
    other_path = tmp_path / "status-other.sock"
    command = embed_daemon._process_command(os.getpid())
    assert command is not None
    embed_daemon._write_metadata(other_path, nonce="secret", pid=os.getpid(), command=command)
    embed_daemon._metadata_path(other_path).replace(embed_daemon._metadata_path(path))

    status = embed_daemon.daemon_status(path)

    assert status["socket_exists"] is False
    assert status["metadata_exists"] is True
    assert status["pid_alive"] is True
    assert status["command_matches"] is True
    assert status["running"] is False
    assert "does not match socket" in str(status["metadata_binding_error"])


def test_kill_daemon_signals_only_matching_recorded_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "kill.sock"
    metadata_path = embed_daemon._metadata_path(path)
    embed_daemon._write_metadata(path, nonce="secret", pid=4242, command=["daemon"])
    killed: list[tuple[int, int]] = []

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return not killed

    def fake_process_command(pid: int) -> list[str] | None:
        assert pid == 4242
        return ["daemon"]

    def fake_kill(pid: int, sig: int) -> None:
        killed.append((pid, sig))

    monkeypatch.setattr(embed_daemon, "_pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon, "_process_command", fake_process_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fake_kill)

    result = embed_daemon.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["killed"] is True
    assert result["pid"] == 4242
    assert result["signal"] == "SIGKILL"
    assert killed == [(4242, signal.SIGKILL)]
    assert not metadata_path.exists()


def test_kill_daemon_treats_non_child_zombie_as_exited(tmp_path: Path) -> None:
    path = tmp_path / "non-child-zombie.sock"
    metadata_path = embed_daemon._metadata_path(path)
    pid_file = tmp_path / "child.pid"
    parent_code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "open(sys.argv[1], 'w', encoding='utf-8').write(str(child.pid))\n"
        "time.sleep(30)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code, str(pid_file)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    child_pid: int | None = None
    try:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and child_pid is None:
            if pid_file.exists():
                child_pid = int(pid_file.read_text(encoding="utf-8"))
                break
            time.sleep(0.01)
        assert child_pid is not None
        command: list[str] | None = None
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline and command is None:
            command = embed_daemon._process_command(child_pid)
            if command is None:
                time.sleep(0.01)
        assert command is not None
        embed_daemon._write_metadata(path, nonce="secret", pid=child_pid, command=command)

        result = embed_daemon.kill_daemon(path, force=True, timeout_sec=1.0)

        assert result["ok"] is True
        assert result["killed"] is True
        assert not metadata_path.exists()
    finally:
        parent.kill()
        parent.wait(timeout=1)


def test_kill_daemon_refuses_command_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mismatch.sock"
    metadata_path = embed_daemon._metadata_path(path)
    embed_daemon._write_metadata(path, nonce="secret", pid=4242, command=["daemon"])

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return True

    def fake_process_command(pid: int) -> list[str] | None:
        assert pid == 4242
        return ["different-process"]

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal command-mismatched process")

    monkeypatch.setattr(embed_daemon, "_pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon, "_process_command", fake_process_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "recorded daemon is not alive" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_force_cleans_dead_recorded_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "dead-record.sock"
    metadata_path = embed_daemon._metadata_path(path)
    embed_daemon._write_metadata(path, nonce="secret", pid=4242, command=["daemon"])

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return False

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a dead recorded process")

    monkeypatch.setattr(embed_daemon, "_pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["killed"] is False
    assert result["cleaned_stale"] is True
    assert "already stopped" in str(result["reason"])
    assert not metadata_path.exists()


def test_kill_daemon_force_cleans_dead_metadata_from_old_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "dead-old-source.sock"
    metadata_path = embed_daemon._metadata_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": 4242,
                "protocol": embed_daemon.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/old-docgraph/embed_daemon.py",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return False

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a dead recorded process")

    monkeypatch.setattr(embed_daemon, "_pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["cleaned_stale"] is True
    assert not metadata_path.exists()


def test_kill_daemon_reaps_child_and_cleans_metadata(tmp_path: Path) -> None:
    path = tmp_path / "child-kill.sock"
    metadata_path = embed_daemon._metadata_path(path)
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 1
        command: list[str] | None = None
        while time.monotonic() < deadline and command is None:
            command = embed_daemon._process_command(process.pid)
            if command is None:
                time.sleep(0.01)
        assert command is not None
        embed_daemon._write_metadata(path, nonce="secret", pid=process.pid, command=command)

        result = embed_daemon.kill_daemon(path, force=True, timeout_sec=1.0)

        assert result["ok"] is True
        assert result["killed"] is True
        assert not metadata_path.exists()
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=1)
            except ChildProcessError:
                pass


def test_kill_daemon_refuses_metadata_missing_nonce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "missing-nonce.sock"
    metadata_path = embed_daemon._metadata_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "pid": 4242,
                "protocol": embed_daemon.PROTOCOL_VERSION,
                "socket": str(path),
                "source": str(Path(embed_daemon.__file__).resolve()),
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal when metadata is missing nonce")

    monkeypatch.setattr(embed_daemon, "_pid_is_alive", _always_pid_alive)
    monkeypatch.setattr(embed_daemon, "_process_command", _daemon_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "missing nonce" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_refuses_metadata_for_different_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "target.sock"
    other_path = tmp_path / "other.sock"
    metadata_path = embed_daemon._metadata_path(path)
    embed_daemon._write_metadata(other_path, nonce="secret", pid=4242, command=["daemon"])
    embed_daemon._metadata_path(other_path).replace(metadata_path)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal when metadata belongs to another socket")

    monkeypatch.setattr(embed_daemon, "_pid_is_alive", _always_pid_alive)
    monkeypatch.setattr(embed_daemon, "_process_command", _daemon_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "does not match socket" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_refuses_metadata_for_different_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source-mismatch.sock"
    metadata_path = embed_daemon._metadata_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": 4242,
                "protocol": embed_daemon.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-docgraph/embed_daemon.py",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal when metadata belongs to another source")

    monkeypatch.setattr(embed_daemon, "_pid_is_alive", _always_pid_alive)
    monkeypatch.setattr(embed_daemon, "_process_command", _daemon_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "does not match source" in str(result["reason"])
    assert metadata_path.exists()


def test_shutdown_requires_nonce_even_when_server_was_started_without_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "shutdown-no-nonce.sock"

    def fail_handle(_message: dict[str, object]) -> dict[str, object]:
        raise AssertionError("shutdown without a configured nonce must not reach handler")

    monkeypatch.setattr(embed_daemon, "_handle_request", fail_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.5),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon._can_connect(path):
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
            embed_daemon._read_line_limited(server, max_bytes=1024, timeout_sec=0.05)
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

    monkeypatch.setattr(embed_daemon, "_peer_uid", no_peer_uid)

    try:
        with pytest.raises(PermissionError, match="peer uid"):
            embed_daemon._verify_peer_uid(server)
    finally:
        server.close()
        client.close()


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


def _semantic_inproc_available() -> bool:
    """Detect whether the in-process semantic stack can load (requires --extra semantic)."""
    old_mode = os.environ.get("DOCGRAPH_SEMANTIC_MODE")
    os.environ["DOCGRAPH_SEMANTIC_MODE"] = "inproc"
    try:
        from docgraph import embed

        return embed.is_available(load=True)
    finally:
        if old_mode is None:
            os.environ.pop("DOCGRAPH_SEMANTIC_MODE", None)
        else:
            os.environ["DOCGRAPH_SEMANTIC_MODE"] = old_mode


@pytest.mark.skipif(
    not _semantic_inproc_available() and os.environ.get("DOCGRAPH_REQUIRE_SEMANTIC") != "1",
    reason="semantic extra not installed",
)
def test_build_index_semantic_recovers_via_daemon_shared_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow first load must WAIT on the daemon's one shared model, not fall to lexical."""
    import tempfile

    from docgraph import embed, embed_daemon
    from docgraph.config import load_config
    from docgraph.hybrid import HybridBackend
    from docgraph.indexer import build_index
    from tests.conftest import make_git_repo

    # A short AF_UNIX runtime dir: deep pytest tmp paths exceed the ~108-char socket limit.
    runtime = Path(tempfile.mkdtemp(prefix="dgsock-"))
    monkeypatch.setenv("DOCGRAPH_EMBED_SOCKET_DIR", str(runtime))
    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("DOCGRAPH_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("DOCGRAPH_EMBED_DAEMON", raising=False)
    monkeypatch.delenv("DOCGRAPH_SEMANTIC_FALLBACK", raising=False)
    monkeypatch.setattr(embed, "_inproc_fallback_active", False)

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(repo_root, {"docs/a.md": "# Alpha\n\nshared model body\n"})
    cfg = load_config(repo)
    db = repo / ".docgraph" / "index.db"
    db.parent.mkdir(exist_ok=True)

    try:
        idx = build_index(repo, cfg, db, semantic=True)
        assert isinstance(idx.backend, HybridBackend), (
            "semantic build must wait for the daemon's shared model and produce HybridBackend"
        )
    finally:
        embed_daemon.kill_daemon(force=True)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX only")
def test_reaper_reaps_recorded_exited_daemon() -> None:
    """Reaping an already-exited child removes the zombie; a second waitpid raises ChildProcessError."""
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    # os._exit(0) is nearly instant; 100 ms is conservative enough to guarantee a zombie.
    time.sleep(0.1)
    embed_daemon._reap_recorded_daemon(pid)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX only")
def test_reaper_is_noop_for_living_pid() -> None:
    """Reaping a living pid is a safe no-op: it must not raise and must not kill the child."""
    pid = os.fork()
    if pid == 0:
        time.sleep(5)
        os._exit(0)
    try:
        embed_daemon._reap_recorded_daemon(pid)  # living child → WNOHANG returns (0, 0)
    finally:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)  # reap for cleanup
