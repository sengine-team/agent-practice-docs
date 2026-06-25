from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import socket
import stat
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import BinaryIO, cast

from docgraph import embed

PROTOCOL_VERSION = "1"
DEFAULT_IDLE_TTL_SEC = 300.0
STARTUP_TIMEOUT_SEC = 30.0
CLIENT_REQUEST_TIMEOUT_SEC = 30.0
SERVER_READ_TIMEOUT_SEC = 5.0
MAX_REQUEST_BYTES = 1_048_576
MAX_RESPONSE_BYTES = 67_108_864
MAX_METADATA_BYTES = 16_384

type JsonObject = dict[str, object]


def socket_path() -> Path:
    parent = _socket_dir()
    key = "|".join(
        [
            str(_uid()),
            os.environ.get("DOCGRAPH_EMBED_DEVICE", "auto"),
            embed.MODEL_ID,
            embed.PINNED_REVISION or "latest",
            str(embed.DIM),
            PROTOCOL_VERSION,
            _install_identity(),
        ]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return parent / f"embed-{digest}.sock"


def ensure_daemon(path: Path | None = None) -> None:
    import fcntl

    target = path or socket_path()
    _prepare_runtime_dir(target.parent)
    if _can_connect(target):
        return

    lock_path = target.with_suffix(".lock")
    with _open_private_lock(lock_path) as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            if _can_connect(target):
                return
            if _lstat(target) is None:
                _remove_stale_metadata_or_raise(target)
            _remove_stale_socket_or_raise(target)
            nonce = secrets.token_urlsafe(32)
            env = dict(os.environ)
            env["DOCGRAPH_EMBED_DAEMON"] = "1"
            env["DOCGRAPH_SEMANTIC_MODE"] = "inproc"
            command = [
                sys.executable,
                "-m",
                "docgraph.embed_daemon",
                "serve",
                "--socket",
                str(target),
                "--idle-ttl-sec",
                str(_idle_ttl_sec()),
                "--nonce",
                nonce,
            ]
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            _write_metadata(
                target,
                nonce=nonce,
                pid=getattr(process, "pid", None),
                command=command,
            )
            _wait_for_socket(target, STARTUP_TIMEOUT_SEC)
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def request(op: str, payload: JsonObject) -> object | None:
    path = socket_path()
    ensure_daemon(path)
    message: JsonObject = {"op": op, **payload}
    try:
        nonce = _read_metadata(path).nonce
    except Exception:
        return None
    try:
        return _request_once(path, message, nonce=nonce)
    except (OSError, ValueError, json.JSONDecodeError):
        if not _can_connect(path):
            try:
                ensure_daemon(path)
                nonce = _read_metadata(path).nonce
                return _request_once(path, message, nonce=nonce)
            except (OSError, ValueError, json.JSONDecodeError):
                return None
        return None


def serve(
    path: Path,
    *,
    idle_ttl_sec: float = DEFAULT_IDLE_TTL_SEC,
    expected_nonce: str | None = None,
) -> int:
    _prepare_runtime_dir(path.parent)
    _remove_stale_socket_or_raise(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    last_used = time.monotonic()
    try:
        old_umask = os.umask(0o177)
        try:
            server.bind(str(path))
        finally:
            os.umask(old_umask)
        os.chmod(path, 0o600)
        server.listen(16)
        while True:
            now = time.monotonic()
            idle_for = now - last_used
            if idle_ttl_sec >= 0 and idle_for >= idle_ttl_sec:
                return 0
            timeout = 0.1
            if idle_ttl_sec >= 0:
                timeout = max(0.001, min(timeout, idle_ttl_sec - idle_for))
            server.settimeout(timeout)
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            with conn:
                try:
                    was_activity = _serve_connection(conn, expected_nonce=expected_nonce)
                except OSError:
                    continue
            if was_activity:
                last_used = time.monotonic()
    finally:
        server.close()
        if path.exists():
            path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the docgraph embedding daemon.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve_parser = subparsers.add_parser("serve")
    serve_parser.add_argument("--socket", type=Path, required=True)
    serve_parser.add_argument("--idle-ttl-sec", type=float, default=DEFAULT_IDLE_TTL_SEC)
    serve_parser.add_argument("--nonce")
    args = parser.parse_args()
    if args.command == "serve":
        return serve(
            cast(Path, args.socket),
            idle_ttl_sec=cast(float, args.idle_ttl_sec),
            expected_nonce=cast(str | None, args.nonce),
        )
    return 2


def _socket_dir() -> Path:
    configured = os.environ.get("DOCGRAPH_EMBED_SOCKET_DIR")
    if configured:
        return _prepare_runtime_dir(Path(configured).expanduser())
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return _prepare_runtime_dir(Path(runtime_dir).expanduser() / "docgraph")
    return _prepare_runtime_dir(Path("/tmp") / f"docgraph-{_uid()}")


def _uid() -> int:
    if hasattr(os, "getuid"):
        return os.getuid()
    return 0


def _idle_ttl_sec() -> float:
    raw = os.environ.get("DOCGRAPH_EMBED_IDLE_TTL_SEC")
    if raw is None:
        return DEFAULT_IDLE_TTL_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_IDLE_TTL_SEC


def _install_identity() -> str:
    source = Path(__file__).resolve()
    executable = Path(sys.executable).resolve()
    return f"{source}:{executable}"


def _metadata_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.meta")


class _DaemonMetadata:
    def __init__(
        self,
        *,
        nonce: str | None,
        pid: int | None,
        command: list[str] | None,
    ) -> None:
        self.nonce = nonce
        self.pid = pid
        self.command = command


class _MetadataState:
    def __init__(
        self,
        *,
        metadata: _DaemonMetadata | None = None,
        removable: bool = False,
        unsafe_error: Exception | None = None,
    ) -> None:
        self.metadata = metadata
        self.removable = removable
        self.unsafe_error = unsafe_error


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _is_owned_by_current_user(st_result: os.stat_result) -> bool:
    if not hasattr(os, "getuid"):
        return True
    return st_result.st_uid == _uid()


def _prepare_runtime_dir(path: Path) -> Path:
    st_result = _lstat(path)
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
        os.chmod(path, 0o700)
    return path


def _open_private_lock(path: Path) -> BinaryIO:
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
        return cast(BinaryIO, os.fdopen(fd, "r+b"))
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


def _write_metadata(
    path: Path,
    *,
    nonce: str,
    pid: int | None,
    command: list[str] | None = None,
) -> None:
    metadata_path = _metadata_path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(metadata_path, flags, 0o600)
    try:
        st_result = os.fstat(fd)
        if not stat.S_ISREG(st_result.st_mode):
            raise PermissionError(
                f"embedding daemon metadata is not a regular file: {metadata_path}"
            )
        if not _is_owned_by_current_user(st_result):
            raise PermissionError(
                f"embedding daemon metadata is not owned by this user: {metadata_path}"
            )
        if stat.S_IMODE(st_result.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        payload = {
            "command": command,
            "nonce": nonce,
            "pid": pid,
            "protocol": PROTOCOL_VERSION,
            "socket": str(path),
            "source": str(Path(__file__).resolve()),
        }
        os.write(fd, json.dumps(payload, sort_keys=True).encode("utf-8"))
        os.write(fd, b"\n")
    finally:
        os.close(fd)


def _read_metadata(path: Path) -> _DaemonMetadata:
    metadata_path = _metadata_path(path)
    try:
        fd = _open_metadata_fd(metadata_path)
    except FileNotFoundError:
        return _DaemonMetadata(nonce=None, pid=None, command=None)
    try:
        st_result = os.fstat(fd)
        if not stat.S_ISREG(st_result.st_mode):
            raise PermissionError(
                f"embedding daemon metadata is not a regular file: {metadata_path}"
            )
        if not _is_owned_by_current_user(st_result):
            raise PermissionError(
                f"embedding daemon metadata is not owned by this user: {metadata_path}"
            )
        if stat.S_IMODE(st_result.st_mode) & 0o077:
            raise PermissionError(f"embedding daemon metadata is not private: {metadata_path}")
        if st_result.st_size > MAX_METADATA_BYTES:
            raise ValueError(f"embedding daemon metadata is too large: {metadata_path}")
        raw_bytes = os.read(fd, MAX_METADATA_BYTES + 1)
        if len(raw_bytes) > MAX_METADATA_BYTES:
            raise ValueError(f"embedding daemon metadata is too large: {metadata_path}")
        raw = json.loads(raw_bytes.decode("utf-8"))
        metadata = _json_object(raw)
        if metadata.get("protocol") != PROTOCOL_VERSION:
            raise ValueError(f"embedding daemon metadata protocol mismatch: {metadata_path}")
        nonce = metadata.get("nonce")
        pid = metadata.get("pid")
        raw_command = metadata.get("command")
        command: list[str] | None = None
        if isinstance(raw_command, list):
            command_items = cast(list[object], raw_command)
            if all(isinstance(item, str) for item in command_items):
                command = cast(list[str], command_items)
        return _DaemonMetadata(
            nonce=nonce if isinstance(nonce, str) and nonce else None,
            pid=pid if isinstance(pid, int) and pid > 0 else None,
            command=command if command else None,
        )
    finally:
        os.close(fd)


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


def _metadata_for_stale_cleanup(path: Path) -> _MetadataState:
    metadata_path = _metadata_path(path)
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
        metadata = _read_metadata(path)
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


def _unlink_removable_metadata(path: Path) -> None:
    metadata_path = _metadata_path(path)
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


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0 or not hasattr(os, "kill"):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _process_command(pid: int) -> list[str] | None:
    cmdline_path = Path("/proc") / str(pid) / "cmdline"
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return None
    parts = [part.decode("utf-8", errors="surrogateescape") for part in raw.split(b"\0") if part]
    return parts or None


def _recorded_daemon_is_alive(metadata: _DaemonMetadata) -> bool:
    if metadata.nonce is None:
        return False
    if metadata.pid is None or not _pid_is_alive(metadata.pid):
        return False
    if metadata.command is None:
        return False
    actual_command = _process_command(metadata.pid)
    if actual_command is None:
        return False
    return actual_command == metadata.command


def _remove_stale_metadata_or_raise(path: Path) -> None:
    metadata_state = _metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and _recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is missing but recorded daemon pid is still alive: {metadata.pid}"
        )
    if metadata_state.removable:
        _unlink_removable_metadata(path)


def _remove_stale_socket_or_raise(path: Path) -> None:
    st_result = _lstat(path)
    if st_result is None:
        return
    if stat.S_ISLNK(st_result.st_mode):
        raise PermissionError(f"embedding daemon socket path is a symlink: {path}")
    if not stat.S_ISSOCK(st_result.st_mode):
        raise RuntimeError(f"embedding daemon socket path exists but is not a socket: {path}")
    if not _is_owned_by_current_user(st_result):
        raise PermissionError(f"embedding daemon socket is not owned by this user: {path}")
    if _can_connect(path):
        raise RuntimeError(f"embedding daemon socket is already in use: {path}")
    metadata_state = _metadata_for_stale_cleanup(path)
    if metadata_state.unsafe_error is not None:
        raise metadata_state.unsafe_error
    metadata = metadata_state.metadata
    if metadata is not None and _recorded_daemon_is_alive(metadata):
        raise RuntimeError(
            f"embedding daemon socket is unconnectable but recorded daemon pid is still alive: {metadata.pid}"
        )
    path.unlink()
    if metadata_state.removable:
        _unlink_removable_metadata(path)


def _can_connect(path: Path, *, timeout_sec: float = 0.05) -> bool:
    st_result = _lstat(path)
    if st_result is None:
        return False
    if stat.S_ISLNK(st_result.st_mode) or not stat.S_ISSOCK(st_result.st_mode):
        return False
    if not _is_owned_by_current_user(st_result):
        return False
    if stat.S_IMODE(st_result.st_mode) & 0o077:
        try:
            os.chmod(path, 0o600)
        except OSError:
            return False
    if not hasattr(socket, "AF_UNIX"):
        return False
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout_sec)
    try:
        client.connect(str(path))
    except OSError:
        return False
    finally:
        client.close()
    return True


def _wait_for_socket(path: Path, timeout_sec: float) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _can_connect(path):
            return
        time.sleep(0.05)
    raise RuntimeError(f"embedding daemon did not start: {path}")


def _request_once(
    path: Path,
    message: JsonObject,
    *,
    nonce: str | None = None,
    timeout_sec: float = CLIENT_REQUEST_TIMEOUT_SEC,
) -> object | None:
    outbound = dict(message)
    if nonce is not None:
        outbound["nonce"] = nonce
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout_sec)
    try:
        client.connect(str(path))
        _verify_peer_uid(client)
        client.sendall(json.dumps(outbound).encode("utf-8") + b"\n")
        line = _read_line_limited(
            client,
            max_bytes=MAX_RESPONSE_BYTES,
            timeout_sec=timeout_sec,
        )
    finally:
        client.close()
    if not line:
        return None
    raw_response: object = json.loads(line.decode("utf-8"))
    response = _json_object(raw_response)
    if response.get("ok") is True:
        return response.get("result")
    return None


