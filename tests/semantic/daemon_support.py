"""Helpers shared by the split embed daemon test modules."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import socket
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from agent_practice_docs.semantic import daemon_files
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.embedding import server as daemon

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "_always_can_connect",
    "_bound_stale_socket",
    "_forbidden_call",
    "_loader_metadata",
    "_never_can_connect",
    "_no_ensure",
    "_noop_loader_start",
    "_ok",
    "_secret_metadata_reader",
]


def _bound_stale_socket(path: Path) -> None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(path))
    finally:
        sock.close()


def _forbidden_call(name: str) -> Callable[..., NoReturn]:
    def _raise(*_args: object, **_kwargs: object) -> NoReturn:
        raise AssertionError(f"loader_status must not call {name}")

    return _raise


def _noop_loader_start(*_args: object) -> None:
    return None


def _always_can_connect(
    _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
) -> bool:
    return True


def _never_can_connect(
    _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
) -> bool:
    return False


def _no_ensure(_path: Path) -> None:
    return None


def _secret_metadata_reader(path: Path) -> Callable[[Path], daemon_files.DaemonMetadata]:
    def _read(_path: Path) -> daemon_files.DaemonMetadata:
        return _loader_metadata(path, nonce="secret")

    return _read


def _loader_metadata(
    path: Path,
    *,
    nonce: str | None = "secret",
    pid: int | None = None,
    command: list[str] | None = None,
) -> daemon_files.DaemonMetadata:
    return daemon_files.DaemonMetadata(
        nonce=nonce,
        pid=pid,
        command=command,
        socket_path=str(path),
        source=str(Path(daemon.__file__).resolve()),
    )


def _ok(result: object) -> embed_client._RequestOutcome:
    """A ``request_once`` stand-in for an ``{"ok": true, "result": ...}`` reply."""
    return embed_client._RequestOutcome(ok=True, result=result)
