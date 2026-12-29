"""Write, read and check the metadata file that records a running embedding daemon."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core import version
from agent_practice_docs.core.type_defs import is_list
from agent_practice_docs.semantic import daemon_framing, daemon_names, daemon_ownership

if TYPE_CHECKING:
    from pathlib import Path

MAX_METADATA_BYTES = 16_384
# What ``read_metadata`` raises: an unsafe or unreadable file, or content that is not metadata.
METADATA_ERRORS = (OSError, ValueError, TypeError)


@dataclass(frozen=True, slots=True)
class DaemonMetadata:
    nonce: str | None = None
    pid: int | None = None
    command: list[str] | None = None
    socket_path: str | None = None
    source: str | None = None
    # The release of the client that started the daemon, stored on disk as "version";
    # ``None`` from 0.15.0 or older.
    release: str | None = None


def _open_metadata_fd(path: Path) -> int:
    try:
        return os.open(path, os.O_RDONLY | daemon_ownership.SAFE_OPEN_FLAGS)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise PermissionError(f"could not open embedding daemon metadata safely: {path}") from exc


def _validate_metadata_fd(fd: int, metadata_path: Path) -> os.stat_result:
    st_result = os.fstat(fd)
    if not stat.S_ISREG(st_result.st_mode):
        raise PermissionError(f"embedding daemon metadata is not a regular file: {metadata_path}")
    if not daemon_ownership.is_owned_by_current_user(st_result):
        raise PermissionError(
            f"embedding daemon metadata is not owned by this user: {metadata_path}"
        )
    return st_result


def _parse_metadata_payload(raw_bytes: bytes, metadata_path: Path) -> DaemonMetadata:
    metadata = daemon_framing.json_object(json.loads(raw_bytes.decode("utf-8")))
    if metadata.get("protocol") != daemon_names.PROTOCOL_VERSION:
        raise ValueError(f"embedding daemon metadata protocol mismatch: {metadata_path}")
    nonce = metadata.get("nonce")
    pid = metadata.get("pid")
    raw_command = metadata.get("command")
    command: list[str] | None = None
    if is_list(raw_command) and all(isinstance(item, str) for item in raw_command):
        command = cast("list[str]", raw_command)
    return DaemonMetadata(
        nonce=nonce if isinstance(nonce, str) and nonce else None,
        pid=pid if isinstance(pid, int) and pid > 0 else None,
        command=command or None,
        socket_path=_nonempty_text(metadata.get("socket")),
        source=_nonempty_text(metadata.get("source")),
        release=_nonempty_text(metadata.get("version")),
    )


def write_metadata(
    path: Path,
    *,
    nonce: str,
    pid: int | None,
    command: list[str] | None = None,
) -> None:
    metadata_path = daemon_names.metadata_file_path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | daemon_ownership.SAFE_OPEN_FLAGS
    fd = os.open(metadata_path, flags, 0o600)
    try:
        st_result = _validate_metadata_fd(fd, metadata_path)
        if stat.S_IMODE(st_result.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        payload = {
            "command": command,
            "nonce": nonce,
            "pid": pid,
            "protocol": daemon_names.PROTOCOL_VERSION,
            "socket": str(path),
            "source": str(daemon_names.daemon_module_path()),
            "version": version.__version__,
        }
        os.write(fd, json.dumps(payload, sort_keys=True).encode("utf-8"))
        os.write(fd, b"\n")
    finally:
        os.close(fd)


def read_metadata(path: Path) -> DaemonMetadata:
    metadata_path = daemon_names.metadata_file_path(path)
    try:
        fd = _open_metadata_fd(metadata_path)
    except FileNotFoundError:
        return DaemonMetadata()
    try:
        st_result = _validate_metadata_fd(fd, metadata_path)
        if stat.S_IMODE(st_result.st_mode) & 0o077:
            raise PermissionError(f"embedding daemon metadata is not private: {metadata_path}")
        if st_result.st_size > MAX_METADATA_BYTES:
            raise ValueError(f"embedding daemon metadata is too large: {metadata_path}")
        raw_bytes = os.read(fd, MAX_METADATA_BYTES + 1)
        if len(raw_bytes) > MAX_METADATA_BYTES:
            raise ValueError(f"embedding daemon metadata is too large: {metadata_path}")
        return _parse_metadata_payload(raw_bytes, metadata_path)
    finally:
        os.close(fd)


def _nonempty_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