def _serve_connection(conn: socket.socket, *, expected_nonce: str | None = None) -> bool:
    try:
        _verify_peer_uid(conn)
        line = _read_line_limited(
            conn,
            max_bytes=MAX_REQUEST_BYTES,
            timeout_sec=SERVER_READ_TIMEOUT_SEC,
        )
    except TimeoutError:
        return False
    except Exception as exc:
        error_response: JsonObject = {"ok": False, "error": str(exc)}
        _send_response(conn, error_response)
        return False
    if not line:
        return False
    response: JsonObject
    try:
        raw_request: object = json.loads(line.decode("utf-8"))
        request = _json_object(raw_request)
        if expected_nonce is not None and request.get("nonce") != expected_nonce:
            raise PermissionError("invalid embedding daemon nonce")
        response = _handle_request(request)
    except Exception as exc:
        response = {"ok": False, "error": str(exc)}
    _send_response(conn, response)
    return True


def _send_response(conn: socket.socket, response: JsonObject) -> None:
    try:
        conn.sendall(json.dumps(response).encode("utf-8") + b"\n")
    except OSError:
        return


def _read_line_limited(
    conn: socket.socket,
    *,
    max_bytes: int,
    timeout_sec: float,
) -> bytes:
    deadline = time.monotonic() + timeout_sec
    chunks: list[bytes] = []
    total = 0
    while True:
        remaining_timeout = deadline - time.monotonic()
        if remaining_timeout <= 0:
            raise TimeoutError("embedding daemon message read timed out")
        conn.settimeout(remaining_timeout)
        remaining = max_bytes + 1 - total
        if remaining <= 0:
            raise ValueError("embedding daemon message too large")
        chunk = conn.recv(min(4096, remaining))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("embedding daemon message too large")
        if b"\n" in chunk:
            line = b"".join(chunks)
            line, _separator, _rest = line.partition(b"\n")
            return line


