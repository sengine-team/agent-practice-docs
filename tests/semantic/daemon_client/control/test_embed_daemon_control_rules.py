"""Who may start, stop and kill the shared embedding daemon, and what a client says when it cannot.

Covers the cause-specific missing-daemon messages and the stop/kill binding to the socket and the
daemon's own command line rather than to the install that started it.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.semantic import daemon_connect, daemon_names, daemon_stale, settings_file
from agent_practice_docs.semantic import settings as semantic_settings
from agent_practice_docs.semantic.daemon_client import (
    client,
    control,
    daemon_state,
    readiness,
    shutdown,
    startup,
)
from agent_practice_docs.semantic.embedding import server as daemon

runner = CliRunner()

_EXTRA_HINT = "agent-practice-docs embed-daemon up from an install with the semantic extra"
_OTHER_INSTALL_SOURCE = "/opt/install-a/agent_practice_docs/daemon.py"


def _write_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str) -> Path:
    path = tmp_path / "machine-settings.toml"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    return path


def _forbid_spawn(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn a daemon")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)


# --- Missing-daemon messages, one per cause -------------------------------------------------


def test_missing_daemon_message_without_semantic_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "auto"\n')
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: False)
    _forbid_spawn(monkeypatch)
    target = tmp_path / "embed.sock"

    with pytest.raises(client.DaemonUnavailableError) as raised:
        startup.ensure_daemon(target)

    assert str(raised.value) == (
        f"no shared embedding daemon at {target}; start one with {_EXTRA_HINT}, "
        f'or set mode = "lexical" in {settings}'
    )


def test_missing_daemon_message_for_start_never_in_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "never"\n')
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    _forbid_spawn(monkeypatch)
    target = tmp_path / "embed.sock"

    with pytest.raises(client.DaemonUnavailableError) as raised:
        startup.ensure_daemon(target)

    assert str(raised.value) == (
        f'no shared embedding daemon at {target}; this client only connects (start = "never"). '
        f'Start the daemon\'s owner, or set start = "auto" or mode = "lexical" in {settings}'
    )


def test_missing_daemon_message_for_connect_only_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _write_settings(monkeypatch, tmp_path, "")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    _forbid_spawn(monkeypatch)
    target = tmp_path / "embed.sock"

    with pytest.raises(client.DaemonUnavailableError) as raised:
        startup.ensure_daemon(target)

    assert str(raised.value) == (
        f"no shared embedding daemon at {target}; this client only connects "
        "(AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1). Start the daemon's owner, or unset "
        f'AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY, or set mode = "lexical" in {settings}'
    )


def test_missing_daemon_message_for_explicit_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = tmp_path / "foreign" / "shared.sock"
    settings = _write_settings(
        monkeypatch, tmp_path, f'[semantic]\nstart = "auto"\nendpoint = "unix://{endpoint}"\n'
    )
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    _forbid_spawn(monkeypatch)

    with pytest.raises(client.DaemonUnavailableError) as raised:
        startup.ensure_daemon()

    assert str(raised.value) == (
        f"no shared embedding daemon at {endpoint}; this endpoint is set in {settings}, so only "
        f'its owner can start it. Start that daemon, or set mode = "lexical" in {settings}'
    )


def test_connect_only_request_failure_is_not_called_a_failed_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "never"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "sockets"))
    _forbid_spawn(monkeypatch)
    target = daemon_names.socket_path()
    expected = (
        f'no shared embedding daemon at {target}; this client only connects (start = "never"). '
        f'Start the daemon\'s owner, or set start = "auto" or mode = "lexical" in {settings}'
    )

    with pytest.raises(client.DaemonUnavailableError) as raised:
        control.request("status", {})
    assert str(raised.value) == expected

    with pytest.raises(client.DaemonUnavailableError) as documents:
        control.request_document_embeddings(["text"])
    assert str(documents.value) == expected

    assert readiness.ensure_ready(0.1)["error"] == expected


def test_start_never_never_spawns_for_explicit_up_start_and_warm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "never"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "sockets"))
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    _forbid_spawn(monkeypatch)

    for command in (["embed-daemon", "up", "--wait", "0.1"], ["embed-daemon", "warm", "-w", "0.1"]):
        result = runner.invoke(app, command)
        assert result.exit_code == 1, result.output
        assert 'only connects (start = "never")' in json.loads(result.output)["error"]
    started = runner.invoke(app, ["embed-daemon", "start"])
    assert started.exit_code == 1, started.output
    assert 'only connects (start = "never")' in json.loads(started.output)["error"]
    assert readiness.ensure_ready(0.1, spawn=True)["state"] == "unavailable"


def test_missing_daemon_message_when_home_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("AGENT_PRACTICE_DOCS_CONFIG", "XDG_CONFIG_HOME", "HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings_file, "SYSTEM_SETTINGS_PATH", tmp_path / "absent.toml")

    def no_home() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(semantic_settings.Path, "home", staticmethod(no_home))
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: False)
    target = tmp_path / "embed.sock"

    with pytest.raises(client.DaemonUnavailableError) as raised:
        startup.ensure_daemon(target)

    assert str(raised.value).endswith(
        'set mode = "lexical" in the user settings file (home directory unknown)'
    )


# --- Stop and kill bind to the socket and the daemon's command line ------------------------


def _start_real_daemon(path: Path, nonce: str) -> subprocess.Popen[bytes]:
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "agent_practice_docs.semantic.daemon",
            "serve",
            "--socket",
            str(path),
            "--idle-ttl-sec",
            "30",
            "--nonce",
            nonce,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 20
    while not daemon_connect.can_connect(path):
        if process.poll() is not None or time.monotonic() > deadline:
            process.kill()
            raise AssertionError("test daemon did not start")
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=0.02)
    return process


def _write_foreign_metadata(
    path: Path, *, nonce: str, pid: int | None, command: list[str] | None
) -> None:
    """Write metadata as another install would: its own executable and source path."""
    metadata_path = daemon_names.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": command,
                "nonce": nonce,
                "pid": pid,
                "protocol": daemon_names.PROTOCOL_VERSION,
                "socket": str(path),
                "source": _OTHER_INSTALL_SOURCE,
            }
        ),
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()
        process.wait(timeout=5)


@pytest.mark.parametrize("semantic_extra", [True, False])
def test_stop_accepts_a_daemon_started_by_another_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, semantic_extra: bool
) -> None:
    """Install B, with or without Torch, stops the machine daemon install A started."""
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: semantic_extra)
    path = tmp_path / "d.sock"
    process = _start_real_daemon(path, "secret")
    try:
        command = daemon_stale.process_command(process.pid)
        assert command is not None
        recorded = ["/opt/install-a/bin/python", *command[1:]]
        _write_foreign_metadata(path, nonce="secret", pid=process.pid, command=recorded)

        result = control.stop_daemon(path, timeout_sec=5.0)

        assert result["ok"] is True, result
        assert result["stopped"] is True
        assert not path.exists()
        assert not daemon_names.metadata_file_path(path).exists()
    finally:
        _stop_process(process)


def _serve_in_thread(path: Path, nonce: str) -> threading.Thread:
    ready = threading.Event()
    thread = threading.Thread(
        target=lambda: daemon.serve(
            path, idle_ttl_sec=30.0, expected_nonce=nonce, on_ready=ready.set
        ),
    )
    thread.start()
    assert ready.wait(timeout=2.0), "test daemon thread did not become ready"
    return thread


def _shutdown_thread(thread: threading.Thread, path: Path, nonce: str) -> None:
    if thread.is_alive() and path.exists():
        client.request_once(path, {"op": "shutdown"}, nonce=nonce, timeout_sec=1.0)
    thread.join(timeout=2)
    daemon_names.metadata_file_path(path).unlink(missing_ok=True)


def test_stop_refuses_a_recorded_pid_that_is_not_the_daemon(tmp_path: Path) -> None:
    """The recorded pid is this pytest process, whose command line serves no socket."""
    path = tmp_path / "reused.sock"
    thread = _serve_in_thread(path, "secret")
    try:
        _write_foreign_metadata(path, nonce="secret", pid=os.getpid(), command=["daemon"])

        result = control.stop_daemon(path, timeout_sec=0.2)

        assert result["ok"] is False
        assert result["reason"] == (
            f"recorded daemon pid {os.getpid()} is not an embedding daemon serving {path}"
        )
        assert thread.is_alive()
    finally:
        _shutdown_thread(thread, path, "secret")


def test_kill_refuses_a_daemon_serving_another_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mine.sock"
    other_command = [
        "/usr/bin/python",
        "-m",
        "agent_practice_docs.semantic.daemon",
        "serve",
        "--socket",
        str(tmp_path / "other.sock"),
    ]
    _write_foreign_metadata(path, nonce="secret", pid=4242, command=other_command)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a daemon for another socket")

    def alive(_pid: int) -> bool:
        return True

    def serving_other(_pid: int) -> list[str]:
        return other_command

    monkeypatch.setattr(daemon_stale, "pid_is_alive", alive)
    monkeypatch.setattr(daemon_stale, "process_command", serving_other)
    monkeypatch.setattr(shutdown.os, "kill", fail_kill)

    result = control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["reason"] == f"recorded daemon pid 4242 is not an embedding daemon serving {path}"


def test_kill_accepts_a_daemon_started_by_another_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: False)
    path = tmp_path / "k.sock"
    process = _start_real_daemon(path, "secret")
    try:
        command = daemon_stale.process_command(process.pid)
        assert command is not None
        _write_foreign_metadata(path, nonce="secret", pid=process.pid, command=command)

        result = control.kill_daemon(path, force=True, timeout_sec=5.0)
        # The daemon runs several threads; cleanup must wait until all of them are gone.
        assert result.get("reason") is None
        assert result.get("cleanup_error") is None
        assert result["ok"] is True
        assert result["killed"] is True
    finally:
        _stop_process(process)


def test_stop_falls_back_to_metadata_checks_without_proc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without /proc the command line cannot be read; the socket and nonce checks still apply."""
    path = tmp_path / "noproc.sock"
    thread = _serve_in_thread(path, "secret")
    monkeypatch.setattr(daemon_stale, "proc_available", lambda: False)
    try:
        _write_foreign_metadata(path, nonce="secret", pid=None, command=None)

        result = control.stop_daemon(path, timeout_sec=1.0)

        assert result["ok"] is True, result
    finally:
        _shutdown_thread(thread, path, "secret")


