"""Embed daemon control: loader_status reports without touching the loader or the daemon."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import socket
import stat
import threading
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_files,
    daemon_names,
    daemon_stale,
)
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.daemon_client import (
    control,
    daemon_state,
    recorded_process,
    startup,
    timeouts,
)
from agent_practice_docs.semantic.embedding import residency
from tests.semantic.daemon_support import (
    _always_can_connect,
    _bound_stale_socket,
    _forbidden_call,
    _loader_metadata,
    _ok,
)

if TYPE_CHECKING:
    from pathlib import Path


def _guard_daemon_side_effects(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Patch each named function of the client or the model host so calling it fails the test."""
    for name in names:
        owner = next(
            (
                module
                for module in (daemon_stale, embed_client, recorded_process, startup, control)
                if hasattr(module, name)
            ),
            residency.ModelHost,
        )
        monkeypatch.setattr(owner, name, _forbidden_call(name))


_LOADER_SIDE_EFFECT_GUARDS = (
    "ensure_daemon",
    "remove_stale_socket_or_raise",
    "remove_stale_metadata_or_raise",
    "unlink_removable_metadata",
    "stop_daemon",
    "kill_daemon",
    "start_loading",
    "load",
)


def test_loader_status_missing_socket_never_touches_loader_or_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-missing.sock"
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert result["available"] is False
    assert result["resident"] is False


@pytest.mark.parametrize(
    "response",
    [
        {
            "state": "idle",
            "resident": False,
            "available": False,
            "device": None,
            "device_policy": "auto",
            "model_revision": "unknown",
            "last_embed_age_sec": None,
            "degraded_reason": None,
        },
        {
            "state": "loading",
            "resident": False,
            "available": False,
            "device": None,
            "device_policy": "auto",
            "model_revision": "unknown",
            "last_embed_age_sec": None,
            "degraded_reason": None,
        },
        {
            "state": "ready",
            "resident": True,
            "available": True,
            "device": "cuda:0",
            "device_policy": "auto",
            "model_revision": "abc123",
            "last_embed_age_sec": 1.5,
            "degraded_reason": None,
        },
        {
            "state": "unloaded",
            "resident": False,
            "available": False,
            "device": None,
            "device_policy": "auto",
            "model_revision": "unknown",
            "last_embed_age_sec": 120.0,
            "degraded_reason": None,
        },
        {
            "state": "error",
            "resident": False,
            "available": False,
            "device": None,
            "device_policy": "auto",
            "model_revision": "unknown",
            "last_embed_age_sec": None,
            "degraded_reason": None,
            "error": "model download failed",
        },
    ],
    ids=["idle", "loading", "ready", "unloaded", "error"],
)
def test_loader_status_returns_daemon_response_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    response: dict[str, object],
) -> None:
    path = tmp_path / "loader-state.sock"
    metadata = _loader_metadata(path, nonce="loader-nonce")
    captured: list[tuple[Path, dict[str, object], str | None]] = []

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        request_path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        captured.append((request_path, message, nonce))
        return _ok(response)

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = daemon_state.loader_status(path)

    assert result == response
    assert captured == [(path, {"op": "status"}, "loader-nonce")]


def test_loader_status_unreadable_metadata_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-unreadable.sock"

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        raise PermissionError("embedding daemon metadata is not owned by this user")

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert "not owned by this user" in str(result["error"])


def test_loader_status_missing_nonce_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-missing-nonce.sock"
    metadata = _loader_metadata(path, nonce=None)

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return metadata

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert "no nonce" in str(result["error"])


def test_loader_status_empty_nonce_metadata_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-empty-nonce.sock"
    daemon_files.write_metadata(path, nonce="", pid=None, command=None)

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert "no nonce" in str(result["error"])


def test_loader_status_metadata_bound_to_another_socket_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-target.sock"
    other_path = tmp_path / "loader-other.sock"
    daemon_files.write_metadata(other_path, nonce="secret", pid=None, command=None)
    daemon_names.metadata_file_path(other_path).replace(daemon_names.metadata_file_path(path))

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert "does not match socket" in str(result["error"])


