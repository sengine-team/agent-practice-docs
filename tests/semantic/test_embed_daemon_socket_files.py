"""Embed daemon socket path, runtime directory, startup lock and stale socket cleanup."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import os
import socket
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_files,
    daemon_names,
    daemon_ownership,
    daemon_stale,
)
from agent_practice_docs.semantic.daemon_client import startup
from tests.semantic.daemon_support import _bound_stale_socket


def test_daemon_client_configuration_does_not_import_embed_runtime(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.daemon_client import daemon_state

target = daemon_names.socket_path()
status = daemon_state.daemon_status()
assert status["socket"] == str(target)
assert status["running"] is False
assert "agent_practice_docs.semantic.embedding.embed" not in sys.modules
""",
        ],
        env={**os.environ, "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_socket_path_is_stable_and_keyed_by_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda:0")

    first = daemon_names.socket_path()
    second = daemon_names.socket_path()

    assert first == second
    assert first.parent == tmp_path
    assert first.name.startswith("embed-")
    assert first.suffix == ".sock"

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    assert daemon_names.socket_path() != first


def test_socket_id_pins_rendezvous_across_differing_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID makes the socket name stable even when install identity differs."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    # Different install layouts: no pinned id still gives one socket per machine; a pinned id
    # keeps rendezvous across them too.
    monkeypatch.setattr(daemon_names, "daemon_module_path", lambda: Path("/opt/a/d.py"))
    machine_a = daemon_names.socket_path()
    monkeypatch.setattr(daemon_names, "daemon_module_path", lambda: Path("/opt/b/d.py"))
    assert daemon_names.socket_path() == machine_a

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "shared-owner")
    pinned_a = daemon_names.socket_path()
    assert pinned_a != machine_a
    monkeypatch.setattr(daemon_names, "daemon_module_path", lambda: Path("/opt/a/d.py"))
    assert daemon_names.socket_path() == pinned_a
    # A pinned id also subsumes the device policy: differing DEVICE still rendezvous (a client
    # whose policy differs is warned, not split onto a separate socket).
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    assert daemon_names.socket_path() == pinned_a
    # A different pinned id is a different rendezvous.
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "other-owner")
    assert daemon_names.socket_path() != pinned_a


def test_socket_dir_creates_private_runtime_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime_dir))

    path = daemon_names.socket_path()

    assert path.parent == runtime_dir
    mode = stat.S_IMODE(runtime_dir.stat().st_mode)
    assert mode == 0o700


def test_socket_dir_repairs_overly_permissive_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(mode=0o777)
    runtime_dir.chmod(0o777)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime_dir))

    daemon_names.socket_path()

    mode = stat.S_IMODE(runtime_dir.stat().st_mode)
    assert mode == 0o700


def test_socket_dir_rejects_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    runtime_dir = tmp_path / "runtime-link"
    runtime_dir.symlink_to(real_dir, target_is_directory=True)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime_dir))

    with pytest.raises(PermissionError):
        daemon_names.socket_path()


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

    monkeypatch.setattr(daemon_connect, "can_connect", fake_can_connect)

    def no_wait(_path: Path, _timeout_sec: float) -> None:
        return None

    monkeypatch.setattr(startup, "_wait_for_socket", no_wait)
    monkeypatch.setattr(startup.subprocess, "Popen", FakePopen)

    startup.ensure_daemon(path)
    startup.ensure_daemon(path)

    assert len(starts) == 1
    start = starts[0]
    assert start["command"][:3] == [
        sys.executable,
        "-m",
        "agent_practice_docs.semantic.daemon",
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

    monkeypatch.setattr(daemon_connect, "can_connect", cannot_connect)

    with pytest.raises(RuntimeError, match="not a socket"):
        startup.ensure_daemon(path)

    assert path.exists()


def test_ensure_daemon_does_not_replace_socket_when_recorded_pid_is_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    command = daemon_stale.process_command(os.getpid())
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn while recorded daemon pid is alive")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)

    try:
        with pytest.raises(RuntimeError, match="still alive"):
            startup.ensure_daemon(path)
        assert path.exists()
    finally:
        sock.close()


def test_ensure_daemon_does_not_spawn_when_live_metadata_exists_without_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    command = daemon_stale.process_command(os.getpid())
    assert command is not None
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn while recorded daemon pid is alive")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)

    with pytest.raises(RuntimeError, match="still alive"):
        startup.ensure_daemon(path)

    assert daemon_names.metadata_file_path(path).exists()


def test_ensure_daemon_replaces_socket_when_recorded_pid_command_mismatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    daemon_files.write_metadata(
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

    monkeypatch.setattr(startup.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(startup, "_wait_for_socket", no_wait)

    try:
        startup.ensure_daemon(path)
    finally:
        sock.close()

    assert len(starts) == 1


def test_remove_stale_socket_recovers_from_oversized_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    _bound_stale_socket(path)
    metadata_path.write_text("x" * (daemon_files.MAX_METADATA_BYTES + 1), encoding="utf-8")
    metadata_path.chmod(0o600)

    daemon_stale.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_remove_stale_socket_recovers_from_invalid_json_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    _bound_stale_socket(path)
    metadata_path.write_text("{", encoding="utf-8")
    metadata_path.chmod(0o600)

    daemon_stale.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_missing_metadata_command_does_not_validate_live_pid(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    _bound_stale_socket(path)
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=None)

    daemon_stale.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_missing_nonce_metadata_does_not_validate_live_pid(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    command = daemon_stale.process_command(os.getpid())
    assert command is not None
    _bound_stale_socket(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": command,
                "pid": os.getpid(),
                "protocol": daemon_names.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "test",
            }
        ),
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)

    daemon_stale.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_non_private_metadata_is_recoverable_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    command = daemon_stale.process_command(os.getpid())
    assert command is not None
    _bound_stale_socket(path)
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=command)
    metadata_path.chmod(0o644)

    daemon_stale.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_wrong_owner_metadata_raises_before_socket_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    _bound_stale_socket(path)
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=["daemon"])
    metadata_identity = (metadata_path.lstat().st_dev, metadata_path.lstat().st_ino)
    is_owned_by_current_user = daemon_ownership.is_owned_by_current_user

    def fake_is_owned_by_current_user(st_result: os.stat_result) -> bool:
        identity = (st_result.st_dev, st_result.st_ino)
        if identity == metadata_identity:
            return False
        return is_owned_by_current_user(st_result)

    monkeypatch.setattr(
        daemon_ownership,
        "is_owned_by_current_user",
        fake_is_owned_by_current_user,
    )

    with pytest.raises(PermissionError, match="metadata is not owned"):
        daemon_stale.remove_stale_socket_or_raise(path)

    assert path.exists()
    assert metadata_path.exists()