@pytest.mark.parametrize(
    "body",
    ['[semantic]\nstart = "never"\n', '[semantic]\nendpoint = "unix:///run/owner/shared.sock"\n'],
)
def test_stop_and_kill_still_refuse_settings_connect_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    _write_settings(monkeypatch, tmp_path, body)
    target = tmp_path / "x.sock"

    def fail_status(_path: Path | None = None) -> dict[str, object]:
        raise AssertionError("a connect-only client must not inspect the recorded pid")

    monkeypatch.setattr(daemon_state, "daemon_status", fail_status)

    stopped = control.stop_daemon(target)
    killed = control.kill_daemon(target)

    assert stopped["ok"] is False
    assert killed["ok"] is False
    assert "owner-only" in str(stopped["reason"])
    assert "owner-only" in str(killed["reason"])


def test_stop_and_kill_take_a_socket_option(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, Path | None]] = []

    def fake_stop(path: Path | None = None) -> dict[str, object]:
        calls.append(("stop", path))
        return {"ok": True, "stopped": True}

    def fake_kill(path: Path | None = None, *, force: bool = False) -> dict[str, object]:
        calls.append(("kill-force" if force else "kill", path))
        return {"ok": True, "killed": True}

    monkeypatch.setattr(control, "stop_daemon", fake_stop)
    monkeypatch.setattr(control, "kill_daemon", fake_kill)

    assert runner.invoke(app, ["embed-daemon", "stop", "--socket", "/run/a.sock"]).exit_code == 0
    assert (
        runner.invoke(app, ["embed-daemon", "kill", "--force", "--socket", "/run/b.sock"]).exit_code
        == 0
    )
    assert runner.invoke(app, ["embed-daemon", "stop"]).exit_code == 0

    assert calls == [
        ("stop", Path("/run/a.sock")),
        ("kill-force", Path("/run/b.sock")),
        ("stop", None),
    ]


