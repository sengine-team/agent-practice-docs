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
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn, cast

import pytest

from agent_practice_docs import embed_client, embed_daemon, embed_daemon_control, embed_daemon_files
from agent_practice_docs.core.search_budget import (
    SearchBudget,
    SearchDeadlineExceeded,
    use_search_budget,
)


def test_daemon_client_configuration_does_not_import_embed_runtime(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from agent_practice_docs import embed_daemon_control, embed_daemon_files

target = embed_daemon_files.socket_path()
status = embed_daemon_control.daemon_status()
assert status["socket"] == str(target)
assert status["running"] is False
assert "agent_practice_docs.embed" not in sys.modules
""",
        ],
        env={**os.environ, "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_interactive_budget_caps_a_silent_socket_read() -> None:
    reader, writer = socket.socketpair()
    budget = SearchBudget(time.monotonic() + 0.03, threading.Event())
    started = time.monotonic()
    try:
        with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded):
            embed_daemon_files.read_line_limited(reader, max_bytes=1024, timeout_sec=0.2)
        assert time.monotonic() - started < 0.15
    finally:
        reader.close()
        writer.close()


def test_interactive_cancellation_interrupts_a_silent_socket_read() -> None:
    reader, writer = socket.socketpair()
    cancelled = threading.Event()
    budget = SearchBudget(time.monotonic() + 60.0, cancelled)
    timer = threading.Timer(0.03, cancelled.set)
    started = time.monotonic()
    timer.start()
    try:
        with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded, match="cancel"):
            embed_daemon_files.read_line_limited(reader, max_bytes=1024, timeout_sec=30.0)
        assert time.monotonic() - started < 1.0
    finally:
        timer.cancel()
        timer.join()
        reader.close()
        writer.close()


def test_interactive_budget_caps_busy_document_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def always_busy(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client._RequestOutcome:
        return embed_client._RequestOutcome(ok=False, busy=True, retry_after_sec=0.1)

    def retry_sleep(_attempt: int, _retry_after_sec: float | None) -> float:
        return 0.1

    monkeypatch.setattr(embed_client, "request_once", always_busy)
    monkeypatch.setattr(embed_client, "_busy_retry_sleep_sec", retry_sleep)
    budget = SearchBudget(time.monotonic() + 0.03, threading.Event())
    started = time.monotonic()
    with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded):
        embed_client.send_embed_frame(
            tmp_path / "daemon.sock",
            {"op": "embed_documents", "texts": ["test"]},
            nonce="test",
            timeout_sec=1.0,
            deadline_sec=0.2,
            started=started,
        )
    assert time.monotonic() - started < 0.15


def test_interactive_budget_caps_connect_only_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "0.2")
    budget = SearchBudget(time.monotonic() + 0.03, threading.Event())
    started = time.monotonic()
    with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded):
        embed_daemon_control._ensure_connect_only(tmp_path / "absent.sock")
    assert time.monotonic() - started < 0.15


def test_interactive_budget_rejects_an_embedding_returned_after_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]

    def late_result(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client._RequestOutcome:
        clock[0] = 2.0
        return embed_client._RequestOutcome(ok=True, result=[0.1])

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(embed_client, "request_once", late_result)
    with (
        use_search_budget(SearchBudget(1.0, threading.Event())),
        pytest.raises(SearchDeadlineExceeded),
    ):
        embed_client.send_embed_frame(
            tmp_path / "daemon.sock",
            {"op": "embed_query", "text": "test"},
            nonce="test",
            timeout_sec=30.0,
            deadline_sec=60.0,
            started=0.0,
        )


def test_interactive_budget_caps_daemon_startup_lock_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    target = tmp_path / "daemon.sock"
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", raising=False)
    monkeypatch.setattr(embed_daemon_files, "can_connect", _never_can_connect)
    monkeypatch.setattr(subprocess, "Popen", _forbidden_call("spawn after budget expiry"))
    with embed_daemon_files.open_private_lock(target.with_suffix(".lock")) as held_lock:
        fcntl.flock(held_lock.fileno(), fcntl.LOCK_EX)

        def release() -> None:
            fcntl.flock(held_lock.fileno(), fcntl.LOCK_UN)

        timer = threading.Timer(0.3, release)
        timer.start()
        try:
            with (
                use_search_budget(SearchBudget(time.monotonic() + 0.03, threading.Event())),
                pytest.raises(SearchDeadlineExceeded),
            ):
                embed_daemon_control.ensure_daemon(target)
        finally:
            timer.cancel()
            timer.join()
            release()


def _bound_stale_socket(path: Path) -> None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(path))
    finally:
        sock.close()


def _forbidden_call(name: str) -> Callable[..., NoReturn]:
    def _raise(*_args: object, **_kwargs: object) -> NoReturn:
        raise AssertionError(f"loader_status must not call {name}")

    return _raise


def _guard_daemon_side_effects(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Patch each named ``embed_daemon`` attribute so calling it fails the test."""
    for name in names:
        owner = next(
            (
                module
                for module in (embed_daemon_files, embed_client, embed_daemon_control)
                if hasattr(module, name)
            ),
            embed_daemon,
        )
        monkeypatch.setattr(owner, name, _forbidden_call(name))


def _record_loader_start(started: list[bool]) -> Callable[..., None]:
    def record(*_args: object) -> None:
        started.append(True)

    return record


def _noop_loader_start(*_args: object) -> None:
    return None


_LOADER_SIDE_EFFECT_GUARDS = (
    "ensure_daemon",
    "remove_stale_socket_or_raise",
    "_remove_stale_metadata_or_raise",
    "unlink_removable_metadata",
    "stop_daemon",
    "kill_daemon",
    "_start_loader",
    "_run_loader",
)


def _always_pid_alive(_pid: int) -> bool:
    return True


def _daemon_command(_pid: int) -> list[str]:
    return ["daemon"]


def _serving_command(path: Path) -> list[str]:
    """A command line that, read from /proc, names a daemon serving *path*."""
    return [
        "/usr/bin/python3",
        "-m",
        "agent_practice_docs.embed_daemon",
        "serve",
        "--socket",
        str(path),
    ]


def _sleeper_serving(path: Path) -> list[str]:
    """A harmless real process whose argv carries the daemon markers for *path*."""
    return [
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        "agent_practice_docs.embed_daemon",
        "serve",
        "--socket",
        str(path),
    ]


def _always_can_connect(
    _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
) -> bool:
    return True


def _never_can_connect(
    _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
) -> bool:
    return False


def _no_ensure(_path: Path) -> None:
    return None


def _secret_metadata_reader(path: Path) -> Callable[[Path], embed_daemon_files.DaemonMetadata]:
    def _read(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return _loader_metadata(path, nonce="secret")

    return _read


def _message_texts(message: dict[str, object]) -> list[str]:
    raw_texts = message["texts"]
    if not isinstance(raw_texts, list):
        raise AssertionError("embed_documents request must contain a text list")
    texts: list[str] = []
    for raw_text in cast("list[object]", raw_texts):
        if not isinstance(raw_text, str):
            raise AssertionError("embed_documents request must contain only strings")
        texts.append(raw_text)
    return texts


def _loader_metadata(
    path: Path,
    *,
    nonce: str | None = "secret",
    pid: int | None = None,
    command: list[str] | None = None,
) -> embed_daemon_files.DaemonMetadata:
    return embed_daemon_files.DaemonMetadata(
        nonce=nonce,
        pid=pid,
        command=command,
        socket_path=str(path),
        source=str(Path(embed_daemon.__file__).resolve()),
    )


def _ok(result: object) -> embed_client._RequestOutcome:
    """A ``request_once`` stand-in for an ``{"ok": true, "result": ...}`` reply."""
    return embed_client._RequestOutcome(ok=True, result=result)


def _err(error: str) -> embed_client._RequestOutcome:
    """A ``request_once`` stand-in for a non-busy ``{"ok": false, "error": ...}`` reply."""
    return embed_client._RequestOutcome(ok=False, error=error)


def _busy(*, state: str = "loading", retry_after_sec: float = 0.01) -> embed_client._RequestOutcome:
    """A ``request_once`` stand-in for a ``{"ok": false, "busy": true, ...}`` reply."""
    return embed_client._RequestOutcome(
        ok=False, busy=True, retry_after_sec=retry_after_sec, state=state
    )


def test_socket_path_is_stable_and_keyed_by_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda:0")

    first = embed_daemon_files.socket_path()
    second = embed_daemon_files.socket_path()

    assert first == second
    assert first.parent == tmp_path
    assert first.name.startswith("embed-")
    assert first.suffix == ".sock"

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    assert embed_daemon_files.socket_path() != first


def test_socket_id_pins_rendezvous_across_differing_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID makes the socket name stable even when install identity differs."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    # Different install layouts: no pinned id still gives one socket per machine; a pinned id
    # keeps rendezvous across them too.
    monkeypatch.setattr(embed_daemon_files, "daemon_module_path", lambda: Path("/opt/a/d.py"))
    machine_a = embed_daemon_files.socket_path()
    monkeypatch.setattr(embed_daemon_files, "daemon_module_path", lambda: Path("/opt/b/d.py"))
    assert embed_daemon_files.socket_path() == machine_a

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "shared-owner")
    pinned_a = embed_daemon_files.socket_path()
    assert pinned_a != machine_a
    monkeypatch.setattr(embed_daemon_files, "daemon_module_path", lambda: Path("/opt/a/d.py"))
    assert embed_daemon_files.socket_path() == pinned_a
    # A pinned id also subsumes the device policy: differing DEVICE still rendezvous (a client
    # whose policy differs is warned, not split onto a separate socket).
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    assert embed_daemon_files.socket_path() == pinned_a
    # A different pinned id is a different rendezvous.
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "other-owner")
    assert embed_daemon_files.socket_path() != pinned_a


def test_socket_dir_creates_private_runtime_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime_dir))

    path = embed_daemon_files.socket_path()

    assert path.parent == runtime_dir
    mode = stat.S_IMODE(runtime_dir.stat().st_mode)
    assert mode == 0o700


def test_socket_dir_repairs_overly_permissive_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(mode=0o777)
    os.chmod(runtime_dir, 0o777)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime_dir))

    embed_daemon_files.socket_path()

    mode = stat.S_IMODE(runtime_dir.stat().st_mode)
    assert mode == 0o700


def test_socket_dir_rejects_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    runtime_dir = tmp_path / "runtime-link"
    runtime_dir.symlink_to(real_dir, target_is_directory=True)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime_dir))

    with pytest.raises(PermissionError):
        embed_daemon_files.socket_path()


def test_ensure_daemon_starts_once_under_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    connectable = iter([False, False, True])
    starts: list[dict[str, Any]] = []

    class FakePopen:
        def __init__(self, command: list[str], **kwargs: Any) -> None:
            starts.append({"command": command, **kwargs})

    def fake_can_connect(
        _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
    ) -> bool:
        return next(connectable, True)

    monkeypatch.setattr(embed_daemon_files, "can_connect", fake_can_connect)

    def no_wait(_path: Path, _timeout_sec: float) -> None:
        return None

    monkeypatch.setattr(embed_daemon_control, "_wait_for_socket", no_wait)
    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FakePopen)

    embed_daemon_control.ensure_daemon(path)
    embed_daemon_control.ensure_daemon(path)

    assert len(starts) == 1
    start = starts[0]
    assert start["command"][:3] == [
        sys.executable,
        "-m",
        "agent_practice_docs.embed_daemon",
    ]
    env = start["env"]
    assert env["AGENT_PRACTICE_DOCS_EMBED_DAEMON"] == "1"
    assert env["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] == "inproc"


def test_ensure_daemon_does_not_unlink_non_socket_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    path.write_text("not a socket", encoding="utf-8")

    def cannot_connect(
        _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
    ) -> bool:
        return False

    monkeypatch.setattr(embed_daemon_files, "can_connect", cannot_connect)

    with pytest.raises(RuntimeError, match="not a socket"):
        embed_daemon_control.ensure_daemon(path)

    assert path.exists()


def test_ensure_daemon_does_not_replace_socket_when_recorded_pid_is_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    command = embed_daemon_files.process_command(os.getpid())
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn while recorded daemon pid is alive")

    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FailPopen)

    try:
        with pytest.raises(RuntimeError, match="still alive"):
            embed_daemon_control.ensure_daemon(path)
        assert path.exists()
    finally:
        sock.close()


def test_ensure_daemon_does_not_spawn_when_live_metadata_exists_without_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    command = embed_daemon_files.process_command(os.getpid())
    assert command is not None
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn while recorded daemon pid is alive")

    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FailPopen)

    with pytest.raises(RuntimeError, match="still alive"):
        embed_daemon_control.ensure_daemon(path)

    assert embed_daemon_files.metadata_file_path(path).exists()


