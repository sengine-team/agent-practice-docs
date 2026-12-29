"""Tell whether a recorded embedding daemon still runs, and clear what a dead one left."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_files,
    daemon_names,
    daemon_ownership,
)

PROC_ROOT = Path("/proc")


@dataclass(frozen=True, slots=True)
class _MetadataState:
    metadata: daemon_files.DaemonMetadata | None = None
    removable: bool = False
    unsafe_error: Exception | None = None


def _private_runtime_dir(path: Path) -> bool:
    try:
        st_result = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISDIR(st_result.st_mode)
        and daemon_ownership.is_owned_by_current_user(st_result)
        and not (stat.S_IMODE(st_result.st_mode) & 0o077)
    )


def metadata_for_stale_cleanup(path: Path) -> _MetadataState:
    metadata_path = daemon_names.metadata_file_path(path)
    try:
        st_result = metadata_path.lstat()
    except FileNotFoundError:
        return _MetadataState()
    except OSError:
        return _unsafe_metadata("could not inspect embedding daemon metadata safely", metadata_path)
    problem = _unsafe_kind(metadata_path, st_result)
    if problem is not None:
        return _unsafe_metadata(problem, metadata_path)
    if stat.S_ISLNK(st_result.st_mode):
        return _MetadataState(removable=True)
    return _MetadataState(metadata=_complete_metadata(path), removable=True)


def _unsafe_kind(metadata_path: Path, st_result: os.stat_result) -> str | None:
    """Say why this metadata file may not be read or removed, or return ``None``."""
    if not daemon_ownership.is_owned_by_current_user(st_result):
        return "embedding daemon metadata is not owned by this user"
    if stat.S_ISLNK(st_result.st_mode):
        if not _private_runtime_dir(metadata_path.parent):
            return "embedding daemon metadata symlink is not in a private runtime directory"
    elif not stat.S_ISREG(st_result.st_mode):
        return "embedding daemon metadata is not a regular file"
    return None


def _unsafe_metadata(problem: str, metadata_path: Path) -> _MetadataState:
    return _MetadataState(unsafe_error=PermissionError(f"{problem}: {metadata_path}"))


def _complete_metadata(path: Path) -> daemon_files.DaemonMetadata | None:
    """Return the metadata when it can be read and names a daemon process, else ``None``."""
    try:
        metadata = daemon_files.read_metadata(path)
    except (PermissionError, ValueError, TypeError):
        return None
    if metadata.nonce is None or metadata.pid is None or metadata.command is None:
        return None
    return metadata


def unlink_removable_metadata(path: Path) -> None:
    metadata_path = daemon_names.metadata_file_path(path)
    try:
        st_result = metadata_path.lstat()
    except FileNotFoundError:
        return
    if not daemon_ownership.is_owned_by_current_user(st_result):
        raise PermissionError(
            f"embedding daemon metadata is not owned by this user: {metadata_path}"
        )
    if not (stat.S_ISREG(st_result.st_mode) or stat.S_ISLNK(st_result.st_mode)):
        raise PermissionError(f"embedding daemon metadata is not safely removable: {metadata_path}")
    metadata_path.unlink()


def pid_is_alive(pid: int) -> bool:
    if pid <= 0 or not hasattr(os, "kill"):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def proc_available() -> bool:
    """Whether ``/proc/<pid>/cmdline`` can be read on this system (Linux procfs)."""
    own_cmdline = PROC_ROOT / "self" / "cmdline"
    return own_cmdline.exists()


def process_command(pid: int) -> list[str] | None:
    cmdline_path = PROC_ROOT / str(pid) / "cmdline"
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return None
    parts = [part.decode("utf-8", "surrogateescape") for part in filter(None, raw.split(b"\0"))]
    return parts or None


def recorded_daemon_is_alive(metadata: daemon_files.DaemonMetadata) -> bool:
    if metadata.nonce is None or metadata.pid is None or metadata.command is None:
        return False
    return pid_is_alive(metadata.pid) and process_command(metadata.pid) == metadata.command


def remove_stale_socket_or_raise(path: Path) -> None:
    st_result = daemon_ownership.lstat(path)
    if st_result is None:
        return
    if stat.S_ISLNK(st_result.st_mode):
        raise PermissionError(f"embedding daemon socket path is a symlink: {path}")
    if not stat.S_ISSOCK(st_result.st_mode):
        raise RuntimeError(f"embedding daemon socket path exists but is not a socket: {path}")
    if not daemon_ownership.is_owned_by_current_user(st_result):
        raise PermissionError(f"embedding daemon socket is not owned by this user: {path}")
    if daemon_connect.can_connect(path):
        raise RuntimeError(f"embedding daemon socket is already in use: {path}")
    metadata_state = metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is unconnectable but recorded daemon pid is still alive: {metadata.pid}"
        )
    path.unlink()
    if metadata_state.removable:
        unlink_removable_metadata(path)