def test_stop_with_socket_targets_that_daemon(tmp_path: Path) -> None:
    """``--socket`` stops the named daemon, which is not this client's own socket."""
    path = tmp_path / "listed.sock"
    process = _start_real_daemon(path, "secret")
    try:
        command = daemon_stale.process_command(process.pid)
        assert command is not None
        _write_foreign_metadata(path, nonce="secret", pid=process.pid, command=command)
        assert daemon_names.socket_path(create_dir=False) != path

        result = runner.invoke(app, ["embed-daemon", "stop", "--socket", str(path)])

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["stopped"] is True
        assert not path.exists()
    finally:
        _stop_process(process)


# --- A daemon started by 0.14.1 runs the old flat module ------------------------------------


def _legacy_command(path: Path) -> list[str]:
    """The command line 0.14.1 recorded: ``python -m agent_practice_docs.embed_daemon serve``."""
    return [
        "/opt/old/bin/python",
        "-m",
        "agent_practice_docs.embed_daemon",
        "serve",
        "--socket",
        str(path),
        "--idle-ttl-sec",
        "-1",
        "--nonce",
        "secret",
    ]


def _pretend_legacy(
    monkeypatch: pytest.MonkeyPatch, process: subprocess.Popen[bytes], path: Path, nonce: str
) -> None:
    """Make the running daemon's /proc command line read as the 0.14.1 module's."""
    legacy = _legacy_command(path)
    real = daemon_stale.process_command

    def command_for(pid: int) -> list[str] | None:
        return legacy if pid == process.pid else real(pid)

    monkeypatch.setattr(daemon_stale, "process_command", command_for)
    _write_foreign_metadata(path, nonce=nonce, pid=process.pid, command=legacy)