def test_ensure_daemon_replaces_socket_when_recorded_pid_command_mismatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    embed_daemon_files.write_metadata(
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

    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(embed_daemon_control, "_wait_for_socket", no_wait)

    try:
        embed_daemon_control.ensure_daemon(path)
    finally:
        sock.close()

    assert len(starts) == 1


def test_remove_stale_socket_recovers_from_oversized_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    _bound_stale_socket(path)
    metadata_path.write_text("x" * (embed_daemon_files.MAX_METADATA_BYTES + 1), encoding="utf-8")
    os.chmod(metadata_path, 0o600)

    embed_daemon_files.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_remove_stale_socket_recovers_from_invalid_json_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    _bound_stale_socket(path)
    metadata_path.write_text("{", encoding="utf-8")
    os.chmod(metadata_path, 0o600)

    embed_daemon_files.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_missing_metadata_command_does_not_validate_live_pid(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    _bound_stale_socket(path)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=None)

    embed_daemon_files.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_missing_nonce_metadata_does_not_validate_live_pid(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    command = embed_daemon_files.process_command(os.getpid())
    assert command is not None
    _bound_stale_socket(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": command,
                "pid": os.getpid(),
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "test",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)

    embed_daemon_files.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_non_private_metadata_is_recoverable_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    command = embed_daemon_files.process_command(os.getpid())
    assert command is not None
    _bound_stale_socket(path)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)
    os.chmod(metadata_path, 0o644)

    embed_daemon_files.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_wrong_owner_metadata_raises_before_socket_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    _bound_stale_socket(path)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=["daemon"])
    metadata_identity = (metadata_path.lstat().st_dev, metadata_path.lstat().st_ino)
    is_owned_by_current_user = embed_daemon_files._is_owned_by_current_user

    def fake_is_owned_by_current_user(st_result: os.stat_result) -> bool:
        identity = (st_result.st_dev, st_result.st_ino)
        if identity == metadata_identity:
            return False
        return is_owned_by_current_user(st_result)

    monkeypatch.setattr(
        embed_daemon_files,
        "_is_owned_by_current_user",
        fake_is_owned_by_current_user,
    )

    with pytest.raises(PermissionError, match="metadata is not owned"):
        embed_daemon_files.remove_stale_socket_or_raise(path)

    assert path.exists()
    assert metadata_path.exists()


def test_read_metadata_rejects_symlink_without_following_target(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    target = tmp_path / "target.json"
    target.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": os.getpid(),
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
            }
        ),
        encoding="utf-8",
    )
    metadata_path.symlink_to(target)

    with pytest.raises(PermissionError):
        embed_daemon_files.read_metadata(path)

    assert target.read_text(encoding="utf-8").startswith("{")


def test_stale_cleanup_unlinks_metadata_symlink_without_touching_target(
    tmp_path: Path,
) -> None:
    os.chmod(tmp_path, 0o700)
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    target = tmp_path / "target.json"
    target.write_text("keep", encoding="utf-8")
    _bound_stale_socket(path)
    metadata_path.symlink_to(target)

    embed_daemon_files.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()
    assert target.read_text(encoding="utf-8") == "keep"


def test_open_private_lock_rejects_symlink(tmp_path: Path) -> None:
    lock_path = tmp_path / "embed.lock"
    target = tmp_path / "target.lock"
    target.write_bytes(b"")
    lock_path.symlink_to(target)

    with pytest.raises(PermissionError):
        embed_daemon_files.open_private_lock(lock_path)

    assert target.exists()


def test_unreadable_actual_command_does_not_validate_live_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    _bound_stale_socket(path)
    embed_daemon_files.write_metadata(
        path,
        nonce="secret",
        pid=os.getpid(),
        command=["/unreadable/daemon"],
    )

    def no_process_command(_pid: int) -> list[str] | None:
        return None

    monkeypatch.setattr(embed_daemon_files, "process_command", no_process_command)

    embed_daemon_files.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_non_regular_metadata_raises_before_socket_unlink(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    _bound_stale_socket(path)
    metadata_path.mkdir()

    with pytest.raises(PermissionError, match="metadata"):
        embed_daemon_files.remove_stale_socket_or_raise(path)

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

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", no_ensure)

    result = embed_daemon_control.request("embed_query", {"text": "hello"})

    thread.join(timeout=1)
    assert received == [{"op": "embed_query", "text": "hello"}]
    assert result == [0.25, 0.75]


def test_request_does_not_replace_live_daemon_on_transport_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    path.write_text("placeholder", encoding="utf-8")
    ensure_calls: list[Path] = []

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)

    def record_ensure(target: Path) -> None:
        ensure_calls.append(target)

    def can_connect(_path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True) -> bool:
        return True

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", record_ensure)
    monkeypatch.setattr(embed_daemon_files, "can_connect", can_connect)

    def raise_transport_error(*_args: object, **_kwargs: object) -> object:
        raise OSError("transient transport failure")

    monkeypatch.setattr(embed_client, "request_once", raise_transport_error)

    # A connectable (alive) socket that fails the request is BUSY, not empty:
    # it must be surfaced as DaemonBusyError, never silently collapsed to None.
    with pytest.raises(embed_client.DaemonBusyError):
        embed_daemon_control.request("status", {})
    assert ensure_calls == [path]
    assert path.exists()


def test_request_raises_unavailable_when_daemon_cannot_be_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)

    def fail_ensure(_target: Path) -> None:
        raise RuntimeError("embedding daemon did not start")

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", fail_ensure)

    with pytest.raises(embed_client.DaemonUnavailableError):
        embed_daemon_control.request("status", {})


def test_request_raises_busy_when_socket_alive_but_request_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"

    def no_ensure(_target: Path) -> None:
        return None

    def always_connectable(
        _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
    ) -> bool:
        return True

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", no_ensure)
    monkeypatch.setattr(embed_daemon_files, "can_connect", always_connectable)

    def raise_timeout(*_args: object, **_kwargs: object) -> object:
        raise TimeoutError("daemon busy loading model")

    monkeypatch.setattr(embed_client, "request_once", raise_timeout)

    with pytest.raises(embed_client.DaemonBusyError):
        embed_daemon_control.request("status", {})


def test_encode_request_uses_exact_json_frame_with_nonce() -> None:
    message: dict[str, object] = {"op": "embed_documents", "texts": ['quote"slash\\', "é"]}

    frame = embed_client._encode_request(message, nonce="secret")

    assert frame == json.dumps({**message, "nonce": "secret"}).encode("utf-8") + b"\n"


def test_document_request_batches_respect_configured_count_and_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", "3")
    texts = [f"document {index}" for index in range(7)]

    batches = embed_client.document_request_batches(texts, nonce="secret")

    assert [len(batch) for batch in batches] == [3, 3, 1]
    assert [text for batch in batches for text in batch] == texts
    assert all(
        len(embed_client._encode_request({"op": "embed_documents", "texts": batch}, nonce="secret"))
        <= embed_daemon_files.MAX_REQUEST_BYTES
        for batch in batches
    )


