"""Run the embedding daemon on a Unix socket, or on TCP for other hosts."""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import socket
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_names,
    daemon_ownership,
    daemon_stale,
)
from agent_practice_docs.semantic.embedding import connections, housekeeping, listening
from agent_practice_docs.semantic.embedding.residency import ModelHost

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_practice_docs.semantic.provider import DaemonConfiguration, EmbeddingProvider

logger = logging.getLogger(__name__)


def serve(
    path: Path,
    *,
    idle_ttl_sec: float = daemon_names.DEFAULT_IDLE_TTL_SEC,
    expected_nonce: str | None = None,
    provider: EmbeddingProvider | None = None,
    configuration: DaemonConfiguration | None = None,
    on_ready: Callable[[], None] | None = None,
) -> int:
    host = ModelHost(path, provider=provider, configuration=configuration)
    return serve_host(
        host,
        path,
        idle_ttl_sec=idle_ttl_sec,
        expected_nonce=expected_nonce,
        on_ready=on_ready,
    )


def serve_host(
    host: ModelHost,
    path: Path,
    *,
    idle_ttl_sec: float,
    expected_nonce: str | None,
    on_ready: Callable[[], None] | None = None,
) -> int:
    """Serve *host*'s model on the Unix socket at *path* until shutdown or the idle limit."""
    daemon_ownership.prepare_runtime_dir(path.parent)
    daemon_stale.remove_stale_socket_or_raise(path)
    with contextlib.closing(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as server:
        old_umask = os.umask(0o177)
        try:
            server.bind(str(path))
        finally:
            os.umask(old_umask)
        # The socket file is this daemon's from here on, so it also removes it.
        try:
            path.chmod(0o600)
            server.listen(16)
            with housekeeping.running(host):
                if on_ready is not None:
                    on_ready()
                return _serve_loop(
                    server,
                    lambda conn: connections.serve_local(conn, host, expected_nonce),
                    idle_ttl_sec,
                )
        finally:
            path.unlink(missing_ok=True)
            _remove_status_file(
                daemon_names.status_file_path(path, configuration=host.configuration)
            )


def _remove_status_file(status_file: Path) -> None:
    try:
        status_file.unlink(missing_ok=True)
    except OSError as exc:  # pragma: no cover - defensive; keep shutdown resilient
        logger.debug("embed daemon: could not unlink status file %s: %s", status_file, exc)


def serve_tcp(
    address: tuple[str, int],
    *,
    idle_ttl_sec: float = float("inf"),
    expected_nonce: str,
    provider: EmbeddingProvider | None = None,
    on_bound: Callable[[tuple[str, int]], None] | None = None,
) -> int:
    """Serve Protocol 4 (line-delimited JSON and HTTP POST) over TCP with shared-token auth."""
    token = expected_nonce.strip()
    if not token:
        raise ValueError("TCP/HTTP listen mode requires a non-empty authentication token")
    host = ModelHost(None, provider=provider)
    with (
        contextlib.closing(listening.bind_tcp_socket(*address)) as server,
        housekeeping.running(host),
    ):
        if on_bound is not None:
            bound_host, bound_port = server.getsockname()[:2]
            on_bound((str(bound_host), int(bound_port)))
        return _serve_loop(
            server, lambda conn: connections.serve_remote(conn, host, token), idle_ttl_sec
        )


def _serve_or_drop(
    conn: socket.socket, serve_connection: Callable[[socket.socket], connections.Outcome]
) -> connections.Outcome:
    """Serve one connection; whatever it sent, a failure drops it and never stops the server."""
    try:
        return serve_connection(conn)
    except OSError as exc:
        logger.debug("embed daemon: dropped a connection: %s", exc)
    except Exception:
        logger.exception("embed daemon: a connection failed")
    return "ignored"


def _serve_loop(
    server: socket.socket,
    serve_connection: Callable[[socket.socket], connections.Outcome],
    idle_ttl_sec: float,
) -> int:
    last_used = time.monotonic()
    while True:
        idle_for = time.monotonic() - last_used
        if idle_ttl_sec >= 0 and idle_for >= idle_ttl_sec:
            return 0
        server.settimeout(
            0.1 if idle_ttl_sec < 0 else max(0.001, min(0.1, idle_ttl_sec - idle_for))
        )
        try:
            conn, _ = server.accept()
        except TimeoutError:
            continue
        with conn:
            outcome = _serve_or_drop(conn, serve_connection)
        if outcome == "shutdown":
            return 0
        if outcome == "served":
            last_used = time.monotonic()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the agent-practice-docs embedding daemon.")
    serve_parser = parser.add_subparsers(dest="command", required=True).add_parser("serve")
    target_group = serve_parser.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--socket", type=Path)
    target_group.add_argument("--listen", type=str, help="Bind TCP/HTTP server on HOST:PORT")
    serve_parser.add_argument("--idle-ttl-sec", type=float, default=None)
    serve_parser.add_argument("--nonce")
    serve_parser.add_argument("--token-file", type=Path, help="File containing shared auth token")
    args = parser.parse_args()
    if args.command != "serve":
        return 2
    if args.listen is not None:
        token = _token_from_arguments(args)
        if token is None:
            token = _token_from_environment()
        if not token:
            parser.error(
                "--listen requires --token-file, --nonce, or AGENT_PRACTICE_DOCS_EMBED_TOKEN[_FILE]"
            )
        address = listening.parse_listen_address(cast("str", args.listen))
        ttl = float("inf") if args.idle_ttl_sec is None else cast("float", args.idle_ttl_sec)
        return serve_tcp(address, idle_ttl_sec=ttl, expected_nonce=token)
    token = _token_from_arguments(args)
    ttl = (
        daemon_names.idle_ttl_sec()
        if args.idle_ttl_sec is None
        else cast("float", args.idle_ttl_sec)
    )
    return serve(cast("Path", args.socket), idle_ttl_sec=ttl, expected_nonce=token)


def _token_from_arguments(args: argparse.Namespace) -> str | None:
    if args.token_file is not None:
        return daemon_connect.read_token_file(cast("Path", args.token_file))
    return cast("str | None", args.nonce)


def _token_from_environment() -> str | None:
    token = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_TOKEN", "").strip()
    token_file = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_TOKEN_FILE", "").strip()
    if token or not token_file:
        return token or None
    return daemon_connect.read_token_file(Path(token_file).expanduser())


if __name__ == "__main__":
    raise SystemExit(main())