def test_read_metadata_rejects_symlink_without_following_target(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    target = tmp_path / "target.json"
    target.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": os.getpid(),
                "protocol": daemon_names.PROTOCOL_VERSION,
            }
        ),
        encoding="utf-8",
    )
    metadata_path.symlink_to(target)

    with pytest.raises(PermissionError):
        daemon_files.read_metadata(path)

    assert target.read_text(encoding="utf-8").startswith("{")


def test_stale_cleanup_unlinks_metadata_symlink_without_touching_target(
    tmp_path: Path,
) -> None:
    tmp_path.chmod(0o700)
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    target = tmp_path / "target.json"
    target.write_text("keep", encoding="utf-8")
    _bound_stale_socket(path)
    metadata_path.symlink_to(target)

    daemon_stale.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()
    assert target.read_text(encoding="utf-8") == "keep"


def test_open_private_lock_rejects_symlink(tmp_path: Path) -> None:
    lock_path = tmp_path / "embed.lock"
    target = tmp_path / "target.lock"
    target.write_bytes(b"")
    lock_path.symlink_to(target)

    with pytest.raises(PermissionError):
        daemon_ownership.open_private_lock(lock_path)

    assert target.exists()


def test_unreadable_actual_command_does_not_validate_live_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    _bound_stale_socket(path)
    daemon_files.write_metadata(
        path,
        nonce="secret",
        pid=os.getpid(),
        command=["/unreadable/daemon"],
    )

    def no_process_command(_pid: int) -> list[str] | None:
        return None

    monkeypatch.setattr(daemon_stale, "process_command", no_process_command)

    daemon_stale.remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata_path.exists()


def test_non_regular_metadata_raises_before_socket_unlink(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    _bound_stale_socket(path)
    metadata_path.mkdir()

    with pytest.raises(PermissionError, match="metadata"):
        daemon_stale.remove_stale_socket_or_raise(path)

    assert path.exists()
    assert metadata_path.is_dir()


def test_daemon_module_path_is_the_embed_daemon_module() -> None:
    from agent_practice_docs.semantic import daemon as daemon_entry

    expected = Path(daemon_entry.__file__).resolve()
    assert daemon_names.daemon_module_path() == expected


def test_metadata_records_the_package_version(tmp_path: Path) -> None:
    from agent_practice_docs.core import version

    path = tmp_path / "embed.sock"
    daemon_files.write_metadata(path, nonce="secret", pid=os.getpid(), command=["daemon"])

    raw = json.loads(daemon_names.metadata_file_path(path).read_text(encoding="utf-8"))
    assert raw["version"] == version.__version__
    assert daemon_files.read_metadata(path).release == version.__version__


def test_metadata_without_a_version_still_reads(tmp_path: Path) -> None:
    """0.14.1 and 0.15.0 wrote protocol 4 metadata with no version field."""
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    metadata_path.write_text(
        json.dumps(
            {
                "command": ["daemon"],
                "nonce": "secret",
                "pid": os.getpid(),
                "protocol": daemon_names.PROTOCOL_VERSION,
                "socket": str(path),
                "source": "test",
            }
        ),
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)

    metadata = daemon_files.read_metadata(path)

    assert metadata.nonce == "secret"
    assert metadata.release is None