@pytest.mark.parametrize("limit", ["0", "-1", "invalid"])
def test_document_request_batches_reject_invalid_count(
    monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", limit)

    with pytest.raises(ValueError):
        embed_client.document_request_batches(["document"], nonce=None)


def test_request_document_embeddings_splits_exact_encoded_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    frames: list[bytes] = []

    def fake_request_once(
        _path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        del timeout_sec
        frame = embed_client._encode_request(message, nonce=nonce)
        frames.append(frame)
        return _ok([[float(ord(text[0]))] for text in _message_texts(message)])

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(
        embed_daemon_files,
        "read_metadata",
        _secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", 110)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)

    result = embed_daemon_control.request_document_embeddings(
        ["plain" * 6, 'quote"slash\\', "é" * 8, "tail" * 6]
    )

    assert result == [[float(ord("p"))], [float(ord("q"))], [float(ord("é"))], [float(ord("t"))]]
    assert len(frames) > 1
    assert all(len(frame) <= embed_daemon_files.MAX_REQUEST_BYTES for frame in frames)


def test_document_request_batches_accept_an_exact_frame_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message: dict[str, object] = {"op": "embed_documents", "texts": ["boundary"]}
    limit = len(embed_client._encode_request(message, nonce="secret"))
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", limit)

    batches = embed_client.document_request_batches(["boundary"], nonce="secret")

    assert batches == [["boundary"]]


def test_request_once_rejects_oversized_frame_before_opening_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    message: dict[str, object] = {"op": "embed_documents", "texts": ["too large"]}
    frame_size = len(embed_client._encode_request(message, nonce="secret"))
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", frame_size - 1)
    monkeypatch.setattr(embed_daemon.socket, "socket", _forbidden_call("socket"))

    with pytest.raises(embed_client.DaemonRequestTooLargeError):
        embed_client.request_once(tmp_path / "embed.sock", message, nonce="secret")


def test_request_document_embeddings_reports_oversized_text_position_and_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    text = "é" * 8
    message: dict[str, object] = {"op": "embed_documents", "texts": [text]}
    size = len(embed_client._encode_request(message, nonce="secret"))
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(
        embed_daemon_files,
        "read_metadata",
        _secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", size - 1)

    with pytest.raises(
        embed_client.DaemonRequestTooLargeError,
        match=rf"index 0 needs {size} bytes; maximum request is {size - 1} bytes",
    ):
        embed_daemon_control.request_document_embeddings([text])


def test_document_request_batches_report_oversized_text_after_a_flushed_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nonce = "secret"
    small_text = "fits"
    oversized_text = "é" * 8
    oversized_message: dict[str, object] = {
        "op": "embed_documents",
        "texts": [oversized_text],
    }
    oversized_size = len(embed_client._encode_request(oversized_message, nonce=nonce))
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", oversized_size - 1)

    with pytest.raises(
        embed_client.DaemonRequestTooLargeError,
        match=rf"index 1 needs {oversized_size} bytes; maximum request is {oversized_size - 1} bytes",
    ):
        embed_client.document_request_batches([small_text, oversized_text], nonce=nonce)


def test_request_document_embeddings_replans_remaining_texts_after_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    nonces = iter(["old", "replacement-nonce"])
    ensure_calls: list[Path] = []
    attempts: list[tuple[str | None, list[str]]] = []

    def fake_ensure(target: Path) -> None:
        ensure_calls.append(target)

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return _loader_metadata(path, nonce=next(nonces))

    def fake_request_once(
        _path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        del timeout_sec
        request_texts = _message_texts(message)
        attempts.append((nonce, request_texts))
        if nonce == "old" and request_texts[0] == "c" * 10:
            raise OSError("dead socket")
        return _ok([[float(ord(text[0]))] for text in request_texts])

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", fake_ensure)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    monkeypatch.setattr(embed_daemon_files, "can_connect", _never_can_connect)
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", 85)

    result = embed_daemon_control.request_document_embeddings(
        ["a" * 10, "b" * 10, "c" * 10, "d" * 10]
    )

    assert result == [[float(ord(letter))] for letter in "abcd"]
    assert ensure_calls == [path, path]
    assert attempts == [
        ("old", ["a" * 10, "b" * 10]),
        ("old", ["c" * 10, "d" * 10]),
        ("replacement-nonce", ["c" * 10]),
        ("replacement-nonce", ["d" * 10]),
    ]


def test_request_document_embeddings_keeps_original_index_after_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    first_text = "a" * 30
    failed_text = "b" * 30
    oversized_text = "é" * 8
    replacement_nonce = "replacement-nonce"
    oversized_message: dict[str, object] = {
        "op": "embed_documents",
        "texts": [oversized_text],
    }
    oversized_size = len(embed_client._encode_request(oversized_message, nonce=replacement_nonce))
    nonces = iter(["old", replacement_nonce])

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return _loader_metadata(path, nonce=next(nonces))

    def fake_request_once(
        _path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        del timeout_sec
        if nonce == "old" and _message_texts(message) == [failed_text]:
            raise OSError("dead socket")
        return _ok([[1.0] for _text in _message_texts(message)])

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    monkeypatch.setattr(embed_daemon_files, "can_connect", _never_can_connect)
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", oversized_size - 1)

    with pytest.raises(
        embed_client.DaemonRequestTooLargeError,
        match=rf"index 2 needs {oversized_size} bytes; maximum request is {oversized_size - 1} bytes",
    ):
        embed_daemon_control.request_document_embeddings([first_text, failed_text, oversized_text])


def test_request_document_embeddings_discards_completed_vectors_after_later_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    results: list[embed_client._RequestOutcome] = [
        _ok([[1.0]]),
        _err("embed_documents failed"),
    ]

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        del nonce, timeout_sec
        return results.pop(0)

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(
        embed_daemon_files,
        "read_metadata",
        _secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", 75)

    assert embed_daemon_control.request_document_embeddings(["a" * 10, "b" * 10]) is None


def test_request_document_embeddings_raises_busy_for_a_live_failed_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"

    def fail_request_once(*_args: object, **_kwargs: object) -> object:
        raise OSError("daemon busy")

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(
        embed_daemon_files,
        "read_metadata",
        _secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_client, "request_once", fail_request_once)
    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)

    with pytest.raises(embed_client.DaemonBusyError, match="not responding"):
        embed_daemon_control.request_document_embeddings(["one"])


def test_request_document_embeddings_recovers_a_dead_socket_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    ensure_calls: list[Path] = []
    request_attempts: list[object] = []

    def fake_ensure(target: Path) -> None:
        ensure_calls.append(target)

    def fail_request_once(*_args: object, **_kwargs: object) -> object:
        request_attempts.append(object())
        raise OSError("dead socket")

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", fake_ensure)
    monkeypatch.setattr(
        embed_daemon_files,
        "read_metadata",
        _secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_client, "request_once", fail_request_once)
    monkeypatch.setattr(embed_daemon_files, "can_connect", _never_can_connect)

    assert embed_daemon_control.request_document_embeddings(["one"]) is None
    assert ensure_calls == [path, path]
    assert len(request_attempts) == 2


def test_status_op_reports_state_without_synchronous_model_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs import embed

    started: list[bool] = []
    monkeypatch.setattr(embed_daemon, "_start_loader", _record_loader_start(started))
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
    # ``status`` is now a pure read: it must NOT re-arm the background loader (that is ``ensure``).
    assert started == []


def test_ensure_op_kicks_loader_without_blocking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs import embed

    started: list[bool] = []
    monkeypatch.setattr(embed_daemon, "_start_loader", _record_loader_start(started))
    monkeypatch.setattr(embed_daemon, "_loader_snapshot", lambda: ("loading", None))

    def fail_load(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("ensure op must not load the model synchronously in the request")

    monkeypatch.setattr(embed, "ensure_loaded", fail_load)
    monkeypatch.setattr(embed, "_load", fail_load)

    response = embed_daemon._handle_request({"op": "ensure"})

    assert response["ok"] is True
    result = response["result"]
    assert isinstance(result, dict)
    # ``ensure`` kicks the one-shot loader (re-arm) but reports without blocking on the load.
    assert started == [True]
    assert result["state"] == "loading"
    assert result["available"] is False


def test_default_protocol_four_configuration_rejects_experimental_rerank() -> None:
    configuration = embed_daemon_files.default_configuration()

    assert configuration.protocol_version == embed_daemon_files.PROTOCOL_VERSION
    assert configuration.supports_embeddings is True
    assert configuration.supports_rerank is False
    with pytest.raises(ValueError, match="unknown embedding daemon operation"):
        embed_daemon._handle_request(
            {"op": "rerank", "query": "q", "documents": ["document"]},
            configuration=configuration,
        )


def test_status_op_reports_ready_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs import embed

    monkeypatch.setattr(embed_daemon, "_start_loader", _noop_loader_start)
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
    monkeypatch.setattr(embed_daemon, "_start_loader", _noop_loader_start)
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
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)

    assert embed_daemon_files.read_semantic_error() is None


def test_persist_and_read_semantic_error_round_trips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)

    embed_daemon._persist_semantic_error("model load failed: kaboom")
    assert embed_daemon_files.read_semantic_error() == "model load failed: kaboom"

    embed_daemon._persist_semantic_error(None)
    assert embed_daemon_files.read_semantic_error() is None


def test_loader_semantic_marker_uses_experimental_socket_and_preserves_production_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """Experimental loader failures and recovery never mutate the production marker."""
    from agent_practice_docs import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    production_marker = embed_daemon_files.semantic_error_path()
    embed_daemon._persist_semantic_error("production failure")
    production = embed_daemon_files.default_configuration()
    experimental = embed_daemon.DaemonConfiguration(
        identity=production.identity,
        protocol_version="test-experimental",
        socket_partition="test-experimental",
        device_component="cpu",
        command_builder=production.command_builder,
    )
    experimental_socket = tmp_path / "experimental.sock"
    experimental_marker = embed_daemon_files.semantic_error_path(experimental_socket)
    monkeypatch.setattr(embed, "ensure_loaded", lambda: False)
    monkeypatch.setattr(embed, "last_semantic_error", lambda: "experimental failure")

    embed_daemon._run_loader(
        embed_daemon._ProductionEmbeddingProvider(), experimental, experimental_socket
    )

    assert production_marker.read_text(encoding="utf-8") == "production failure"
    assert experimental_marker.read_text(encoding="utf-8") == "experimental failure"

    monkeypatch.setattr(embed, "ensure_loaded", lambda: True)
    monkeypatch.setattr(embed, "last_degraded_reason", lambda: None, raising=False)
    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "test")
    embed_daemon._run_loader(
        embed_daemon._ProductionEmbeddingProvider(), experimental, experimental_socket
    )

    assert production_marker.read_text(encoding="utf-8") == "production failure"
    assert not experimental_marker.exists()


def test_read_semantic_error_is_none_when_semantic_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    embed_daemon._persist_semantic_error("stale error")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")

    assert embed_daemon_files.read_semantic_error() is None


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

    embed_daemon._persist_semantic_error("model load failed: transient")
    # Fresh marker still surfaces.
    assert embed_daemon_files.read_semantic_error() == "model load failed: transient"

    # Backdate the marker well beyond the idle TTL: now stale and de-surfaced.
    marker = embed_daemon_files.semantic_error_path()
    old = time.time() - (embed_daemon_files.DEFAULT_IDLE_TTL_SEC + 60.0)
    os.utime(marker, (old, old))
    assert embed_daemon_files.read_semantic_error() is None


def test_read_semantic_error_surfaces_fresh_marker_within_ttl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A marker written within the idle TTL still surfaces (no false healing)."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", raising=False)

    embed_daemon._persist_semantic_error("model load failed: recent")
    marker = embed_daemon_files.semantic_error_path()
    recent = time.time() - (embed_daemon_files.DEFAULT_IDLE_TTL_SEC / 2.0)
    os.utime(marker, (recent, recent))
    assert embed_daemon_files.read_semantic_error() == "model load failed: recent"


def test_idle_ttl_negative_means_never_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A negative idle TTL resolves to +inf, not 0.

    The documented owner recipe sets AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC=-1 to keep the daemon
    process alive as a stable rendezvous. The old parser clamped -1 to 0.0, which
    serve() reads as "exit after 0s idle" — the daemon died on startup. Guard against
    that regression: -1 must mean never exit.
    """
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "-1")
    assert embed_daemon_files.idle_ttl_sec() == float("inf")
    # serve()'s idle-exit guard (idle_ttl_sec >= 0 and idle_for >= idle_ttl_sec) can
    # never fire against +inf, so the process stays up.
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "-0.5")
    assert embed_daemon_files.idle_ttl_sec() == float("inf")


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

    embed_daemon._persist_semantic_error("model load failed: persistent")
    marker = embed_daemon_files.semantic_error_path()
    ancient = time.time() - (embed_daemon_files.DEFAULT_IDLE_TTL_SEC * 1000.0)
    os.utime(marker, (ancient, ancient))
    assert embed_daemon_files.read_semantic_error() == "model load failed: persistent"


def test_request_returns_none_for_invalid_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    metadata_path.write_text("x" * (embed_daemon_files.MAX_METADATA_BYTES + 1), encoding="utf-8")
    request_calls: list[Path] = []

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", no_ensure)

    def record_request_once(target: Path, *_args: object, **_kwargs: object) -> object:
        request_calls.append(target)
        return "unexpected"

    monkeypatch.setattr(embed_client, "request_once", record_request_once)

    assert embed_daemon_control.request("status", {}) is None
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
            conn.sendall(b"x" * (embed_daemon_files.MAX_RESPONSE_BYTES + 1))

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(timeout=1)

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", no_ensure)

    assert embed_daemon_control.request("status", {}) is None
    thread.join(timeout=1)


def test_private_socket_is_created_with_owner_only_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "private.sock"

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon_files.can_connect(path):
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

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.2, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon_files.can_connect(path):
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

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon_files.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert embed_daemon_files.can_connect(path)
    assert embed_client.request_once(path, {"op": "status"}).result == "alive"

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

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True, "result": "alive"}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    monkeypatch.setattr(embed_daemon, "SERVER_READ_TIMEOUT_SEC", 0.05)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.3),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon_files.can_connect(path):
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
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", 32)

    def fake_handle(_message: dict[str, object], *_args: object) -> dict[str, object]:
        return {"ok": True}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon_files.can_connect(path):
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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", 32)
    server, client = socket.socketpair()

    def serve_connection() -> None:
        with server:
            embed_daemon._serve_connection(server)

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
    monkeypatch.setattr(embed_daemon_files, "MAX_REQUEST_BYTES", 32)
    handled_requests: list[dict[str, object]] = []

    def fake_handle(message: dict[str, object], *_args: object) -> dict[str, object]:
        handled_requests.append(message)
        return {"ok": True}

    monkeypatch.setattr(embed_daemon, "_handle_request", fake_handle)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1.0
    while not embed_daemon_files.can_connect(path):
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
        embed_client.request_once(path, {"op": "status"}, timeout_sec=0.05)
    elapsed = time.monotonic() - start

    thread.join(timeout=1)
    assert elapsed < 0.3


def test_daemon_status_does_not_spawn_when_socket_is_missing(tmp_path: Path) -> None:
    path = tmp_path / "missing.sock"

    status = embed_daemon_control.daemon_status(path)

    assert status["socket"] == str(path)
    assert status["socket_exists"] is False
    assert status["connectable"] is False
    assert status["metadata_exists"] is False
    assert status["running"] is False
    assert "metadata_binding_error" not in status


def test_stop_daemon_sends_nonce_shutdown_without_spawning(tmp_path: Path) -> None:
    path = tmp_path / "shutdown.sock"
    embed_daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon_files.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    result = embed_daemon_control.stop_daemon(path, timeout_sec=1.0)

    thread.join(timeout=1)
    assert result["ok"] is True
    assert result["stopped"] is True
    assert not thread.is_alive()
    assert not path.exists()
    assert not embed_daemon_files.metadata_file_path(path).exists()


def test_stop_daemon_refuses_metadata_for_different_socket(tmp_path: Path) -> None:
    path = tmp_path / "shutdown-target.sock"
    other_path = tmp_path / "shutdown-other.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    embed_daemon_files.write_metadata(other_path, nonce="secret", pid=None, command=None)
    embed_daemon_files.metadata_file_path(other_path).replace(metadata_path)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
    )
    thread.start()
    deadline = time.monotonic() + 1
    while not embed_daemon_files.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    try:
        result = embed_daemon_control.stop_daemon(path, timeout_sec=0.2)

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
    metadata_path = embed_daemon_files.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": None,
                "nonce": "secret",
                "pid": None,
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-agent-practice-docs/embed_daemon.py",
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
    while not embed_daemon_files.can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    try:
        result = embed_daemon_control.stop_daemon(path, timeout_sec=1.0)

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
    _bound_stale_socket(path)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)

    def fake_can_connect(
        _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
    ) -> bool:
        return True

    def no_ack_request(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        return _ok(None)

    def fake_wait_for_path_absent(_path: Path, _timeout_sec: float) -> bool:
        return True

    monkeypatch.setattr(embed_daemon_files, "can_connect", fake_can_connect)
    monkeypatch.setattr(embed_client, "request_once", no_ack_request)
    monkeypatch.setattr(embed_daemon_control, "_wait_for_path_absent", fake_wait_for_path_absent)

    result = embed_daemon_control.stop_daemon(path, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["stopped"] is False
    assert "shutdown was not acknowledged" in str(result["reason"])


def test_daemon_status_does_not_report_running_from_mismatched_metadata(
    tmp_path: Path,
) -> None:
    path = tmp_path / "status-target.sock"
    other_path = tmp_path / "status-other.sock"
    command = embed_daemon_files.process_command(os.getpid())
    assert command is not None
    embed_daemon_files.write_metadata(other_path, nonce="secret", pid=os.getpid(), command=command)
    embed_daemon_files.metadata_file_path(other_path).replace(
        embed_daemon_files.metadata_file_path(path)
    )

    status = embed_daemon_control.daemon_status(path)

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
    metadata_path = embed_daemon_files.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": None,
                "nonce": "secret",
                "pid": None,
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-agent-practice-docs/embed_daemon.py",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)

    status = embed_daemon_control.daemon_status(path)

    assert "metadata_binding_error" not in status


def test_daemon_status_socket_mismatch_still_reports_binding_error(tmp_path: Path) -> None:
    path = tmp_path / "status-target.sock"
    other_path = tmp_path / "status-other.sock"
    embed_daemon_files.write_metadata(other_path, nonce="secret", pid=None, command=None)
    embed_daemon_files.metadata_file_path(other_path).replace(
        embed_daemon_files.metadata_file_path(path)
    )

    status = embed_daemon_control.daemon_status(path)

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
    _bound_stale_socket(path)
    command = embed_daemon_files.process_command(os.getpid())
    assert command is not None
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)

    def _fail(name: str) -> Callable[..., NoReturn]:
        def _raise(*_args: object, **_kwargs: object) -> NoReturn:
            raise AssertionError(f"connect-only daemon_status must not call {name}")

        return _raise

    monkeypatch.setattr(
        embed_daemon_control, "_reap_recorded_daemon", _fail("_reap_recorded_daemon")
    )
    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", _fail("pid_is_alive"))
    monkeypatch.setattr(embed_daemon_files, "process_command", _fail("process_command"))

    status = embed_daemon_control.daemon_status(path)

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
    command = embed_daemon_files.process_command(os.getpid())
    assert command is not None
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")

    def _fail(name: str) -> Callable[..., NoReturn]:
        def _raise(*_args: object, **_kwargs: object) -> NoReturn:
            raise AssertionError(f"connect-only daemon_status must not call {name}")

        return _raise

    monkeypatch.setattr(
        embed_daemon_control, "_reap_recorded_daemon", _fail("_reap_recorded_daemon")
    )
    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", _fail("pid_is_alive"))
    monkeypatch.setattr(embed_daemon_files, "process_command", _fail("process_command"))

    status = embed_daemon_control.daemon_status(path)

    assert status["connectable"] is False
    assert status["running"] is False
    assert status["pid_alive"] is None
    assert status["command_matches"] is None


def test_loader_status_missing_socket_never_touches_loader_or_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-missing.sock"
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = embed_daemon_control.loader_status(path)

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

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        request_path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        captured.append((request_path, message, nonce))
        return _ok(response)

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = embed_daemon_control.loader_status(path)

    assert result == response
    assert captured == [(path, {"op": "status"}, "loader-nonce")]


def test_loader_status_unreadable_metadata_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-unreadable.sock"

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        raise PermissionError("embedding daemon metadata is not owned by this user")

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = embed_daemon_control.loader_status(path)

    assert result["state"] == "unavailable"
    assert "not owned by this user" in str(result["error"])


def test_loader_status_missing_nonce_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-missing-nonce.sock"
    metadata = _loader_metadata(path, nonce=None)

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return metadata

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = embed_daemon_control.loader_status(path)

    assert result["state"] == "unavailable"
    assert "no nonce" in str(result["error"])


def test_loader_status_empty_nonce_metadata_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-empty-nonce.sock"
    embed_daemon_files.write_metadata(path, nonce="", pid=None, command=None)

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = embed_daemon_control.loader_status(path)

    assert result["state"] == "unavailable"
    assert "no nonce" in str(result["error"])


def test_loader_status_metadata_bound_to_another_socket_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-target.sock"
    other_path = tmp_path / "loader-other.sock"
    embed_daemon_files.write_metadata(other_path, nonce="secret", pid=None, command=None)
    embed_daemon_files.metadata_file_path(other_path).replace(
        embed_daemon_files.metadata_file_path(path)
    )

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = embed_daemon_control.loader_status(path)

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
    metadata_path = embed_daemon_files.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": None,
                "nonce": "secret",
                "pid": None,
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-agent-practice-docs/embed_daemon.py",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)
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
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        return _ok(response)

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = embed_daemon_control.loader_status(path)

    assert result == response


def test_loader_status_socket_request_failure_reports_unavailable_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-request-fail.sock"
    metadata = _loader_metadata(path)
    calls: list[Path] = []

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        request_path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> object | None:
        calls.append(request_path)
        raise ConnectionResetError("connection reset by peer")

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = embed_daemon_control.loader_status(path)

    assert result["state"] == "unavailable"
    assert calls == [path]
    assert "connection reset" in str(result["error"])


def test_loader_status_malformed_response_envelope_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-malformed.sock"
    metadata = _loader_metadata(path)

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> object | None:
        raise json.JSONDecodeError("bad envelope", "{", 0)

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = embed_daemon_control.loader_status(path)

    assert result["state"] == "unavailable"
    assert "bad envelope" in str(result["error"])


@pytest.mark.parametrize("reply", [None, "bad", 42, [1, 2, 3]], ids=["none", "str", "int", "list"])
def test_loader_status_non_dict_reply_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: object
) -> None:
    path = tmp_path / "loader-non-dict.sock"
    metadata = _loader_metadata(path)

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        return _ok(reply)

    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = embed_daemon_control.loader_status(path)

    assert result["state"] == "unavailable"
    assert "invalid status" in str(result["error"])


def test_loader_status_leaves_stale_socket_and_metadata_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "loader-stale.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    _bound_stale_socket(path)
    os.chmod(path, 0o600)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    socket_before = path.lstat()
    metadata_before = metadata_path.read_bytes()

    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS, "request_once")

    result = embed_daemon_control.loader_status(path)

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

    result = embed_daemon_control.loader_status()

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

    def fake_read_metadata(_path: Path) -> embed_daemon_files.DaemonMetadata:
        return metadata

    def fake_request_once(
        request_path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        captured.append(request_path)
        return _ok(response)

    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_files, "can_connect", _always_can_connect)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    _guard_daemon_side_effects(monkeypatch, *_LOADER_SIDE_EFFECT_GUARDS)

    result = embed_daemon_control.loader_status()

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
    embed_daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    ready = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        os.chmod(path, 0o600)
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
        result = embed_daemon_control.loader_status(path)
    finally:
        thread.join(timeout=1)

    assert result["state"] == "unavailable"
    assert result["error"] == "model download failed"


def test_kill_daemon_signals_only_matching_recorded_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "kill.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    command = _serving_command(path)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=4242, command=command)
    killed: list[tuple[int, int]] = []

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return not killed

    def fake_process_command(pid: int) -> list[str] | None:
        assert pid == 4242
        return command

    def fake_kill(pid: int, sig: int) -> None:
        killed.append((pid, sig))

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon_files, "process_command", fake_process_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fake_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["killed"] is True
    assert result["pid"] == 4242
    assert result["signal"] == "SIGKILL"
    assert killed == [(4242, signal.SIGKILL)]
    assert not metadata_path.exists()


def test_kill_daemon_treats_non_child_zombie_as_exited(tmp_path: Path) -> None:
    path = tmp_path / "non-child-zombie.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    pid_file = tmp_path / "child.pid"
    parent_code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)',"
        " 'agent_practice_docs.embed_daemon', 'serve', '--socket', sys.argv[2]])\n"
        "open(sys.argv[1], 'w', encoding='utf-8').write(str(child.pid))\n"
        "time.sleep(30)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code, str(pid_file), str(path)],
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
            command = embed_daemon_files.process_command(child_pid)
            if command is None:
                time.sleep(0.01)
        assert command is not None
        embed_daemon_files.write_metadata(path, nonce="secret", pid=child_pid, command=command)

        result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=1.0)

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
    metadata_path = embed_daemon_files.metadata_file_path(path)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=4242, command=["daemon"])

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return True

    def fake_process_command(pid: int) -> list[str] | None:
        assert pid == 4242
        return ["different-process"]

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal command-mismatched process")

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon_files, "process_command", fake_process_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "is not an embedding daemon serving" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_refuses_a_daemon_whose_command_differs_from_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A daemon for this socket but with a different nonce in argv is a PID-reuse mismatch."""
    path = tmp_path / "reused.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    recorded = [*_serving_command(path), "--nonce", "old"]
    embed_daemon_files.write_metadata(path, nonce="secret", pid=4242, command=recorded)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a process that differs from the record")

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", _always_pid_alive)

    def replaced_command(_pid: int) -> list[str]:
        return [*_serving_command(path), "--nonce", "new"]

    monkeypatch.setattr(embed_daemon_files, "process_command", replaced_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert "recorded daemon is not alive" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_force_cleans_dead_recorded_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "dead-record.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    embed_daemon_files.write_metadata(path, nonce="secret", pid=4242, command=["daemon"])

    def fake_pid_is_alive(pid: int) -> bool:
        assert pid == 4242
        return False

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a dead recorded process")

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["killed"] is False
    assert result["cleaned_stale"] is True
    assert "already stopped" in str(result["reason"])
    assert not metadata_path.exists()


def test_kill_daemon_force_cleans_dead_metadata_from_old_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "dead-old-source.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": 4242,
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/old-agent-practice-docs/embed_daemon.py",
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

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True
    assert result["cleaned_stale"] is True
    assert not metadata_path.exists()


def test_kill_daemon_reaps_child_and_cleans_metadata(tmp_path: Path) -> None:
    path = tmp_path / "child-kill.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    process = subprocess.Popen(
        _sleeper_serving(path),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 1
        command: list[str] | None = None
        while time.monotonic() < deadline and command is None:
            command = embed_daemon_files.process_command(process.pid)
            if command is None:
                time.sleep(0.01)
        assert command is not None
        embed_daemon_files.write_metadata(path, nonce="secret", pid=process.pid, command=command)

        result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=1.0)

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
    metadata_path = embed_daemon_files.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "pid": 4242,
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
                "socket": str(path),
                "source": str(Path(embed_daemon.__file__).resolve()),
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal when metadata is missing nonce")

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", _always_pid_alive)
    monkeypatch.setattr(embed_daemon_files, "process_command", _daemon_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "missing nonce" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_refuses_metadata_for_different_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "target.sock"
    other_path = tmp_path / "other.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    embed_daemon_files.write_metadata(other_path, nonce="secret", pid=4242, command=["daemon"])
    embed_daemon_files.metadata_file_path(other_path).replace(metadata_path)

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal when metadata belongs to another socket")

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", _always_pid_alive)
    monkeypatch.setattr(embed_daemon_files, "process_command", _daemon_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fail_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is False
    assert result["killed"] is False
    assert "does not match socket" in str(result["reason"])
    assert metadata_path.exists()


def test_kill_daemon_accepts_metadata_from_a_different_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kill binds to the socket and the daemon's command line, not to the starting install."""
    path = tmp_path / "source-mismatch.sock"
    metadata_path = embed_daemon_files.metadata_file_path(path)
    command = _serving_command(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": command,
                "nonce": "secret",
                "pid": 4242,
                "protocol": embed_daemon_files.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "/tmp/other-agent-practice-docs/embed_daemon.py",
            }
        ),
        encoding="utf-8",
    )
    os.chmod(metadata_path, 0o600)
    killed: list[tuple[int, int]] = []

    def fake_pid_is_alive(_pid: int) -> bool:
        return not killed

    def fake_kill(pid: int, sig: int) -> None:
        killed.append((pid, sig))

    def recorded_command(_pid: int) -> list[str]:
        return command

    monkeypatch.setattr(embed_daemon_files, "pid_is_alive", fake_pid_is_alive)
    monkeypatch.setattr(embed_daemon_files, "process_command", recorded_command)
    monkeypatch.setattr(embed_daemon.os, "kill", fake_kill)

    result = embed_daemon_control.kill_daemon(path, force=True, timeout_sec=0.1)

    assert result["ok"] is True, result
    assert killed == [(4242, signal.SIGKILL)]
    assert not metadata_path.exists()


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
    while not embed_daemon_files.can_connect(path):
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
            embed_daemon_files.read_line_limited(server, max_bytes=1024, timeout_sec=0.05)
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

    monkeypatch.setattr(embed_daemon_files, "_peer_uid", no_peer_uid)

    try:
        with pytest.raises(PermissionError, match="peer uid"):
            embed_daemon_files.verify_peer_uid(server)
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
    from agent_practice_docs import embed

    calls: list[tuple[str, dict[str, object]]] = []

    def fake_request(op: str, payload: dict[str, object]) -> object:
        calls.append((op, payload))
        return {"available": True, "model_revision": "test-rev", "device": "cuda:0"}

    def fail_inproc_load() -> bool:
        raise AssertionError("caller process must not load the model in daemon mode")

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(embed_daemon_control, "request", fake_request)
    monkeypatch.setattr(embed, "_load", fail_inproc_load)
    monkeypatch.setattr(embed, "_load_attempted", False)
    monkeypatch.setattr(embed, "_STATE", embed._EmbedState())
    embed._set_available(False)
    embed._set_model_revision("unknown")

    assert embed.is_available(load=True) is True
    assert embed.model_revision() == "test-rev"
    assert embed.model_device() == "cuda:0"
    assert calls == [("ensure", {}), ("status", {})]


def test_embed_query_uses_daemon_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs import embed

    calls: list[tuple[str, dict[str, object]]] = []

    def fake_request(op: str, payload: dict[str, object]) -> object:
        calls.append((op, payload))
        return [0.5] * embed.DIM

    def fail_inproc_load() -> bool:
        raise AssertionError("caller process must not load the model in daemon mode")

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(embed_daemon_control, "request", fake_request)
    monkeypatch.setattr(embed, "_load", fail_inproc_load)
    monkeypatch.setattr(embed, "_load_attempted", False)
    monkeypatch.setattr(embed, "_STATE", embed._EmbedState())
    embed._set_available(False)
    embed._set_model_revision("unknown")

    assert embed.embed_query("hello") == [0.5] * embed.DIM
    assert calls == [("embed_query", {"text": "hello"})]


def _semantic_inproc_available() -> bool:
    """Detect whether the in-process semantic stack can load (requires --extra semantic)."""
    old_mode = os.environ.get("AGENT_PRACTICE_DOCS_SEMANTIC_MODE")
    os.environ["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = "inproc"
    try:
        from agent_practice_docs import embed

        return embed.is_available(load=True)
    finally:
        if old_mode is None:
            os.environ.pop("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", None)
        else:
            os.environ["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = old_mode


@pytest.mark.skipif(
    not _semantic_inproc_available()
    and os.environ.get("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC") != "1",
    reason="semantic extra not installed",
)
def test_build_index_semantic_recovers_via_daemon_shared_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow first load must WAIT on the daemon's one shared model, not fall to lexical."""
    import tempfile

    from agent_practice_docs import embed, embed_daemon_control
    from agent_practice_docs.core.config import load_config
    from agent_practice_docs.hybrid import HybridBackend
    from agent_practice_docs.indexer import build_index
    from tests.conftest import make_git_repo

    # A short AF_UNIX runtime dir: deep pytest tmp paths exceed the ~108-char socket limit.
    runtime = Path(tempfile.mkdtemp(prefix="dgsock-"))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", raising=False)
    monkeypatch.setattr(embed, "_inproc_fallback_active", False)

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(repo_root, {"docs/a.md": "# Alpha\n\nshared model body\n"})
    cfg = load_config(repo)
    db = repo / ".agent-practice-docs" / "index.db"
    db.parent.mkdir(exist_ok=True)

    try:
        idx = build_index(repo, cfg, db, semantic=True)
        assert isinstance(idx.backend, HybridBackend), (
            "semantic build must wait for the daemon's shared model and produce HybridBackend"
        )
    finally:
        embed_daemon_control.kill_daemon(force=True)


@pytest.mark.skipif(not hasattr(os, "WNOHANG"), reason="POSIX only")
def test_reaper_reaps_recorded_exited_daemon() -> None:
    """Reaping an already-exited child removes the zombie; a second waitpid raises ChildProcessError."""
    # A subprocess is a child of this process (reapable via os.waitpid) yet avoids fork() in a
    # multi-threaded test process. `-c ""` exits almost immediately, leaving a zombie until waited.
    proc = subprocess.Popen([sys.executable, "-c", ""])
    pid = proc.pid
    # The child exits nearly instantly; 100 ms is conservative enough to guarantee a zombie.
    time.sleep(0.1)
    embed_daemon_control._reap_recorded_daemon(pid)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
    # The reaper already collected the child out from under Popen; record the exit so Popen's
    # finalizer neither re-waits nor emits a spurious "still running" ResourceWarning.
    proc.returncode = 0


@pytest.mark.skipif(not hasattr(os, "WNOHANG"), reason="POSIX only")
def test_reaper_is_noop_for_living_pid() -> None:
    """Reaping a living pid is a safe no-op: it must not raise and must not kill the child."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    pid = proc.pid
    try:
        embed_daemon_control._reap_recorded_daemon(pid)  # living child → WNOHANG returns (0, 0)
    finally:
        proc.kill()
        proc.wait()  # reap for cleanup


# --- Task 2: five-state loader machine + model idle-unload ---


@pytest.fixture
def loader_reset() -> Iterator[None]:
    """Reset the module-level loader/model state around a test that drives the state machine."""

    def _reset() -> None:
        embed_daemon._loader_thread = None
        embed_daemon._loader_state = "idle"
        embed_daemon._loader_error = None
        embed_daemon._loader_degraded_reason = None
        embed_daemon._last_embed_monotonic = None
        # A prior serve()'s teardown may have left the status-file shutdown latch set; clear it so
        # a direct _persist_status_file() in this test is not silently suppressed.
        embed_daemon._status_shutdown.clear()

    _reset()
    try:
        yield
    finally:
        _reset()


def _install_fake_loader(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    available: bool = True,
    device: str = "cpu",
    degraded: str | None = None,
    semantic_error: str | None = "semantic embeddings unavailable",
) -> dict[str, list[object]]:
    """Stub the embed contract so the daemon loader runs torch-free; return a call log."""
    from agent_practice_docs import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    calls: dict[str, list[object]] = {"load": [], "unload": []}

    def fake_ensure_loaded() -> bool:
        calls["load"].append(True)
        return available

    def fake_unload() -> None:
        calls["unload"].append(True)

    monkeypatch.setattr(embed, "ensure_loaded", fake_ensure_loaded)
    monkeypatch.setattr(embed, "unload", fake_unload, raising=False)
    monkeypatch.setattr(embed, "model_device", lambda: device)
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-fake")
    monkeypatch.setattr(embed, "last_degraded_reason", lambda: degraded, raising=False)
    monkeypatch.setattr(embed, "last_semantic_error", lambda: semantic_error)
    return calls


def test_loader_state_machine_full_cycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """idle -> loading -> ready -> unloaded -> loading -> ready with one shared model."""
    calls = _install_fake_loader(monkeypatch, tmp_path, available=True, device="cpu")

    assert embed_daemon._loader_snapshot()[0] == "idle"

    state, error = embed_daemon._wait_for_loader(5.0)
    assert state == "ready"
    assert error is None
    assert len(calls["load"]) == 1

    # Model-idle unload: backdate the last embed so the idle budget is exceeded.
    embed_daemon._last_embed_monotonic = time.monotonic() - 100.0
    assert embed_daemon._maybe_unload_idle_model(1.0) is True
    assert embed_daemon._loader_snapshot()[0] == "unloaded"
    assert len(calls["unload"]) == 1

    # Re-arm: the next embed op transparently reloads the shared model.
    state, error = embed_daemon._wait_for_loader(5.0)
    assert state == "ready"
    assert len(calls["load"]) == 2


def test_idle_unload_writes_only_the_actual_custom_socket_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """The reaper keeps a custom server's unload status beside its actual socket."""
    _install_fake_loader(monkeypatch, tmp_path, available=True, device="cpu")
    production = embed_daemon_files.default_configuration()
    experimental = embed_daemon.DaemonConfiguration(
        identity=production.identity,
        protocol_version="test-experimental",
        socket_partition="test-experimental",
        device_component="cpu",
        command_builder=production.command_builder,
    )
    served_socket = tmp_path / "served.sock"
    served_status = embed_daemon_files.status_file_path(served_socket, configuration=experimental)
    configured_status = embed_daemon_files.status_file_path(configuration=experimental)
    provider = embed_daemon._ProductionEmbeddingProvider()

    state, error = embed_daemon._wait_for_loader(5.0, provider, experimental, served_socket)

    assert state == "ready"
    assert error is None
    # The loader publishes "ready" before it stamps the last-embed time; join it so that stamp
    # cannot land after the backdate below.
    loader = embed_daemon._loader_thread
    assert loader is not None
    loader.join(timeout=5)
    assert served_status.exists()
    assert not configured_status.exists()

    embed_daemon._last_embed_monotonic = time.monotonic() - 100.0
    assert embed_daemon._maybe_unload_idle_model(1.0, provider, experimental, served_socket)

    status = json.loads(served_status.read_text(encoding="utf-8"))
    assert status["state"] == "unloaded"
    assert not configured_status.exists()


def test_loader_state_machine_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """A load that reports unavailable lands in the terminal error state."""
    _install_fake_loader(
        monkeypatch, tmp_path, available=False, semantic_error="model load failed: boom"
    )

    state, error = embed_daemon._wait_for_loader(5.0)
    assert state == "error"
    assert error == "model load failed: boom"
    # Error is terminal: a further loader kick does not re-arm.
    embed_daemon._start_loader()
    assert embed_daemon._loader_snapshot()[0] == "error"


def test_reaper_unloads_after_short_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """The model-idle reaper unloads a ready model once inactive past the budget."""
    calls = _install_fake_loader(monkeypatch, tmp_path)

    embed_daemon._wait_for_loader(5.0)
    assert embed_daemon._loader_snapshot()[0] == "ready"

    # A real reaper thread with a tiny idle budget should unload without any embed activity.
    stop = threading.Event()
    reaper = threading.Thread(target=embed_daemon._run_reaper, args=(0.05, stop), daemon=True)
    reaper.start()
    try:
        deadline = time.monotonic() + 2.0
        while embed_daemon._loader_snapshot()[0] != "unloaded":
            assert time.monotonic() < deadline, "reaper did not unload the idle model"
            time.sleep(0.02)
    finally:
        stop.set()
        reaper.join(timeout=1.0)

    assert calls["unload"] == [True]
    assert embed_daemon._loader_snapshot()[0] == "unloaded"


def test_in_flight_encode_is_never_unloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """The reaper waits on _model_lock: an in-flight encode is never unloaded mid-call."""
    calls = _install_fake_loader(monkeypatch, tmp_path)

    embed_daemon._wait_for_loader(5.0)
    assert embed_daemon._loader_snapshot()[0] == "ready"
    embed_daemon._last_embed_monotonic = time.monotonic() - 100.0  # idle exceeded

    unloaded_flag: list[bool] = []

    def attempt_unload() -> None:
        unloaded_flag.append(embed_daemon._maybe_unload_idle_model(0.01))

    with embed_daemon._model_lock:
        reaper = threading.Thread(target=attempt_unload, daemon=True)
        reaper.start()
        # While the encode holds the lock, the reaper cannot unload.
        time.sleep(0.2)
        assert calls["unload"] == []
        assert embed_daemon._loader_snapshot()[0] == "ready"

    reaper.join(timeout=1.0)
    assert unloaded_flag == [True]
    assert calls["unload"] == [True]
    assert embed_daemon._loader_snapshot()[0] == "unloaded"


def test_model_idle_sec_defaults_to_fifteen_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unset MODEL_IDLE_SEC frees VRAM after 15 min idle; an invalid value falls back to it."""
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", raising=False)
    assert embed_daemon._model_idle_sec() == 900.0
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "not-a-number")
    assert embed_daemon._model_idle_sec() == 900.0


def test_model_idle_sec_zero_never_unloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """Explicit idle 0 preserves the always-resident behavior for the process lifetime."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")
    assert embed_daemon._model_idle_sec() == 0.0

    calls = _install_fake_loader(monkeypatch, tmp_path)
    embed_daemon._wait_for_loader(5.0)
    embed_daemon._last_embed_monotonic = time.monotonic() - 1000.0

    assert embed_daemon._maybe_unload_idle_model(0.0) is False
    assert calls["unload"] == []
    assert embed_daemon._loader_snapshot()[0] == "ready"


def test_status_fields_present_at_each_state(
    monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """status carries state/resident/device_policy/degraded_reason/device at every edge."""
    from agent_practice_docs import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    monkeypatch.setattr(embed_daemon, "_start_loader", _noop_loader_start)
    monkeypatch.setattr(embed, "model_device", lambda: "cuda:0")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1")

    def status_for(state: str, error: str | None) -> dict[str, object]:
        monkeypatch.setattr(embed_daemon, "_loader_snapshot", lambda: (state, error))
        response = embed_daemon._handle_request({"op": "status"})
        result = response["result"]
        assert isinstance(result, dict)
        return cast("dict[str, object]", result)

    idle = status_for("idle", None)
    assert idle["state"] == "idle"
    assert idle["resident"] is False
    assert idle["device"] is None
    assert idle["device_policy"] == "auto"
    assert idle["degraded_reason"] is None
    assert "error" not in idle

    loading = status_for("loading", None)
    assert loading["state"] == "loading"
    assert loading["resident"] is False
    assert loading["device"] is None

    embed_daemon._loader_degraded_reason = "cuda load failed: oom; running on CPU"
    ready = status_for("ready", None)
    assert ready["state"] == "ready"
    assert ready["resident"] is True
    assert ready["available"] is True
    assert ready["device"] == "cuda:0"
    assert ready["device_policy"] == "auto"
    assert ready["degraded_reason"] == "cuda load failed: oom; running on CPU"

    unloaded = status_for("unloaded", None)
    assert unloaded["state"] == "unloaded"
    assert unloaded["resident"] is False
    assert unloaded["device"] is None
    assert unloaded["degraded_reason"] is None

    errored = status_for("error", "model load failed: boom")
    assert errored["state"] == "error"
    assert errored["resident"] is False
    assert errored["error"] == "model load failed: boom"


def test_status_snapshot_available_is_alias_of_resident(
    monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """``available`` is a derived alias of ``resident`` at every state — do not drop the field.

    Guards against a future refactor silently dropping ``available`` (still read by embed.py and
    asserted across the status tests).
    """
    from agent_practice_docs import embed

    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1")
    for state in ("idle", "loading", "ready", "unloaded", "error"):
        monkeypatch.setattr(embed_daemon, "_loader_snapshot", lambda s=state: (s, None))
        snapshot = embed_daemon._build_status_snapshot()
        assert "available" in snapshot
        assert snapshot["available"] == snapshot["resident"]
        assert snapshot["resident"] is (state == "ready")


def test_status_snapshot_stays_torch_free_off_cuda_resident_path(
    monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """idle/loading/unloaded/error (and a non-cuda ready) snapshots never import torch."""
    import builtins

    from agent_practice_docs import embed

    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1")

    real_import = builtins.__import__

    def guarded_import(
        name: str,
        import_globals: Mapping[str, object] | None = None,
        import_locals: Mapping[str, object] | None = None,
        fromlist: Sequence[str] = (),
        level: int = 0,
    ) -> object:
        if name == "torch":
            raise AssertionError("status must not import torch off the CUDA-resident path")
        return real_import(name, import_globals, import_locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)

    for state in ("idle", "loading", "unloaded", "error"):
        monkeypatch.setattr(embed_daemon, "_loader_snapshot", lambda s=state: (s, "boom"))
        embed_daemon._build_status_snapshot()  # must not raise
    # A non-cuda ready model is also torch-free: the VRAM read is CUDA-only.
    monkeypatch.setattr(embed_daemon, "_loader_snapshot", lambda: ("ready", None))
    ready = embed_daemon._build_status_snapshot()
    assert "resident_vram_bytes" not in ready


def test_status_poll_across_idle_window_does_not_defeat_unload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """A tight ``status`` poll loop must not re-arm the loader or pin the model against unload.

    Pure ``status`` neither refreshes the model-idle clock nor re-arms the loader, so the reaper
    still unloads and a post-unload poll storm does not trigger a reload.
    """
    calls = _install_fake_loader(monkeypatch, tmp_path, available=True, device="cpu")

    state, _error = embed_daemon._wait_for_loader(5.0)
    assert state == "ready"
    assert len(calls["load"]) == 1

    # Poll status hard while resident + idle-expired: it must not touch the model-idle clock.
    embed_daemon._last_embed_monotonic = time.monotonic() - 100.0
    for _ in range(50):
        embed_daemon._handle_request({"op": "status"})
    assert embed_daemon._maybe_unload_idle_model(1.0) is True
    assert embed_daemon._loader_snapshot()[0] == "unloaded"
    assert len(calls["unload"]) == 1

    # Poll status hard across the unloaded window: it must NOT re-arm a fresh load.
    for _ in range(50):
        result = embed_daemon._handle_request({"op": "status"})["result"]
        assert isinstance(result, dict)
        assert result["state"] == "unloaded"
    assert len(calls["load"]) == 1

    # ...whereas an explicit ensure op re-arms the loader on demand.
    embed_daemon._handle_request({"op": "ensure"})
    state, _error = embed_daemon._wait_for_loader(5.0)
    assert state == "ready"
    assert len(calls["load"]) == 2


# --- Task 3: connect-only (no-spawn) + ensure_ready ---


def test_connect_only_ensure_daemon_never_spawns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Connect-only never spawns, writes metadata, or touches pids when the owner is absent."""
    path = tmp_path / "embed.sock"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", raising=False)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("connect-only must never spawn a daemon")

    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FailPopen)

    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        embed_daemon_control.ensure_daemon(path)

    assert not path.exists()
    assert not embed_daemon_files.metadata_file_path(path).exists()


def test_connect_wait_picks_up_socket_appearing_mid_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connect-only client waits up to CONNECT_WAIT_SEC for an owner socket that appears."""
    path = tmp_path / "embed.sock"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "3")

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("connect-only must never spawn a daemon")

    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FailPopen)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    started = threading.Event()

    def bring_up_socket() -> None:
        time.sleep(0.3)
        server.bind(str(path))
        os.chmod(path, 0o600)
        server.listen(1)
        started.set()

    binder = threading.Thread(target=bring_up_socket, daemon=True)
    binder.start()
    try:
        # Returns (does not raise) once the socket appears within the wait budget.
        embed_daemon_control.ensure_daemon(path)
        assert started.is_set()
    finally:
        binder.join(timeout=1.0)
        server.close()
        if path.exists():
            path.unlink()


def test_connect_only_absent_socket_raises_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no owner and a short wait, connect-only raises DaemonUnavailableError."""
    path = tmp_path / "embed.sock"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "0.2")

    start = time.monotonic()
    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        embed_daemon_control.ensure_daemon(path)
    assert time.monotonic() - start >= 0.15


def test_ensure_ready_spawn_true_returns_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ensure_ready(spawn=True) kicks the loader via ``ensure`` then polls ``status`` to ready."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: target)

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)

    ops: list[str] = []

    def fake_request(op: str, _payload: dict[str, object]) -> object:
        ops.append(op)
        if len(ops) < 2:
            return {"state": "loading", "available": False, "resident": False}
        return {
            "state": "ready",
            "available": True,
            "resident": True,
            "device": "cpu",
            "device_policy": "auto",
            "degraded_reason": None,
        }

    monkeypatch.setattr(embed_daemon_control, "request", fake_request)

    result = embed_daemon_control.ensure_ready(5.0, spawn=True)
    assert result["state"] == "ready"
    assert result["resident"] is True
    # The loader is kicked once via ``ensure`` before the pure ``status`` polls.
    assert ops[0] == "ensure"
    assert ops[1:] == ["status"]
    assert "ensure" not in ops[1:]


def test_ensure_ready_returns_loading_within_tight_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A still-loading daemon returns its loading status when the tight budget elapses."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: target)

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    def _loading_request(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "loading", "available": False, "resident": False}

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(embed_daemon_control, "request", _loading_request)

    start = time.monotonic()
    result = embed_daemon_control.ensure_ready(0.15, spawn=True)
    elapsed = time.monotonic() - start
    assert result["state"] == "loading"
    assert elapsed < 1.0


def test_ensure_ready_connect_only_never_spawns_and_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ensure_ready under connect-only resolves spawn=False and never spawns; reports unavailable."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: target)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "0")

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("connect-only must never spawn a daemon")

    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FailPopen)

    def fail_request(_op: str, _payload: dict[str, object]) -> object:
        raise AssertionError("connect-only ensure_ready must not poll an absent daemon")

    monkeypatch.setattr(embed_daemon_control, "request", fail_request)

    result = embed_daemon_control.ensure_ready(0.2)
    assert result["state"] == "unavailable"
    assert result["resident"] is False
    assert not target.exists()


def test_ensure_ready_connect_only_polls_ready_when_socket_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ensure_ready(spawn=False) waits for the socket then polls to ready — without spawning."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: target)

    def _no_connect_only(_target: Path) -> None:
        return None

    def _ready_request(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "ready", "available": True, "resident": True}

    monkeypatch.setattr(embed_daemon_control, "_ensure_connect_only", _no_connect_only)
    monkeypatch.setattr(embed_daemon_control, "request", _ready_request)

    result = embed_daemon_control.ensure_ready(1.0, spawn=False)
    assert result["state"] == "ready"
    assert result["resident"] is True


def test_ensure_ready_warns_on_device_policy_mismatch_but_proceeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A shared daemon whose device policy differs from the client's request warns, then serves."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: target)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    def _cuda_status(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "ready", "resident": True, "device_policy": "cuda"}

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(embed_daemon_control, "request", _cuda_status)

    with caplog.at_level("WARNING"):
        result = embed_daemon_control.ensure_ready(1.0, spawn=True)

    assert result["state"] == "ready"
    assert any("device policy" in record.getMessage() for record in caplog.records)


def test_ensure_ready_no_warning_when_device_policy_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No mismatch warning when the daemon's policy equals the client's requested policy."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: target)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    def _auto_status(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "ready", "resident": True, "device_policy": "auto"}

    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(embed_daemon_control, "request", _auto_status)

    with caplog.at_level("WARNING"):
        embed_daemon_control.ensure_ready(1.0, spawn=True)

    assert not any("device policy" in record.getMessage() for record in caplog.records)


def test_stop_daemon_refuses_in_connect_only_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connect-only client must refuse to control the shared owner's daemon, poking no pid."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: tmp_path / "shared.sock")

    def _fail_status(_path: Path | None = None) -> dict[str, object]:
        pytest.fail("connect-only stop must not call daemon_status / poke pids")

    monkeypatch.setattr(embed_daemon_control, "daemon_status", _fail_status)

    result = embed_daemon_control.stop_daemon()
    assert result["ok"] is False
    assert result["stopped"] is False
    assert "owner-only" in str(result["reason"])


def test_kill_daemon_refuses_in_connect_only_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """kill from a connect-only client must never os.kill a foreign-namespace pid."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: tmp_path / "shared.sock")

    def _boom(*_args: object, **_kwargs: object) -> None:
        pytest.fail("connect-only kill must not signal any pid")

    def _fail_status(_path: Path | None = None) -> dict[str, object]:
        pytest.fail("connect-only kill must not call daemon_status / poke pids")

    monkeypatch.setattr(embed_daemon.os, "kill", _boom)
    monkeypatch.setattr(embed_daemon_control, "daemon_status", _fail_status)

    result = embed_daemon_control.kill_daemon()
    assert result["ok"] is False
    assert result["killed"] is False
    assert "owner-only" in str(result["reason"])


def test_model_idle_sec_ignores_unparseable_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The settings layer skips an unparseable MODEL_IDLE_SEC, so the default applies."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "off")
    assert embed_daemon._model_idle_sec() == 900.0


def test_protocol_version_bumped_for_busy_reply_wire_change() -> None:
    """The busy-reply wire change (a client-visible envelope shape change) gets a clean cutover:
    a pre-bump client cannot parse a busy envelope, so the digest partition must keep it off a
    new daemon's socket rather than let the two rendezvous.
    """
    assert embed_daemon_files.PROTOCOL_VERSION == "4"


# --- Task 4b: daemon-maintained status file + heartbeat ---

# The liveness fields the status file adds on top of the shared status snapshot; excluded when
# comparing the file body against the ``status`` op response. ``last_embed_age_sec`` is also
# excluded from exact comparison since it advances between the file write and the op call.
_STATUS_LIVENESS_KEYS = {
    "schema_version",
    "pid",
    "protocol",
    "socket",
    "written_at",
    "written_at_iso",
}


def _status_snapshot_fields(body: dict[str, object]) -> dict[str, object]:
    """Reduce a file body (or op result) to the stable, shared snapshot fields for comparison."""
    return {
        key: value
        for key, value in body.items()
        if key not in _STATUS_LIVENESS_KEYS and key != "last_embed_age_sec"
    }


def test_status_file_tracks_loader_transitions_and_matches_status_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """The status file appears at ``idle`` and follows loading -> ready -> unloaded, and its
    state fields equal the ``status`` op's at every point (one producer, C3)."""
    from agent_practice_docs import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    release = threading.Event()

    def blocking_load() -> bool:
        release.wait(5.0)
        return True

    monkeypatch.setattr(embed, "ensure_loaded", blocking_load)
    monkeypatch.setattr(embed, "unload", lambda: None, raising=False)
    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-fake")
    monkeypatch.setattr(embed, "last_degraded_reason", lambda: None, raising=False)
    monkeypatch.setattr(embed, "last_semantic_error", lambda: "unavailable")

    status_path = embed_daemon_files.status_file_path()

    def read_body() -> dict[str, object]:
        return cast("dict[str, object]", json.loads(status_path.read_text(encoding="utf-8")))

    def op_result() -> dict[str, object]:
        result = embed_daemon._handle_request({"op": "status"})["result"]
        assert isinstance(result, dict)
        return cast("dict[str, object]", result)

    def wait_for_state(state: str) -> dict[str, object]:
        deadline = time.monotonic() + 3.0
        while True:
            body = read_body()
            if body["state"] == state:
                return body
            assert time.monotonic() < deadline, f"status file never reached {state!r}"
            time.sleep(0.02)

    # Initial ``idle`` (serve writes this right after listen; simulate that first write here).
    embed_daemon._persist_status_file()
    idle = read_body()
    assert idle["state"] == "idle"
    assert idle["resident"] is False
    assert _status_snapshot_fields(idle) == _status_snapshot_fields(op_result())
    # Liveness fields the observer relies on.
    assert idle["schema_version"] == 1
    assert idle["protocol"] == embed_daemon_files.PROTOCOL_VERSION
    assert idle["pid"] == os.getpid()
    assert idle["socket"] == str(embed_daemon_files.socket_path())
    assert isinstance(idle["written_at"], float)
    assert isinstance(idle["written_at_iso"], str)

    # loading: the transition write fires from _start_loader after _loader_lock is released.
    embed_daemon._start_loader()
    loading = wait_for_state("loading")
    assert loading["resident"] is False
    assert _status_snapshot_fields(loading) == _status_snapshot_fields(op_result())

    # ready: _run_loader publishes the file once the (blocked) load completes.
    release.set()
    ready = wait_for_state("ready")
    assert ready["resident"] is True
    assert ready["device"] == "cpu"
    assert ready["model_revision"] == "rev-fake"
    assert _status_snapshot_fields(ready) == _status_snapshot_fields(op_result())

    # unloaded: the model-idle reaper publishes the file from _mark_unloaded.
    embed_daemon._last_embed_monotonic = time.monotonic() - 100.0
    assert embed_daemon._maybe_unload_idle_model(1.0) is True
    unloaded = wait_for_state("unloaded")
    assert unloaded["resident"] is False
    assert unloaded["device"] is None
    assert _status_snapshot_fields(unloaded) == _status_snapshot_fields(op_result())


def test_status_file_is_atomic_and_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """A concurrent reader never parses a partial file, and the file mode is 0o600."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))

    embed_daemon._persist_status_file()
    status_path = embed_daemon_files.status_file_path()
    assert stat.S_IMODE(status_path.stat().st_mode) == 0o600

    stop = threading.Event()
    parse_errors: list[Exception] = []
    reads = [0]

    def writer() -> None:
        while not stop.is_set():
            embed_daemon._persist_status_file()

    def reader() -> None:
        while not stop.is_set():
            try:
                text = status_path.read_text(encoding="utf-8")
            except FileNotFoundError:  # pragma: no cover - replace keeps the path present
                continue
            if not text:
                continue
            try:
                json.loads(text)
                reads[0] += 1
            except json.JSONDecodeError as exc:  # pragma: no cover - would prove non-atomicity
                parse_errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(2)]
    threads += [threading.Thread(target=reader) for _ in range(2)]
    for thread in threads:
        thread.start()
    time.sleep(0.5)
    stop.set()
    for thread in threads:
        thread.join(timeout=2.0)

    assert parse_errors == []
    assert reads[0] > 0  # the readers actually observed complete files
    # os.replace preserves the 0o600 temp-file mode onto the final path.
    assert stat.S_IMODE(status_path.stat().st_mode) == 0o600


def _drive_heartbeat_advance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, model_idle_sec: str | None
) -> None:
    """Assert the dedicated heartbeat thread advances ``written_at`` with state unchanged."""
    monkeypatch.setattr(embed_daemon, "HEARTBEAT_INTERVAL_SEC", 0.05)
    if model_idle_sec is None:
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", raising=False)
    else:
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", model_idle_sec)

    path = tmp_path / "heartbeat.sock"
    embed_daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
        daemon=True,
    )
    thread.start()
    status_path = embed_daemon_files.status_file_path(path)
    try:
        deadline = time.monotonic() + 2.0
        while not status_path.exists():
            assert time.monotonic() < deadline, "status file never appeared"
            time.sleep(0.01)
        first = cast("dict[str, object]", json.loads(status_path.read_text(encoding="utf-8")))
        assert first["state"] == "idle"
        w0 = first["written_at"]
        assert isinstance(w0, float)

        deadline = time.monotonic() + 2.0
        while True:
            cur = cast("dict[str, object]", json.loads(status_path.read_text(encoding="utf-8")))
            written = cur["written_at"]
            assert isinstance(written, float)
            if written > w0:
                assert cur["state"] == "idle"  # heartbeat refreshes without a state change
                break
            assert time.monotonic() < deadline, "heartbeat did not advance written_at"
            time.sleep(0.02)
    finally:
        embed_client.request_once(path, {"op": "shutdown"}, nonce="secret", timeout_sec=1.0)
        thread.join(timeout=2.0)
    assert not thread.is_alive()


def test_heartbeat_advances_written_at_with_idle_unload_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """Heartbeat refreshes ``written_at`` in the default idle-unload-on mode (reaper running)."""
    _drive_heartbeat_advance(tmp_path, monkeypatch, model_idle_sec=None)


def test_heartbeat_advances_written_at_with_idle_unload_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """Heartbeat refreshes ``written_at`` even with MODEL_IDLE_SEC=0, where NO reaper runs."""
    _drive_heartbeat_advance(tmp_path, monkeypatch, model_idle_sec="0")


def test_heartbeat_is_not_stalled_by_model_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """A long operation holding ``_model_lock`` must not stall the heartbeat into staleness."""
    monkeypatch.setattr(embed_daemon, "HEARTBEAT_INTERVAL_SEC", 0.05)
    # Isolate the heartbeat: no reaper (which also takes _model_lock) should be involved.
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")

    path = tmp_path / "locked.sock"
    embed_daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
        daemon=True,
    )
    thread.start()
    status_path = embed_daemon_files.status_file_path(path)
    try:
        deadline = time.monotonic() + 2.0
        while not status_path.exists():
            assert time.monotonic() < deadline, "status file never appeared"
            time.sleep(0.01)

        # Simulate a multi-second encode holding _model_lock for many heartbeat intervals.
        with embed_daemon._model_lock:
            before = cast("dict[str, object]", json.loads(status_path.read_text(encoding="utf-8")))
            w0 = before["written_at"]
            assert isinstance(w0, float)
            advanced = False
            hold_deadline = time.monotonic() + 0.5  # ~10 heartbeat intervals
            while time.monotonic() < hold_deadline:
                cur = cast("dict[str, object]", json.loads(status_path.read_text(encoding="utf-8")))
                written = cur["written_at"]
                assert isinstance(written, float)
                if written > w0:
                    advanced = True
                    break
                time.sleep(0.02)
            assert advanced, "heartbeat stalled behind a _model_lock holder (false staleness)"
    finally:
        embed_client.request_once(path, {"op": "shutdown"}, nonce="secret", timeout_sec=1.0)
        thread.join(timeout=2.0)
    assert not thread.is_alive()


def test_status_file_goes_stale_when_writes_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """With no further writes, ``now - written_at`` crosses STATUS_STALE_SEC in a bounded window."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    # STATUS_STALE_SEC has no daemon-side reader; the observer (this test) owns the threshold.
    monkeypatch.setattr(embed_daemon, "STATUS_STALE_SEC", 0.3)

    # A daemon that wrote once and then died: the file is frozen at its last written_at.
    embed_daemon._persist_status_file()
    status_path = embed_daemon_files.status_file_path()
    body = cast("dict[str, object]", json.loads(status_path.read_text(encoding="utf-8")))
    written_at = body["written_at"]
    assert isinstance(written_at, float)
    assert time.time() - written_at < embed_daemon.STATUS_STALE_SEC  # fresh immediately after write

    deadline = time.monotonic() + embed_daemon.STATUS_STALE_SEC * 4 + 1.0
    while time.time() - written_at <= embed_daemon.STATUS_STALE_SEC:
        assert time.monotonic() < deadline, "frozen status file never read as stale"
        time.sleep(0.02)


def test_clean_shutdown_unlinks_status_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """A clean daemon shutdown removes the status file next to the socket."""
    path = tmp_path / "shutdown-status.sock"
    embed_daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=30.0, expected_nonce="secret"),
        daemon=True,
    )
    thread.start()
    status_path = embed_daemon_files.status_file_path(path)
    deadline = time.monotonic() + 2.0
    while not status_path.exists():
        assert time.monotonic() < deadline, "status file never appeared"
        time.sleep(0.01)
    assert status_path.exists()

    embed_client.request_once(path, {"op": "shutdown"}, nonce="secret", timeout_sec=1.0)
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert not status_path.exists()
    assert not path.exists()


def test_status_file_not_resurrected_after_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """A loader thread completing during/after teardown must not recreate the status file once
    serve() has begun shutdown — the _status_shutdown latch suppresses late writes (regression)."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    embed_daemon._persist_status_file()
    status_path = embed_daemon_files.status_file_path()
    assert status_path.exists()

    # Teardown begins exactly as serve()'s finally does: latch first, then unlink.
    embed_daemon._status_shutdown.set()
    status_path.unlink()

    # A loader thread finishing now (e.g. a blocked load that just completed) must NOT resurrect it.
    embed_daemon._loader_state = "ready"
    embed_daemon._persist_status_file()
    assert not status_path.exists()


def test_reap_recorded_daemon_if_any_is_a_noop_for_a_connect_only_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The periodic health reaper must skip the recorded pid in connect-only mode.

    ``agent_practice_docs_status`` calls this on every health check. The recorded pid belongs to
    the owner's PID namespace, so waiting on that number here could reap a real child
    this process spawned, taking it from asyncio's SIGCHLD watcher. A client never has
    a daemon child to reap, so the whole call is skipped. This mirrors the guard in
    ``daemon_status``.
    """
    path = tmp_path / "reaper-connect-only.sock"
    embed_daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=None)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)

    def _fail_reap(_pid: int | None) -> NoReturn:
        raise AssertionError("connect-only clients must not reap the recorded pid")

    monkeypatch.setattr(embed_daemon_control, "_reap_recorded_daemon", _fail_reap)

    embed_daemon_control.reap_recorded_daemon_if_any()


def test_reap_recorded_daemon_if_any_still_reaps_for_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner keeps reaping: it does share the namespace and can leave a zombie."""
    path = tmp_path / "reaper-owner.sock"
    embed_daemon_files.write_metadata(path, nonce="secret", pid=4321, command=None)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", raising=False)
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    reaped: list[int | None] = []
    monkeypatch.setattr(embed_daemon_control, "_reap_recorded_daemon", reaped.append)

    embed_daemon_control.reap_recorded_daemon_if_any()

    assert reaped == [4321]


# --- Task 5: busy replies, honest results, scaled budgets ---


def test_embed_query_returns_busy_within_server_busy_wait_sec_when_loader_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """A loader that has not finished within ``SERVER_BUSY_WAIT_SEC`` yields an honest busy
    envelope instead of holding the connection open for the full ``EMBED_LOADER_WAIT_SEC`` —
    the production failure this feature fixes.
    """
    from agent_practice_docs import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(embed_daemon_files, "SERVER_BUSY_WAIT_SEC", 0.05)
    release = threading.Event()

    def blocking_load() -> bool:
        release.wait(5.0)
        return True

    def fail_embed_query(_text: str) -> NoReturn:
        raise AssertionError("must never encode without a ready model")

    monkeypatch.setattr(embed, "ensure_loaded", blocking_load)
    monkeypatch.setattr(embed, "embed_query", fail_embed_query)

    try:
        started = time.monotonic()
        response = embed_daemon._handle_request({"op": "embed_query", "text": "hi"})
        elapsed = time.monotonic() - started

        assert response == {
            "ok": False,
            "busy": True,
            "state": "loading",
            "retry_after_sec": 0.05,
        }
        assert elapsed < 1.0, "busy reply must return well inside a client's timeout"
    finally:
        release.set()


def test_request_retries_busy_reply_until_loader_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``request`` treats a busy reply as transient: it retries with backoff and succeeds once
    the loader finishes, rather than surfacing ``DaemonBusyError`` on the first busy reply.
    """
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", _secret_metadata_reader(path))

    outcomes = iter([_busy(), _busy(), _ok([0.5, 0.5])])
    attempts: list[None] = []

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        attempts.append(None)
        return next(outcomes)

    monkeypatch.setattr(embed_client, "request_once", fake_request_once)

    result = embed_daemon_control.request("embed_query", {"text": "hello"})

    assert result == [0.5, 0.5]
    assert len(attempts) == 3


def test_request_raises_daemon_busy_error_after_deadline_with_elapsed_and_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Busy-retry exhaustion raises ``DaemonBusyError`` carrying the elapsed seconds and the
    number of busy responses seen, once the query deadline is exceeded.
    """
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon_files, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon_control, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(embed_daemon_files, "read_metadata", _secret_metadata_reader(path))
    monkeypatch.setattr(embed_client, "EMBED_QUERY_DEADLINE_SEC", 0.05)

    def always_busy(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_client.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client._RequestOutcome:
        return _busy(retry_after_sec=0.01)

    monkeypatch.setattr(embed_client, "request_once", always_busy)

    started = time.monotonic()
    with pytest.raises(
        embed_client.DaemonBusyError,
        match=r"\d+\.\d+s elapsed across \d+ busy responses",
    ):
        embed_daemon_control.request("embed_query", {"text": "hello"})
    assert time.monotonic() - started < 0.5


def test_send_embed_frame_does_not_start_a_request_after_its_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[float] = []

    def record_request(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client._RequestOutcome:
        del nonce
        calls.append(timeout_sec)
        return _ok("unexpected")

    monkeypatch.setattr(embed_daemon.time, "monotonic", lambda: 11.0)
    monkeypatch.setattr(embed_client, "request_once", record_request)

    with pytest.raises(embed_client.DaemonBusyError, match="across 0 busy responses"):
        embed_client.send_embed_frame(
            tmp_path / "embed.sock",
            {"op": "embed_query", "text": "query"},
            nonce="nonce",
            timeout_sec=30.0,
            deadline_sec=0.5,
            started=10.0,
        )

    assert calls == []


def test_send_embed_frame_caps_each_request_timeout_to_remaining_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    timeouts: list[float] = []

    def record_request(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client._RequestOutcome:
        del nonce
        timeouts.append(timeout_sec)
        return _ok("completed")

    monkeypatch.setattr(embed_daemon.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(embed_client, "request_once", record_request)

    result = embed_client.send_embed_frame(
        tmp_path / "embed.sock",
        {"op": "embed_query", "text": "query"},
        nonce="nonce",
        timeout_sec=30.0,
        deadline_sec=1.0,
        started=9.5,
    )

    assert result == "completed"
    assert timeouts == [0.5]


def test_embed_client_timeout_scales_above_flat_timeout_for_a_near_max_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A frame near ``MAX_REQUEST_BYTES`` computes a budget above ``CLIENT_REQUEST_TIMEOUT_SEC``
    — asserted on the computed value only, never by timing a real call.
    """
    del monkeypatch
    frame_bytes = embed_daemon_files.MAX_REQUEST_BYTES - 64

    budget = embed_client._embed_request_timeout_sec(frame_bytes)

    scaled = (
        embed_client.EMBED_REQUEST_BASE_SEC + frame_bytes / embed_client.EMBED_REQUEST_BYTES_PER_SEC
    )
    expected = min(
        max(scaled, embed_client.EMBED_REQUEST_MIN_SEC), embed_client.EMBED_REQUEST_MAX_SEC
    )
    assert budget == expected
    assert budget > embed_client.CLIENT_REQUEST_TIMEOUT_SEC


def test_socket_path_differs_between_protocol_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The protocol bump changes the socket digest so an old client never meets a new daemon."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))

    monkeypatch.setattr(embed_daemon_files, "PROTOCOL_VERSION", "3")
    path_v3 = embed_daemon_files.socket_path()
    monkeypatch.setattr(embed_daemon_files, "PROTOCOL_VERSION", "4")
    path_v4 = embed_daemon_files.socket_path()

    assert path_v3 != path_v4


def test_query_busy_deadline_is_shorter_than_the_document_deadline() -> None:
    """A query must not wait the document budget: it sits on the interactive search path.

    Waiting ten minutes for a busy daemon is worse there than returning the BM25 result the
    caller already has, so ``embed_query`` gets its own, much shorter busy-retry budget.
    """
    query_deadline = embed_client.client_deadline_sec("embed_query")
    document_deadline = embed_client.client_deadline_sec("embed_documents")

    assert query_deadline == embed_client.EMBED_QUERY_DEADLINE_SEC
    assert document_deadline == embed_client.EMBED_REQUEST_DEADLINE_SEC
    assert query_deadline < document_deadline


def test_query_busy_deadline_honors_its_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_QUERY_DEADLINE_SEC", "5")
    assert embed_client.client_deadline_sec("embed_query") == 5.0

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_QUERY_DEADLINE_SEC", "not-a-number")
    assert embed_client.client_deadline_sec("embed_query") == embed_client.EMBED_QUERY_DEADLINE_SEC


def test_busy_retry_backoff_is_capped_so_one_sleep_cannot_outlast_the_deadline() -> None:
    """Unbounded doubling reaches ~17 minutes by the tenth attempt.

    A single sleep that long would overshoot the very deadline the retry loop exists to
    respect, so the backoff is capped before jitter is applied.
    """
    ceiling = embed_client.BUSY_RETRY_MAX_SLEEP_SEC * 1.5  # cap plus the maximum jitter

    for attempt in range(1, 21):
        assert embed_client._busy_retry_sleep_sec(attempt, None) <= ceiling

    assert embed_client._busy_retry_sleep_sec(20, 2.0) <= ceiling


def test_daemon_module_path_is_the_embed_daemon_module() -> None:
    expected = Path(embed_daemon.__file__).resolve()
    assert embed_daemon_files.daemon_module_path() == expected


# --- One socket per machine, explicit endpoint and start (machine semantic settings) ---


def _write_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str) -> Path:
    path = tmp_path / "machine-settings.toml"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    return path


