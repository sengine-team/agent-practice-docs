"""Embed daemon control: daemon_status and stop_daemon, including metadata binding checks."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import os
import threading
import time
from typing import TYPE_CHECKING, NoReturn

import pytest

from agent_practice_docs.semantic import daemon_connect, daemon_files, daemon_names, daemon_stale
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.daemon_client import (
    control,
    daemon_state,
    recorded_process,
    shutdown,
    timeouts,
)
from agent_practice_docs.semantic.embedding import server as daemon
from tests.semantic.daemon_support import always_can_connect, bound_stale_socket, ok_outcome

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def test_daemon_status_does_not_spawn_when_socket_is_missing(tmp_path: Path) -> None:
    path = tmp_path / "missing.sock"

    status = daemon_state.daemon_status(path)

    assert status["socket"] == str(path)
    assert status["socket_exists"] is False
    assert status["connectable"] is False
    assert status["metadata_exists"] is False
    assert status["running"] is False
    assert "metadata_binding_error" not in status


def test_stop_daemon_sends_nonce_shutdown_without_spawning(tmp_path: Path) -> None:
    path = tmp_path / "shutdown.sock"
    daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    result = control.stop_daemon(path, timeout_sec=1.0)

    thread.join(timeout=1)
    assert result["ok"] is True
    assert result["stopped"] is True
    assert not thread.is_alive()
    assert not path.exists()
    assert not daemon_names.metadata_file_path(path).exists()


def test_stop_daemon_keeps_a_socket_that_appears_after_the_old_one_went(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "restarted.sock"

    def restart_meanwhile(_pid: int | None, _timeout_sec: float) -> bool:
        bound_stale_socket(path)
        return True

    monkeypatch.setattr(recorded_process, "wait_for_exit", restart_meanwhile)

    shutdown._finish_stop(path, None, 0.1, None, daemon_state.daemon_status)

    assert path.exists()


def test_stop_daemon_refuses_metadata_for_different_socket(tmp_path: Path) -> None:
    path = tmp_path / "shutdown-target.sock"
    other_path = tmp_path / "shutdown-other.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    daemon_files.write_metadata(other_path, nonce="secret", pid=None, command=None)
    daemon_names.metadata_file_path(other_path).replace(metadata_path)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    try:
        result = control.stop_daemon(path, timeout_sec=0.2)

        assert result["ok"] is False
        assert result["stopped"] is False
        assert "does not match socket" in str(result["reason"])
        assert thread.is_alive()
    finally:
        if thread.is_alive() and path.exists():
            embed_client.request_once(
                path,
                {"op": "shutdown"},
                nonce="secret",
                timeout_sec=1.0,
            )
        thread.join(timeout=1)
        metadata_path.unlink(missing_ok=True)


def test_stop_daemon_accepts_metadata_from_a_different_source(tmp_path: Path) -> None:
    """Another install's source path no longer blocks stop: one daemon serves the machine."""
    path = tmp_path / "shutdown-source.sock"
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
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    try:
        result = control.stop_daemon(path, timeout_sec=1.0)

        assert result["ok"] is True, result
        assert result["stopped"] is True
    finally:
        if thread.is_alive() and path.exists():
            embed_client.request_once(
                path,
                {"op": "shutdown"},
                nonce="secret",
                timeout_sec=1.0,
            )
        thread.join(timeout=1)
        metadata_path.unlink(missing_ok=True)


