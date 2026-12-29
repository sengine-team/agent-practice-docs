"""Listen on a TCP address for clients on other hosts."""

from __future__ import annotations

import socket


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
