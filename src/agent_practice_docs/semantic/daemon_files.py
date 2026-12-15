"""Names and files shared by the embedding daemon server and its clients.

Holds the wire-protocol constants, socket and metadata file paths, runtime-directory safety
checks, and the small process probes that both sides need.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import socket
import stat
import struct
import sys
import time
from pathlib import Path
from typing import BinaryIO, cast

from agent_practice_docs.core import search_budget, version
from agent_practice_docs.semantic.provider import (
    PRODUCTION_DIM,
    PRODUCTION_MODEL_ID,
    PRODUCTION_PINNED_REVISION,
    DaemonConfiguration,
    ModelIdentity,
)
from agent_practice_docs.semantic.settings import load_search_settings, load_semantic_settings

type JsonObject = dict[str, object]

# Server-side budget for one embed op to (a) acquire the model lock and (b) see the loader reach
# a terminal state, split across both waits. Bounds the connection well inside a client's
# request timeout so a client that gives up sees an honest busy reply instead of a live socket
# that never answers. Clients also read it as the default busy-retry hint.
SERVER_BUSY_WAIT_SEC = 2.0
# Bumped to "3" for the side-effect-free wire contract: ``status`` became a pure read (it no
# longer loads the model) and the new ``ensure`` op is the sole loader kick. A pre-bump ("2")
# client polled ``status`` expecting it to start the load, so the two must not rendezvous — the
# digest partition leaves a stale-protocol daemon to idle-exit rather than serving a client that
# would never see the model load. (The "2" bump was the socket-identity digest change: normalized
# device policy + the AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID pin.)
# Bumped to "4" for the busy-reply wire contract: a slow-loading embed op now answers within
# SERVER_BUSY_WAIT_SEC with an honest ``{"ok": False, "busy": True, ...}`` envelope instead of
# holding the connection open for up to EMBED_LOADER_WAIT_SEC, and ``request_once`` returns a
# small result object instead of collapsing every non-ok reply to bare ``None``. A pre-bump ("3")
# client cannot parse a busy envelope and would misread it as an empty response, so the two must
# not rendezvous — the digest partition leaves a stale-protocol daemon to idle-exit rather than
# serving a client that would never understand a busy reply.
PROTOCOL_VERSION = "4"
DEFAULT_IDLE_TTL_SEC = 300.0
MAX_REQUEST_BYTES = 1_048_576
MAX_RESPONSE_BYTES = 67_108_864
MAX_METADATA_BYTES = 16_384
MAX_HTTP_HEADER_BYTES = 16_384
PROC_ROOT = Path("/proc")


def production_identity() -> ModelIdentity:
    """Describe the unchanged sentence-transformers provider behind protocol 4."""
    return ModelIdentity(
        model_id=PRODUCTION_MODEL_ID,
        revision=PRODUCTION_PINNED_REVISION or "latest",
        artifact_sha256=None,
        artifact_format="sentence-transformers",
        dimensions=PRODUCTION_DIM,
        preprocessing="normalize_embeddings=true",
    )


def _production_command(socket_target: Path, idle_ttl_sec: float, nonce: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "agent_practice_docs.semantic.daemon",
        "serve",
        "--socket",
        str(socket_target),
        "--idle-ttl-sec",
        str(idle_ttl_sec),
        "--nonce",
        nonce,
    ]


def default_configuration() -> DaemonConfiguration:
    """Return the legacy protocol-4 configuration without changing its socket identity."""
    device_component = "pinned" if _socket_id_pinned() else device_policy()
    return DaemonConfiguration(
        identity=production_identity(),
        protocol_version=PROTOCOL_VERSION,
        socket_partition=_socket_identity(),
        device_component=device_component,
        command_builder=_production_command,
    )


def socket_path_for_configuration(configuration: DaemonConfiguration) -> Path:
    """Resolve a configuration without changing legacy zero-argument socket callers."""
    if configuration == default_configuration():
        return socket_path()
    return socket_path(configuration)


def device_policy() -> str:
    """Requested device policy (auto|cuda|cpu) from the settings — torch-free, safe when cold."""
    return load_semantic_settings().device.value


def semantic_error_path(path: Path | None = None) -> Path:
    target = path or socket_path()
    return target.with_name(f"{target.name}.semantic-error")


def status_file_path(
    path: Path | None = None, *, configuration: DaemonConfiguration | None = None
) -> Path:
    """Sibling of the socket, like ``.meta`` / ``.semantic-error`` (cf. ``semantic_error_path``)."""
    target = path or (
        socket_path() if configuration is None else socket_path_for_configuration(configuration)
    )
    return target.with_name(f"{target.name}.status.json")


def read_semantic_error(path: Path | None = None) -> str | None:
    """Read the daemon's persisted last semantic error without importing torch or spawning.

    Returns None when semantic is explicitly disabled, when no error has been recorded,
    or when the marker is STALE. A marker older than the daemon idle-TTL is stale: the
    daemon that wrote it has since exited (it lives at most one idle-TTL without use) and
    a later lexical-only reindex never refreshes it, so it must self-heal rather than keep
    surfacing a transient error through ``status``.
    """
    # The tolerant loader: ``status`` reads this marker and must survive an invalid file.
    if load_search_settings().mode.value == "lexical":
        return None
    try:
        marker = semantic_error_path(path)
    except OSError:
        return None
    try:
        marker_stat = marker.stat()
    except OSError:
        return None
    if time.time() - marker_stat.st_mtime > idle_ttl_sec():
        return None  # stale: predates the writing daemon's lifetime
    try:
        data = marker.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    data = data.strip()
    return data or None


def socket_path(
    configuration: DaemonConfiguration | None = None, *, create_dir: bool = True
) -> Path:
    """Return the socket for *configuration*.

    ``create_dir=False`` computes the path without creating or chmodding the socket directory,
    for read-only callers such as ``config show``.

    An explicit ``endpoint`` setting names the default configuration's socket exactly. Otherwise
    the name is one digest per machine, so every compatible install computes the same socket.
    """
    default = default_configuration()
    active_configuration = configuration or default
    endpoint = load_semantic_settings().endpoint.value
    if endpoint is not None and active_configuration == default:
        return endpoint
    parent = prepare_runtime_dir(socket_dir_location()) if create_dir else socket_dir_location()
    # A pinned SOCKET_ID subsumes the device policy: every container with the same token
    # rendezvous on one daemon regardless of requested device (the daemon serves whatever device it loaded; a client whose policy
    # differs is warned, not split onto a separate socket). Model/revision/dim still partition,
    # since those change the vectors themselves.
    key = "|".join(
        [
            str(_uid()),
            active_configuration.device_component,
            active_configuration.identity.model_id,
            active_configuration.identity.revision,
            str(active_configuration.identity.dimensions),
            active_configuration.protocol_version,
            active_configuration.socket_partition,
        ]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return parent / f"embed-{digest}.sock"


_SOCKET_ID_VARIABLE = "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID"


def _socket_id_pinned() -> bool:
    return _SOCKET_ID_VARIABLE in load_semantic_settings().endpoint_variables


def _socket_identity() -> str:
    """The token component of the socket digest.

    ``machine`` when no token is set, so every compatible install on the machine computes the
    same socket. ``AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID`` adds its token to partition the
    rendezvous; every sharer sets the SAME value and the same uid.
    """
    if not _socket_id_pinned():
        return "machine"
    return f"id:{os.environ.get(_SOCKET_ID_VARIABLE, '').strip()}"


def socket_dir_location() -> Path:
    """Return the socket directory path without creating or checking it."""
    configured = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return Path(runtime_dir).expanduser() / "agent-practice-docs"
    return Path("/tmp") / f"agent-practice-docs-{_uid()}"


def _uid() -> int:
    if hasattr(os, "getuid"):
        return os.getuid()
    return 0


def _default_idle_ttl_sec() -> float:
    # With a machine settings file in effect the daemon process stays up and only the model
    # unloads (``unload_after``). Without one, today's default applies.
    return float("inf") if load_semantic_settings().file is not None else DEFAULT_IDLE_TTL_SEC


def idle_ttl_sec() -> float:
    """Daemon process idle TTL: an explicit variable wins; settings are read only otherwise."""
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC")
    if raw is None:
        return _default_idle_ttl_sec()
    try:
        value = float(raw)
    except ValueError:
        return _default_idle_ttl_sec()
    # A negative TTL means "never exit": the daemon stays alive as a stable rendezvous
    # while the model unloads on its own timer (``unload_after`` or
    # AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC). Represent
    # it as +inf so the daemon never idles out (serve's idle check) AND a semantic-error
    # marker written by a never-exit daemon is never judged stale (read_semantic_error).
    # Clamping to 0.0 instead, the old behavior, made -1 mean "exit immediately", the
    # exact opposite of the documented owner recipe.
    if value < 0:
        return float("inf")
    return max(0.0, value)


def metadata_file_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.meta")


class DaemonMetadata:
    def __init__(
        self,
        *,
        nonce: str | None,
        pid: int | None,
        command: list[str] | None,
        socket_path: str | None,
        source: str | None,
        release: str | None = None,
    ) -> None:
        self.nonce = nonce
        self.pid = pid
        self.command = command
        self.socket_path = socket_path
        self.source = source
        # The release of the client that started the daemon, stored on disk as "version";
        # ``None`` from 0.15.0 or older.
        self.release = release


class _MetadataState:
    def __init__(
        self,
        *,
        metadata: DaemonMetadata | None = None,
        removable: bool = False,
        unsafe_error: Exception | None = None,
    ) -> None:
        self.metadata = metadata
        self.removable = removable
        self.unsafe_error = unsafe_error


def lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _is_owned_by_current_user(st_result: os.stat_result) -> bool:
    if not hasattr(os, "getuid"):
        return True
    return st_result.st_uid == _uid()


def prepare_runtime_dir(path: Path) -> Path:
    st_result = lstat(path)
    if st_result is None:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        st_result = path.lstat()
    if stat.S_ISLNK(st_result.st_mode) or not stat.S_ISDIR(st_result.st_mode):
        raise PermissionError(f"embedding daemon runtime path is not a directory: {path}")
    if not _is_owned_by_current_user(st_result):
        raise PermissionError(
            f"embedding daemon runtime directory is not owned by this user: {path}"
        )
    mode = stat.S_IMODE(st_result.st_mode)
    if mode & 0o077:
        path.chmod(0o700)
    return path


def open_private_lock(path: Path) -> BinaryIO:
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise PermissionError(f"could not open embedding daemon lock safely: {path}") from exc
    try:
        st_result = os.fstat(fd)
        if not stat.S_ISREG(st_result.st_mode):
            raise PermissionError(f"embedding daemon lock is not a regular file: {path}")
        if not _is_owned_by_current_user(st_result):
            raise PermissionError(f"embedding daemon lock is not owned by this user: {path}")
        if stat.S_IMODE(st_result.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return cast("BinaryIO", os.fdopen(fd, "r+b"))
    except Exception:
        os.close(fd)
        raise


def _open_metadata_fd(path: Path) -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        return os.open(path, flags)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise PermissionError(f"could not open embedding daemon metadata safely: {path}") from exc


def _validate_metadata_fd(fd: int, metadata_path: Path) -> os.stat_result:
    st_result = os.fstat(fd)
    if not stat.S_ISREG(st_result.st_mode):
        raise PermissionError(f"embedding daemon metadata is not a regular file: {metadata_path}")
    if not _is_owned_by_current_user(st_result):
        raise PermissionError(
            f"embedding daemon metadata is not owned by this user: {metadata_path}"
        )
    return st_result


def _parse_metadata_payload(raw_bytes: bytes, metadata_path: Path) -> DaemonMetadata:
    raw = json.loads(raw_bytes.decode("utf-8"))
    metadata = json_object(raw)
    if metadata.get("protocol") != PROTOCOL_VERSION:
        raise ValueError(f"embedding daemon metadata protocol mismatch: {metadata_path}")
    nonce = metadata.get("nonce")
    pid = metadata.get("pid")
    raw_command = metadata.get("command")
    command: list[str] | None = None
    if isinstance(raw_command, list):
        command_items = cast("list[object]", raw_command)
        if all(isinstance(item, str) for item in command_items):
            command = cast("list[str]", command_items)
    return DaemonMetadata(
        nonce=nonce if isinstance(nonce, str) and nonce else None,
        pid=pid if isinstance(pid, int) and pid > 0 else None,
        command=command if command else None,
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
    metadata_path = metadata_file_path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(metadata_path, flags, 0o600)
    try:
        st_result = _validate_metadata_fd(fd, metadata_path)
        if stat.S_IMODE(st_result.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        payload = {
            "command": command,
            "nonce": nonce,
            "pid": pid,
            "protocol": PROTOCOL_VERSION,
            "socket": str(path),
            "source": str(daemon_module_path()),
            "version": version.__version__,
        }
        os.write(fd, json.dumps(payload, sort_keys=True).encode("utf-8"))
        os.write(fd, b"\n")
    finally:
        os.close(fd)


def read_metadata(path: Path) -> DaemonMetadata:
    metadata_path = metadata_file_path(path)
    try:
        fd = _open_metadata_fd(metadata_path)
    except FileNotFoundError:
        return DaemonMetadata(
            nonce=None,
            pid=None,
            command=None,
            socket_path=None,
            source=None,
        )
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


def _private_runtime_dir(path: Path) -> bool:
    try:
        st_result = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISDIR(st_result.st_mode)
        and _is_owned_by_current_user(st_result)
        and not (stat.S_IMODE(st_result.st_mode) & 0o077)
    )


def metadata_for_stale_cleanup(path: Path) -> _MetadataState:
    metadata_path = metadata_file_path(path)
    try:
        st_result = metadata_path.lstat()
    except FileNotFoundError:
        return _MetadataState()
    except OSError:
        return _MetadataState(
            unsafe_error=PermissionError(
                f"could not inspect embedding daemon metadata safely: {metadata_path}"
            )
        )
    if not _is_owned_by_current_user(st_result):
        return _MetadataState(
            unsafe_error=PermissionError(
                f"embedding daemon metadata is not owned by this user: {metadata_path}"
            )
        )
    if stat.S_ISLNK(st_result.st_mode):
        if _private_runtime_dir(metadata_path.parent):
            return _MetadataState(removable=True)
        return _MetadataState(
            unsafe_error=PermissionError(
                f"embedding daemon metadata symlink is not in a private runtime directory: {metadata_path}"
            )
        )
    if not stat.S_ISREG(st_result.st_mode):
        return _MetadataState(
            unsafe_error=PermissionError(
                f"embedding daemon metadata is not a regular file: {metadata_path}"
            )
        )
    try:
        metadata = read_metadata(path)
    except (
        PermissionError,
        ValueError,
        json.JSONDecodeError,
        TypeError,
        UnicodeDecodeError,
    ):
        return _MetadataState(removable=True)
    if metadata.nonce is None or metadata.pid is None or metadata.command is None:
        return _MetadataState(removable=True)
    return _MetadataState(metadata=metadata, removable=True)


def unlink_removable_metadata(path: Path) -> None:
    metadata_path = metadata_file_path(path)
    try:
        st_result = metadata_path.lstat()
    except FileNotFoundError:
        return
    if not _is_owned_by_current_user(st_result):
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


def daemon_ipc_supported() -> bool:
    """Whether this platform can run the shared daemon: Unix sockets, peer credentials, flock.

    macOS has Unix sockets but no ``SO_PEERCRED``, so the daemon cannot verify a peer's uid there.
    """
    if os.name != "posix" or not hasattr(socket, "AF_UNIX"):
        return False
    if not hasattr(socket, "SO_PEERCRED"):
        return False
    return importlib.util.find_spec("fcntl") is not None


def proc_available() -> bool:
    """Whether ``/proc/<pid>/cmdline`` can be read on this system (Linux procfs)."""
    return (PROC_ROOT / "self" / "cmdline").exists()


def process_command(pid: int) -> list[str] | None:
    cmdline_path = PROC_ROOT / str(pid) / "cmdline"
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return None
    parts = [part.decode("utf-8", errors="surrogateescape") for part in raw.split(b"\0") if part]
    return parts or None


def recorded_daemon_is_alive(metadata: DaemonMetadata) -> bool:
    if metadata.nonce is None:
        return False
    if metadata.pid is None or not pid_is_alive(metadata.pid):
        return False
    if metadata.command is None:
        return False
    actual_command = process_command(metadata.pid)
    if actual_command is None:
        return False
    return actual_command == metadata.command


def remove_stale_socket_or_raise(path: Path) -> None:
    st_result = lstat(path)
    if st_result is None:
        return
    if stat.S_ISLNK(st_result.st_mode):
        raise PermissionError(f"embedding daemon socket path is a symlink: {path}")
    if not stat.S_ISSOCK(st_result.st_mode):
        raise RuntimeError(f"embedding daemon socket path exists but is not a socket: {path}")
    if not _is_owned_by_current_user(st_result):
        raise PermissionError(f"embedding daemon socket is not owned by this user: {path}")
    if can_connect(path):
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


def can_connect(path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True) -> bool:
    """Return whether *path* is a same-user socket that accepts a connection.

    With ``tighten_mode`` (the client default) a socket with group or other bits is chmodded to
    ``0o600`` first. Read-only callers pass ``tighten_mode=False``: they probe by connecting and
    leave the mode alone.
    """
    search_budget.check()
    st_result = lstat(path)
    if st_result is None:
        return False
    if stat.S_ISLNK(st_result.st_mode) or not stat.S_ISSOCK(st_result.st_mode):
        return False
    if not _is_owned_by_current_user(st_result):
        return False
    if tighten_mode and stat.S_IMODE(st_result.st_mode) & 0o077:
        try:
            path.chmod(0o600)
        except OSError:
            return False
    if not hasattr(socket, "AF_UNIX"):
        return False
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(search_budget.remaining_timeout(timeout_sec))
        client.connect(str(path))
    except OSError:
        search_budget.check()
        return False
    finally:
        client.close()
    return True


def json_object(value: object) -> JsonObject:
    if not isinstance(value, dict):
        raise TypeError("embedding daemon message must be a JSON object")
    return cast("JsonObject", value)


def daemon_module_path() -> Path:
    """Resolved path of ``daemon.py``, the identity every daemon install is keyed on."""
    return Path(__file__).with_name("daemon.py").resolve()


def read_line_limited(
    conn: socket.socket,
    *,
    max_bytes: int,
    timeout_sec: float,
    discard_after_limit: int = 0,
) -> bytes:
    deadline = time.monotonic() + timeout_sec
    chunks: list[bytes] = []
    total = 0
    oversized = False
    total_limit = max_bytes + discard_after_limit
    while True:
        search_budget.check()
        remaining_timeout = deadline - time.monotonic()
        if remaining_timeout <= 0:
            raise TimeoutError("embedding daemon message read timed out")
        timeout = search_budget.remaining_timeout(remaining_timeout)
        if search_budget.current_budget() is not None:
            timeout = min(timeout, 0.05)
        conn.settimeout(timeout)
        remaining = total_limit - total
        if remaining <= 0:
            raise ValueError("embedding daemon message too large")
        try:
            chunk = conn.recv(min(4096, remaining))
        except TimeoutError:
            search_budget.check()
            if search_budget.current_budget() is not None and time.monotonic() < deadline:
                continue
            raise
        if not chunk:
            if oversized:
                raise ValueError("embedding daemon message too large")
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            oversized = True
            chunks.clear()
        if not oversized:
            chunks.append(chunk)
        if b"\n" in chunk:
            if oversized:
                raise ValueError("embedding daemon message too large")
            line = b"".join(chunks)
            line, _separator, _rest = line.partition(b"\n")
            return line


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
        raw = fh.read(MAX_METADATA_BYTES + 1)
    if len(raw) > MAX_METADATA_BYTES:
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


def _recv_chunk(conn: socket.socket, size: int, *, deadline: float) -> bytes:
    while True:
        search_budget.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("embedding daemon message read timed out")
        timeout = search_budget.remaining_timeout(remaining)
        if search_budget.current_budget() is not None:
            timeout = min(timeout, 0.05)
        conn.settimeout(timeout)
        try:
            return conn.recv(size)
        except TimeoutError:
            search_budget.check()
            if search_budget.current_budget() is not None and time.monotonic() < deadline:
                continue
            raise


def recv_until(
    conn: socket.socket,
    marker: bytes,
    *,
    buf: bytearray,
    max_bytes: int,
    deadline: float,
    require_marker: bool = False,
) -> tuple[bytes, bytes]:
    while marker not in buf:
        if len(buf) > max_bytes:
            raise ValueError("embedding daemon message too large")
        chunk = _recv_chunk(conn, min(4096, max_bytes - len(buf) + len(marker)), deadline=deadline)
        if not chunk:
            if require_marker:
                raise ValueError("embedding daemon message truncated before delimiter")
            return bytes(buf), b""
        buf.extend(chunk)
    head, _sep, tail = bytes(buf).partition(marker)
    if len(head) > max_bytes:
        raise ValueError("embedding daemon message too large")
    return head, tail


def recv_exact(conn: socket.socket, length: int, *, initial: bytes, deadline: float) -> bytes:
    buf = bytearray(initial)
    while len(buf) < length:
        chunk = _recv_chunk(conn, min(4096, length - len(buf)), deadline=deadline)
        if not chunk:
            raise ValueError("embedding daemon HTTP body truncated")
        buf.extend(chunk)
    return bytes(buf[:length])


def parse_http_headers(header_block: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for raw_hdr in header_block.split(b"\r\n"):
        name, sep, val = raw_hdr.decode("iso-8859-1").partition(":")
        if sep:
            headers[name.strip().lower()] = val.strip()
    return headers


def exchange_http_json(
    conn: socket.socket,
    *,
    host: str,
    port: int,
    path: str,
    body: bytes,
    token: str | None,
    deadline: float,
) -> bytes:
    host_hdr = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    auth_hdr = (
        f"Authorization: Bearer {token}\r\n"
        if token and all(0x20 <= ord(ch) < 0x7F for ch in token)
        else ""
    )
    header = (
        f"POST {path} HTTP/1.1\r\nHost: {host_hdr}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n{auth_hdr}Connection: close\r\n\r\n"
    ).encode("ascii")
    conn.sendall(header + body)
    header_block, tail = recv_until(
        conn,
        b"\r\n\r\n",
        buf=bytearray(),
        max_bytes=MAX_HTTP_HEADER_BYTES,
        deadline=deadline,
        require_marker=True,
    )
    headers = parse_http_headers(header_block.partition(b"\r\n")[2])
    if "content-length" in headers:
        length = int(headers["content-length"])
        if not (0 <= length <= MAX_RESPONSE_BYTES):
            raise ValueError("embedding daemon HTTP response too large")
        return recv_exact(conn, length, initial=tail, deadline=deadline)
    return recv_until(
        conn, b"\n", buf=bytearray(tail), max_bytes=MAX_RESPONSE_BYTES, deadline=deadline
    )[0]


def verify_peer_uid(conn: socket.socket) -> None:
    peer_uid = _peer_uid(conn)
    if peer_uid is None:
        raise PermissionError("embedding daemon peer uid could not be verified")
    if peer_uid != _uid():
        raise PermissionError("embedding daemon peer uid mismatch")


def _peer_uid(conn: socket.socket) -> int | None:
    peer_cred = getattr(socket, "SO_PEERCRED", None)
    if not isinstance(peer_cred, int):
        # macOS has AF_UNIX and no SO_PEERCRED. Directory mode is the boundary there.
        # A peer who can connect is this user. verify_peer_uid still rejects an
        # explicit None, which is what a platform with the option returns on failure.
        return _uid()
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, peer_cred, struct.calcsize("3i"))
    except OSError:
        return None
    _pid, uid, _gid = struct.unpack("3i", raw)
    return uid