def _forbid_spawn(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn a daemon")

    monkeypatch.setattr(embed_daemon_control.subprocess, "Popen", FailPopen)


def test_machine_socket_ignores_install_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    monkeypatch.setattr(embed_daemon_files, "daemon_module_path", lambda: Path("/opt/a/d.py"))
    monkeypatch.setattr(embed_daemon_files.sys, "executable", "/usr/bin/python")
    first = embed_daemon_files.socket_path()
    monkeypatch.setattr(embed_daemon_files, "daemon_module_path", lambda: Path("/opt/b/d.py"))
    monkeypatch.setattr(embed_daemon_files.sys, "executable", "/usr/local/bin/python")
    assert embed_daemon_files.socket_path() == first


def test_machine_socket_identity_is_machine_without_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert embed_daemon_files._socket_identity() == "machine"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "team")
    assert embed_daemon_files._socket_identity() == "id:team"


def test_socket_id_still_partitions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    unpinned = embed_daemon_files.socket_path()
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "team-a")
    team_a = embed_daemon_files.socket_path()
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "team-b")
    assert len({unpinned, team_a, embed_daemon_files.socket_path()}) == 3


def test_explicit_endpoint_is_exact_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint = tmp_path / "other" / "shared.sock"
    _write_settings(monkeypatch, tmp_path, f'[semantic]\nendpoint = "unix://{endpoint}"\n')
    assert embed_daemon_files.socket_path() == endpoint
    configuration = embed_daemon_files.default_configuration()
    assert embed_daemon_files.socket_path_for_configuration(configuration) == endpoint
    assert embed_daemon_files.status_file_path() == endpoint.with_name("shared.sock.status.json")
    assert embed_daemon_files.semantic_error_path() == endpoint.with_name(
        "shared.sock.semantic-error"
    )
    assert not endpoint.parent.exists()