def test_loader_status_metadata_source_mismatch_is_not_a_binding_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connect-only client's own ``__file__`` never matches the owner daemon's recorded
    source (see pyproject.toml's ``semantic`` extra/dependency group: the lean
    client/bridge install never gains it). loader_status only reads state over the
    socket, so a differing ``source`` must not block it — only a differing ``socket``
    (checked elsewhere) should.
    """
    path = tmp_path / "loader-source.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": None,
                "nonce": "secret",
                "pid": None,
                "protocol": daemon_names.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-agent-practice-docs/daemon.py",
            }
        ),
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)
    response = {
        "state": "ready",
        "resident": True,
        "available": True,
        "device": "cuda:0",
        "device_policy": "auto",
        "model_revision": "abc123",
        "last_embed_age_sec": 1.5,
        "degraded_reason": None,
    }

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        return _ok(response)

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = daemon_state.loader_status(path)

    assert result == response


def test_loader_status_socket_request_failure_reports_unavailable_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-request-fail.sock"
    metadata = _loader_metadata(path)
    calls: list[Path] = []

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        request_path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> object | None:
        calls.append(request_path)
        raise ConnectionResetError("connection reset by peer")

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert calls == [path]
    assert "connection reset" in str(result["error"])


def test_loader_status_malformed_response_envelope_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-malformed.sock"
    metadata = _loader_metadata(path)

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> object | None:
        raise json.JSONDecodeError("bad envelope", "{", 0)

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert "bad envelope" in str(result["error"])


@pytest.mark.parametrize("reply", [None, "bad", 42, [1, 2, 3]], ids=["none", "str", "int", "list"])
def test_loader_status_non_dict_reply_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: object
) -> None:
    path = tmp_path / "loader-non-dict.sock"
    metadata = _loader_metadata(path)

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        return _ok(reply)

    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    assert "invalid status" in str(result["error"])


def test_loader_status_leaves_stale_socket_and_metadata_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-stale.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    _bound_stale_socket(path)
    path.chmod(0o600)
    daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    socket_before = path.lstat()
    metadata_before = metadata_path.read_bytes()

    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = daemon_state.loader_status(path)

    assert result["state"] == "unavailable"
    socket_after = path.lstat()
    assert socket_after.st_ino == socket_before.st_ino
    assert stat.S_IMODE(socket_after.st_mode) == stat.S_IMODE(socket_before.st_mode)
    assert metadata_path.read_bytes() == metadata_before


def test_loader_status_runtime_dir_permission_error_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runtime dir that ``prepare_runtime_dir`` rejects must degrade, never raise.

    ``socket_path()`` (the default-path resolution loader_status falls back to) routes
    through ``prepare_runtime_dir``, which raises ``PermissionError`` when the configured
    runtime path exists but is not a directory. That resolution must happen inside
    ``loader_status``'s guarded ``try`` so polling stays safe end to end.
    """
    blocked_dir = tmp_path / "not-a-directory"
    blocked_dir.write_text("not a directory", encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(blocked_dir))
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = daemon_state.loader_status()

    assert result["state"] == "unavailable"
    assert "not a directory" in str(result["error"])


def test_loader_status_uses_socket_path_default_when_no_path_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-default.sock"
    metadata = _loader_metadata(path)
    response: dict[str, object] = {
        "state": "idle",
        "resident": False,
        "available": False,
        "device": None,
        "device_policy": "auto",
        "model_revision": "unknown",
        "last_embed_age_sec": None,
        "degraded_reason": None,
    }
    captured: list[Path] = []

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        request_path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        captured.append(request_path)
        return _ok(response)

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(daemon_connect, "can_connect", _always_can_connect)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = daemon_state.loader_status()

    assert result == response
    assert captured == [path]


def test_loader_status_over_real_socket_surfaces_daemons_own_error_for_not_ok_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end over a real Unix socket: a daemon ``{"ok": false, ...}`` reply.

    ``request_once`` now preserves the daemon's own error text in a not-ok envelope
    instead of discarding it, so ``loader_status`` surfaces that exact text rather than a
    generic invalid-status message. This test drives the real wire path (no mocked
    ``request_once``) and pins that the daemon's own words survive end to end.
    """
    path = tmp_path / "loader-real.sock"
    daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    ready = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        path.chmod(0o600)
        sock.listen(2)
        # Bound wait: if loader_status bails out early (e.g. the can_connect probe times
        # out under load) the second accept() never arrives. Without this the thread blocks
        # interpreter shutdown forever, turning a flaky assertion into a silent CI hang.
        sock.settimeout(5)
        ready.set()
        # loader_status connects twice: first the can_connect liveness probe (connects and
        # closes without sending anything), then the real status request.
        probe, _ = sock.accept()
        probe.close()
        conn, _ = sock.accept()
        with conn, sock:
            conn.makefile("rb").readline()
            conn.sendall(
                json.dumps({"ok": False, "error": "model download failed"}).encode() + b"\n"
            )

    thread = threading.Thread(target=server, daemon=True)
    thread.start()
    assert ready.wait(timeout=1)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    try:
        result = daemon_state.loader_status(path)
    finally:
        thread.join(timeout=1)

    assert result["state"] == "unavailable"
    assert result["error"] == "model download failed"
