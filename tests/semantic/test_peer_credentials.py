"""Platforms without SO_PEERCRED still accept the local user on an AF_UNIX socket."""

from __future__ import annotations

import socket
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import daemon_files

if TYPE_CHECKING:
    import pytest


def test_verify_peer_uid_accepts_the_local_user_without_so_peercred(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(socket, "SO_PEERCRED", raising=False)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        daemon_files.verify_peer_uid(server)
    finally:
        server.close()