def test_socket_variables_override_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = tmp_path / "other" / "shared.sock"
    _write_settings(monkeypatch, tmp_path, f'[semantic]\nendpoint = "unix://{endpoint}"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "sockets"))
    monkeypatch.setattr(embed_daemon_control, "semantic_extra_installed", lambda: True)
    computed = embed_daemon_files.socket_path()
    assert computed != endpoint
    assert computed.parent == tmp_path / "sockets"
    assert not embed_daemon_control.connect_only()


def test_explicit_endpoint_never_spawns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint_dir = tmp_path / "foreign"
    endpoint = endpoint_dir / "shared.sock"
    _write_settings(
        monkeypatch, tmp_path, f'[semantic]\nstart = "auto"\nendpoint = "unix://{endpoint}"\n'
    )
    monkeypatch.setattr(embed_daemon_control, "semantic_extra_installed", lambda: True)
    _forbid_spawn(monkeypatch)

    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        embed_daemon_control.ensure_daemon()

    assert not endpoint_dir.exists()

    # A stale socket and metadata left by the endpoint's owner survive, mode untouched.
    endpoint_dir.mkdir(mode=0o700)
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(endpoint))
    stale.close()
    endpoint.chmod(0o666)
    metadata = embed_daemon_files.metadata_file_path(endpoint)
    metadata.write_text("{}", encoding="utf-8")

    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        embed_daemon_control.ensure_daemon()

    assert stat.S_ISSOCK(endpoint.lstat().st_mode)
    assert stat.S_IMODE(endpoint.lstat().st_mode) == 0o666
    assert metadata.read_text(encoding="utf-8") == "{}"