def test_stop_accepts_a_daemon_running_the_legacy_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pinned socket keeps its name across the upgrade, so stop must reach the old daemon."""
    path = tmp_path / "pinned.sock"
    process = _start_real_daemon(path, "secret")
    try:
        _pretend_legacy(monkeypatch, process, path, "secret")

        result = control.stop_daemon(path, timeout_sec=5.0)

        assert result["ok"] is True, result
        assert not path.exists()
    finally:
        _stop_process(process)


def test_stop_of_a_legacy_daemon_still_needs_its_nonce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "pinned.sock"
    process = _start_real_daemon(path, "secret")
    try:
        _pretend_legacy(monkeypatch, process, path, "wrong")

        result = control.stop_daemon(path, timeout_sec=0.5)

        assert result["ok"] is False
        assert "not an embedding daemon" not in str(result["reason"])
        assert process.poll() is None
    finally:
        _stop_process(process)


def test_kill_accepts_a_daemon_running_the_legacy_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "pinned.sock"
    process = _start_real_daemon(path, "secret")
    try:
        _pretend_legacy(monkeypatch, process, path, "secret")

        result = control.kill_daemon(path, force=True, timeout_sec=5.0)

        assert result.get("reason") is None, result
        assert result["killed"] is True
    finally:
        _stop_process(process)
