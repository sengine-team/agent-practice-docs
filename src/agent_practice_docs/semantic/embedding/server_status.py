"""Persist daemon state for host-side observers."""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import daemon_files, daemon_names

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.provider import DaemonConfiguration

logger = logging.getLogger("agent_practice_docs.semantic.embedding.server")


def persist_semantic_error(
    error: str | None,
    *,
    path: Path | None = None,
    configuration: DaemonConfiguration | None = None,
) -> None:
    """Persist (or clear) the daemon's last semantic error for lightweight, no-torch reads."""
    try:
        target = path or (
            daemon_names.socket_path()
            if configuration is None
            else daemon_names.socket_path_for_configuration(configuration)
        )
        marker = daemon_names.semantic_error_path(target)
    except OSError:
        return
    if error is None:
        try:
            marker.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(marker, flags, 0o600)
    except OSError:
        return
    try:
        os.write(fd, error.encode("utf-8", errors="replace")[: daemon_files.MAX_METADATA_BYTES])
    finally:
        os.close(fd)


def _status_file_body(
    socket_target: Path,
    configuration: DaemonConfiguration,
    snapshot: Callable[[], JsonObject],
) -> JsonObject:
    now = time.time()
    body = snapshot()
    body["schema_version"] = 1
    body["pid"] = os.getpid()
    body["protocol"] = configuration.protocol_version
    body["socket"] = str(socket_target)
    body["written_at"] = now
    body["written_at_iso"] = datetime.datetime.fromtimestamp(now, datetime.UTC).isoformat()
    return body


def persist_status_file(
    path: Path | None,
    *,
    configuration: DaemonConfiguration,
    snapshot: Callable[[], JsonObject],
) -> None:
    """Atomically replace the status file. Log observer-file errors at debug level."""
    try:
        socket_target = path or daemon_names.socket_path_for_configuration(configuration)
    except OSError as exc:  # pragma: no cover - defensive; socket_path rarely raises
        logger.debug("embed daemon: could not resolve status file path: %s", exc)
        return
    status_path = daemon_names.status_file_path(socket_target, configuration=configuration)
    tmp_name: str | None = None
    try:
        data = (
            json.dumps(
                _status_file_body(socket_target, configuration, snapshot),
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
        )
        fd, tmp_name = tempfile.mkstemp(
            dir=str(status_path.parent), prefix=f"{status_path.name}.", suffix=".tmp"
        )
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        Path(tmp_name).replace(status_path)
        tmp_name = None  # ownership transferred to the final path; nothing to clean up
    except Exception as exc:
        logger.debug("embed daemon: could not write status file %s: %s", status_path, exc)
    finally:
        if tmp_name is not None:
            with contextlib.suppress(OSError):  # pragma: no cover - defensive
                Path(tmp_name).unlink()


def run_heartbeat(
    stop_event: threading.Event,
    interval: float,
    refresh: Callable[[], None],
) -> None:
    """Refresh liveness on a dedicated thread so encoding cannot delay it."""
    while not stop_event.wait(interval):
        refresh()