def test_stop_and_kill_refuse_explicit_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = tmp_path / "foreign" / "shared.sock"
    _write_settings(monkeypatch, tmp_path, f'[semantic]\nendpoint = "unix://{endpoint}"\n')

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a recorded pid")

    monkeypatch.setattr(embed_daemon_control.os, "kill", fail_kill)

    for result in (embed_daemon_control.stop_daemon(), embed_daemon_control.kill_daemon()):
        assert result["ok"] is False
        assert "connect-only" in str(result["reason"])
    assert not endpoint.parent.exists()


def test_base_install_does_not_spawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "auto"\n')
    monkeypatch.setattr(embed_daemon_control, "semantic_extra_installed", lambda: False)
    _forbid_spawn(monkeypatch)
    target = tmp_path / "embed.sock"

    with pytest.raises(embed_client.DaemonUnavailableError) as raised:
        embed_daemon_control.ensure_daemon(target)

    assert str(raised.value) == (
        f"no shared embedding daemon at {target}; start one with "
        "agent-practice-docs embed-daemon up from an install with the semantic extra, "
        f'or set mode = "lexical" in {settings}'
    )


def test_missing_daemon_message_names_user_file_when_no_file_in_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    target = tmp_path / "embed.sock"
    with pytest.raises(embed_client.DaemonUnavailableError) as raised:
        embed_daemon_control.ensure_daemon(target)
    user_file = tmp_path / "xdg" / "agent-practice-docs" / "config.toml"
    assert str(raised.value).endswith(f'set mode = "lexical" in {user_file}')