def test_stop_daemon_requires_shutdown_ack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "shutdown-no-ack.sock"
    bound_stale_socket(path)
    daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)

    def fake_can_connect(
        _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
    ) -> bool:
        return True

    def no_ack_request(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        return ok_outcome(None)

    monkeypatch.setattr(daemon_connect, "can_connect", fake_can_connect)
    monkeypatch.setattr(embed_client, "request_once", no_ack_request)

    result = control.stop_daemon(path, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["stopped"] is False
    assert "shutdown was not acknowledged" in str(result["reason"])


def test_daemon_status_does_not_report_running_from_mismatched_metadata(
    tmp_path: Path,
) -> None:
    path = tmp_path / "status-target.sock"
    other_path = tmp_path / "status-other.sock"
    command = daemon_stale.process_command(os.getpid())
    assert command is not None
    daemon_files.write_metadata(other_path, nonce="secret", pid=os.getpid(), command=command)
    daemon_names.metadata_file_path(other_path).replace(daemon_names.metadata_file_path(path))

    status = daemon_state.daemon_status(path)

    assert status["socket_exists"] is False
    assert status["metadata_exists"] is True
    assert status["pid_alive"] is True
    assert status["command_matches"] is True
    assert status["running"] is False
    assert "does not match socket" in str(status["metadata_binding_error"])


def test_daemon_status_source_mismatch_reports_no_binding_error(tmp_path: Path) -> None:
    """The daemon's recorded ``source`` reflects wherever the owner process runs from
    (e.g. the project venv), which never matches a connect-only client's own
    ``__file__`` (the published wheel). daemon_status only reads state, so a differing
    ``source`` alone must not surface as a metadata_binding_error.
    """
    path = tmp_path / "status-source.sock"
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

    status = daemon_state.daemon_status(path)

    assert "metadata_binding_error" not in status


def test_daemon_status_socket_mismatch_still_reports_binding_error(tmp_path: Path) -> None:
    path = tmp_path / "status-target.sock"
    other_path = tmp_path / "status-other.sock"
    daemon_files.write_metadata(other_path, nonce="secret", pid=None, command=None)
    daemon_names.metadata_file_path(other_path).replace(daemon_names.metadata_file_path(path))

    status = daemon_state.daemon_status(path)

    assert "does not match socket" in str(status["metadata_binding_error"])


def test_daemon_status_connect_only_never_reaps_or_probes_recorded_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connect-only client does not share the owner's PID namespace, so the recorded
    pid can coincidentally name a real, alive, same-cmdline local process here (this test
    uses ``os.getpid()`` itself as that stand-in). daemon_status must not reap, signal, or
    read ``/proc`` for it, and ``running`` must come from ``connectable`` alone.
    """
    path = tmp_path / "connect-only-status.sock"
    bound_stale_socket(path)
    command = daemon_stale.process_command(os.getpid())
    assert command is not None
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(daemon_connect, "can_connect", always_can_connect)

    def _fail(name: str) -> Callable[..., NoReturn]:
        def _raise(*_args: object, **_kwargs: object) -> NoReturn:
            raise AssertionError(f"connect-only daemon_status must not call {name}")

        return _raise

    monkeypatch.setattr(recorded_process, "reap_recorded_daemon", _fail("_reap_recorded_daemon"))
    monkeypatch.setattr(daemon_stale, "pid_is_alive", _fail("pid_is_alive"))
    monkeypatch.setattr(daemon_stale, "process_command", _fail("process_command"))

    status = daemon_state.daemon_status(path)

    assert status["connectable"] is True
    assert status["pid"] == os.getpid()
    assert status["pid_alive"] is None
    assert status["command_matches"] is None
    assert status["running"] is True


def test_daemon_status_connect_only_running_not_inferred_from_foreign_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even when the socket is unreachable, a connect-only client must not report
    ``running`` True just because the recorded pid happens to match a locally alive,
    same-cmdline process in this namespace — connectivity is the only fact this
    namespace can honestly attest to.
    """
    path = tmp_path / "connect-only-unreachable.sock"
    command = daemon_stale.process_command(os.getpid())
    assert command is not None
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")

    def _fail(name: str) -> Callable[..., NoReturn]:
        def _raise(*_args: object, **_kwargs: object) -> NoReturn:
            raise AssertionError(f"connect-only daemon_status must not call {name}")

        return _raise

    monkeypatch.setattr(recorded_process, "reap_recorded_daemon", _fail("_reap_recorded_daemon"))
    monkeypatch.setattr(daemon_stale, "pid_is_alive", _fail("pid_is_alive"))
    monkeypatch.setattr(daemon_stale, "process_command", _fail("process_command"))

    status = daemon_state.daemon_status(path)

    assert status["connectable"] is False
    assert status["running"] is False
    assert status["pid_alive"] is None
    assert status["command_matches"] is None


def test_stop_daemon_refuses_in_connect_only_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connect-only client must refuse to control the shared owner's daemon, poking no pid."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(daemon_names, "socket_path", lambda: tmp_path / "shared.sock")

    def _fail_status(_path: Path | None = None) -> dict[str, object]:
        pytest.fail("connect-only stop must not call daemon_status / poke pids")

    monkeypatch.setattr(daemon_state, "daemon_status", _fail_status)

    result = control.stop_daemon()
    assert result["ok"] is False
    assert result["stopped"] is False
    assert "owner-only" in str(result["reason"])
