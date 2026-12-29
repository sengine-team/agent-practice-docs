"""Platforms without SO_PEERCRED still accept the local user on an AF_UNIX socket."""

from __future__ import annotations

import os
import socket

import pytest

from agent_practice_docs.semantic import daemon_connect


def test_verify_peer_uid_accepts_the_local_user_without_so_peercred(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("AF_UNIX sockets are unavailable")
    server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with server, client:
        real_uid = os.getuid()
        monkeypatch.setattr(os, "getuid", lambda: real_uid + 1)
        if hasattr(socket, "SO_PEERCRED"):
            with pytest.raises(PermissionError, match="peer uid mismatch"):
                daemon_connect.verify_peer_uid(server)

        monkeypatch.delattr(socket, "SO_PEERCRED", raising=False)

        daemon_connect.verify_peer_uid(server)