def test_start_never_is_connect_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embed_daemon_control, "semantic_extra_installed", lambda: True)
    assert embed_daemon_control.connect_only() is False
    _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "never"\n')
    assert embed_daemon_control.connect_only() is True
    _forbid_spawn(monkeypatch)
    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        embed_daemon_control.ensure_daemon(tmp_path / "embed.sock")


def test_semantic_extra_installed_checks_specs_without_importing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib.util

    real = importlib.util.find_spec
    missing = {"torch"}

    def fake(name: str, package: str | None = None) -> object:
        return None if name in missing else real(name, package)

    monkeypatch.setattr(embed_daemon_control.importlib.util, "find_spec", fake)
    assert embed_daemon_control.semantic_extra_installed() is False
    missing.clear()
    missing.add("sentence_transformers")
    assert embed_daemon_control.semantic_extra_installed() is False


def test_device_policy_and_disable_follow_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\ndevice = "cpu"\nmode = "lexical"\n')
    assert embed_daemon_files.device_policy() == "cpu"
    marker = tmp_path / "embed.sock.semantic-error"
    marker.write_text("boom")
    assert embed_daemon_files.read_semantic_error(tmp_path / "embed.sock") is None
    _write_settings(monkeypatch, tmp_path, '[semantic]\nmode = "shared"\n')
    assert embed_daemon_files.read_semantic_error(tmp_path / "embed.sock") == "boom"