def _verify_peer_uid(conn: socket.socket) -> None:
    peer_uid = _peer_uid(conn)
    if peer_uid is None:
        raise PermissionError("embedding daemon peer uid could not be verified")
    if peer_uid != _uid():
        raise PermissionError("embedding daemon peer uid mismatch")


def _peer_uid(conn: socket.socket) -> int | None:
    if not hasattr(socket, "SO_PEERCRED"):
        return None
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except OSError:
        return None
    _pid, uid, _gid = struct.unpack("3i", raw)
    return uid


def _handle_request(message: JsonObject) -> JsonObject:
    op = message.get("op")
    if op == "status":
        available = embed.is_available(load=True)
        return {
            "ok": True,
            "result": {
                "available": available,
                "model_revision": embed.model_revision(),
                "device": embed.model_device() if available else None,
            },
        }
    if op == "embed_query":
        text = message.get("text")
        if not isinstance(text, str):
            raise TypeError("embed_query text must be a string")
        result = embed.embed_query(text)
        return {"ok": result is not None, "result": result}
    if op == "embed_documents":
        raw_texts = message.get("texts")
        if not isinstance(raw_texts, list):
            raise TypeError("embed_documents texts must be a string list")
        texts: list[str] = []
        for item in cast(list[object], raw_texts):
            if not isinstance(item, str):
                raise TypeError("embed_documents texts must be a string list")
            texts.append(item)
        result = embed.embed_documents(texts)
        return {"ok": result is not None, "result": result}
    raise ValueError(f"unknown embedding daemon operation: {op!r}")


def _json_object(value: object) -> JsonObject:
    if not isinstance(value, dict):
        raise TypeError("embedding daemon message must be a JSON object")
    return cast(JsonObject, value)


if __name__ == "__main__":
    raise SystemExit(main())
