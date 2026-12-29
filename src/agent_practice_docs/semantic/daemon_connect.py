"""Listen for, reach and authenticate embedding daemon connections."""

from __future__ import annotations

import hmac
import importlib.util
import os
import socket
import stat
import struct
from typing import TYPE_CHECKING

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic import daemon_files, daemon_ownership

if TYPE_CHECKING:
    from pathlib import Path


def daemon_ipc_supported() -> bool:
    """Whether this platform can run the shared daemon: Unix sockets, peer credentials, flock.

    macOS has Unix sockets but no ``SO_PEERCRED``, so the daemon cannot verify a peer's uid there.
    """
    if os.name != "posix" or not hasattr(socket, "AF_UNIX"):
        return False
    if not hasattr(socket, "SO_PEERCRED"):
        return False
    return importlib.util.find_spec("fcntl") is not None


def can_connect(path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True) -> bool:
    """Return whether *path* is a same-user socket that accepts a connection.

    With ``tighten_mode`` (the client default) a socket with group or other bits is chmodded to
    ``0o600`` first. Read-only callers pass ``tighten_mode=False``: they probe by connecting and
    leave the mode alone.
    """
    search_budget.check()
    st_result = daemon_ownership.lstat(path)
    if (
        st_result is None
        or not stat.S_ISSOCK(st_result.st_mode)
        or not daemon_ownership.is_owned_by_current_user(st_result)
    ):
        return False
    if tighten_mode and stat.S_IMODE(st_result.st_mode) & 0o077:
        try:
            path.chmod(0o600)
        except OSError:
            return False
    return hasattr(socket, "AF_UNIX") and _accepts_connection(path, timeout_sec)


def _accepts_connection(path: Path, timeout_sec: float) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        try:
            client.settimeout(search_budget.remaining_timeout(timeout_sec))
            client.connect(str(path))
        except OSError:
            search_budget.check()
            return False
    return True


def parse_listen_address(raw: str) -> tuple[str, int]:
    text = raw.strip()
    host, sep, port_text = (
        text[1:].partition("]:") if text.startswith("[") else text.rpartition(":")
    )
    if not text.startswith("[") and ":" in host:
        sep = ""
    if not sep or not host:
        raise ValueError(f"invalid --listen address {raw!r}; expected host:port")
    try:
        port = int(port_text)
    except ValueError as exc:
        raise ValueError(f"invalid --listen port in {raw!r}") from exc
    if not (0 <= port <= 65535):
        raise ValueError(f"invalid --listen port {port}; expected 0..65535")
    return host, port


def bind_tcp_socket(host: str, port: int) -> socket.socket:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"could not resolve listen address {host}:{port}")
    family, socktype, proto, _canon, sockaddr = infos[0]
    server = socket.socket(family, socktype, proto)
    try:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(sockaddr)
        server.listen(16)
    except Exception:
        server.close()
        raise
    return server


def read_token_file(path: Path) -> str:
    with path.open("rb") as fh:
        raw = fh.read(daemon_files.MAX_METADATA_BYTES + 1)
    if len(raw) > daemon_files.MAX_METADATA_BYTES:
        raise ValueError(f"embedding daemon token file is too large: {path}")
    token = raw.decode("utf-8").strip()
    if not token or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in token):
        raise ValueError(f"embedding daemon token file is empty or invalid: {path}")
    return token


def verify_token(provided: object, expected: str | None) -> None:
    if expected is None:
        return
    if not isinstance(provided, str) or not hmac.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    ):
        raise PermissionError("invalid embedding daemon nonce")


def can_connect_remote(host: str, port: int, *, timeout_sec: float) -> bool:
    search_budget.check()
    try:
        with socket.create_connection(
            (host, port), timeout=search_budget.remaining_timeout(timeout_sec)
        ):
            return True
    except OSError:
        search_budget.check()
        return False


def verify_peer_uid(conn: socket.socket) -> None:
    peer_uid = _peer_uid(conn)
    if peer_uid is None:
        raise PermissionError("embedding daemon peer uid could not be verified")
    if peer_uid != daemon_ownership.uid():
        raise PermissionError("embedding daemon peer uid mismatch")


def _peer_uid(conn: socket.socket) -> int | None:
    peer_cred = getattr(socket, "SO_PEERCRED", None)
    if not isinstance(peer_cred, int):
        # macOS has AF_UNIX and no SO_PEERCRED. Directory mode is the boundary there.
        # A peer who can connect is this user. verify_peer_uid still rejects an
        # explicit None, which is what a platform with the option returns on failure.
        return daemon_ownership.uid()
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, peer_cred, struct.calcsize("3i"))
    except OSError:
        return None
    _pid, uid, _gid = struct.unpack("3i", raw)
    return uid