def test_daemon_reads_unload_after_from_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')

    assert embed_daemon._model_idle_sec() == 90.0
    assert embed_daemon._start_model_idle_budget() == 90.0
    assert embed_daemon._build_status_snapshot()["model_idle_sec"] == 90.0


def test_idle_ttl_defaults_to_stay_up_with_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')

    assert embed_daemon_files.idle_ttl_sec() == float("inf")


def test_explicit_idle_ttl_still_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "120")

    assert embed_daemon_files.idle_ttl_sec() == 120.0


def test_idle_ttl_keeps_today_default_without_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))
    monkeypatch.setattr(
        "agent_practice_docs.semantic_settings.SYSTEM_SETTINGS_PATH", tmp_path / "no-system.toml"
    )

    assert embed_daemon_files.idle_ttl_sec() == embed_daemon_files.DEFAULT_IDLE_TTL_SEC


def test_unload_after_mismatch_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    status: embed_daemon_files.JsonObject = {"state": "ready", "model_idle_sec": 600.0}

    with caplog.at_level("WARNING"):
        embed_daemon_control._warn_on_policy_mismatch(status)

    messages = [record.getMessage() for record in caplog.records]
    assert any("600" in message and "90" in message for message in messages)


def test_status_reports_startup_idle_budget_after_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    monkeypatch.setattr(embed_daemon, "_active_model_idle_sec", 900.0)
    embed_daemon._start_model_idle_budget()

    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "5m"\n')
    snapshot = embed_daemon._build_status_snapshot()
    assert snapshot["model_idle_sec"] == 90.0

    with caplog.at_level("WARNING"):
        embed_daemon_control._warn_on_policy_mismatch({**snapshot, "state": "ready"})
    assert any("90" in m and "300" in m for m in (r.getMessage() for r in caplog.records))


def test_unload_after_match_does_not_warn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    status: embed_daemon_files.JsonObject = {"state": "ready", "model_idle_sec": 90.0}

    with caplog.at_level("WARNING"):
        embed_daemon_control._warn_on_policy_mismatch(status)

    assert not caplog.records


def test_explicit_idle_ttl_ignores_a_broken_settings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, "not = [valid")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "120")

    assert embed_daemon_files.idle_ttl_sec() == 120.0


def test_status_op_survives_settings_file_breaking_after_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\ndevice = "cpu"\nunload_after = "90s"\n')
    monkeypatch.setattr(embed_daemon, "_active_model_idle_sec", 900.0)
    monkeypatch.setattr(embed_daemon, "_active_device_policy", "auto")
    embed_daemon._start_device_policy()
    embed_daemon._start_model_idle_budget()

    _write_settings(monkeypatch, tmp_path, "not = [valid")
    snapshot = embed_daemon._build_status_snapshot()

    assert snapshot["device_policy"] == "cpu"
    assert snapshot["model_idle_sec"] == 90.0
