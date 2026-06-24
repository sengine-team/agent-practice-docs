from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import cast

from docgraph import embed

PROTOCOL_VERSION = "1"
DEFAULT_IDLE_TTL_SEC = 300.0
STARTUP_TIMEOUT_SEC = 30.0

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
        ]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return parent / f"embed-{digest}.sock"


def ensure_daemon(path: Path | None = None) -> None:
    target = path or socket_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    if _can_connect(target):
        return

    lock_path = target.with_suffix(".lock")
    with lock_path.open("a+b") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            if _can_connect(target):
                return
            if target.exists():
                target.unlink()
            env = dict(os.environ)
            env["DOCGRAPH_EMBED_DAEMON"] = "1"
            env["DOCGRAPH_SEMANTIC_MODE"] = "inproc"
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "docgraph.embed_daemon",
                    "serve",
                    "--socket",
                    str(target),
                    "--idle-ttl-sec",
                    str(_idle_ttl_sec()),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
            )
            _wait_for_socket(target, STARTUP_TIMEOUT_SEC)
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def request(op: str, payload: JsonObject) -> object | None:
    path = socket_path()
    ensure_daemon(path)
    message: JsonObject = {"op": op, **payload}
    try:
        return _request_once(path, message)
    except OSError:
        if path.exists():
            path.unlink()
        ensure_daemon(path)
        return _request_once(path, message)


def serve(path: Path, *, idle_ttl_sec: float = DEFAULT_IDLE_TTL_SEC) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    last_used = time.monotonic()
    try:
        server.bind(str(path))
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
                    _serve_connection(conn)
                except OSError:
                    continue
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
    args = parser.parse_args()
    if args.command == "serve":
        return serve(cast(Path, args.socket), idle_ttl_sec=cast(float, args.idle_ttl_sec))
    return 2


def _socket_dir() -> Path:
    configured = os.environ.get("DOCGRAPH_EMBED_SOCKET_DIR")
    if configured:
        return Path(configured).expanduser()
    return Path("/tmp") / f"docgraph-{_uid()}"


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


def _can_connect(path: Path, *, timeout_sec: float = 0.05) -> bool:
    if not path.exists():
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


def _request_once(path: Path, message: JsonObject) -> object | None:
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.connect(str(path))
        client.sendall(json.dumps(message).encode("utf-8") + b"\n")
        line = client.makefile("rb").readline()
    finally:
        client.close()
    raw_response: object = json.loads(line.decode("utf-8"))
    response = _json_object(raw_response)
    if response.get("ok") is True:
        return response.get("result")
    return None


def _serve_connection(conn: socket.socket) -> None:
    line = conn.makefile("rb").readline()
    if not line:
        return
    try:
        raw_request: object = json.loads(line.decode("utf-8"))
        response = _handle_request(_json_object(raw_request))
    except Exception as exc:
        response = {"ok": False, "error": str(exc)}
    try:
        conn.sendall(json.dumps(response).encode("utf-8") + b"\n")
    except OSError:
        return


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
