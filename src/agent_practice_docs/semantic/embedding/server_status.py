"""Persist daemon state for host-side observers."""

from __future__ import annotations

import datetime
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import daemon_files, daemon_names, daemon_ownership

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.provider import DaemonConfiguration

logger = logging.getLogger("agent_practice_docs.semantic.embedding.server")


# Observers on the host judge a status file older than this as "the daemon died". The daemon does
# not read it. Keep it above a few heartbeats, so a daemon that is encoding never looks dead.
STATUS_STALE_SEC = 6.0


def persist_semantic_error(error: str | None, *, path: Path) -> None:
    """Persist (or clear) the daemon's last semantic error for lightweight, no-torch reads."""
    marker = daemon_names.semantic_error_path(path)
    try:
        if error is None:
            marker.unlink(missing_ok=True)
            return
        fd = os.open(
            marker, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | daemon_ownership.SAFE_OPEN_FLAGS, 0o600
        )
        try:
            os.write(fd, error.encode("utf-8", errors="replace")[: daemon_files.MAX_METADATA_BYTES])
        finally:
            os.close(fd)
    except OSError as exc:
        logger.debug("embed daemon: could not update the error marker %s: %s", marker, exc)


def resident_vram() -> JsonObject:
    """Return the ``resident_vram_bytes`` field of a model on CUDA, when torch is imported."""
    try:
        import torch

        return {"resident_vram_bytes": int(torch.cuda.memory_allocated())}
    except (ImportError, RuntimeError) as exc:
        logger.debug("embed daemon: could not read resident VRAM: %s", exc)
        return {}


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
    path: Path,
    *,
    configuration: DaemonConfiguration,
    snapshot: Callable[[], JsonObject],
) -> None:
    """Atomically replace the status file. Log any failure at debug level."""
    status_path = daemon_names.status_file_path(path, configuration=configuration)
    try:
        body = _status_file_body(path, configuration, snapshot)
        data = json.dumps(body, sort_keys=True).encode("utf-8") + b"\n"
        fd, tmp_name = tempfile.mkstemp(
            dir=str(status_path.parent), prefix=f"{status_path.name}.", suffix=".tmp"
        )
        temporary = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                os.fchmod(fd, 0o600)
                handle.write(data)
                handle.flush()
                os.fsync(fd)
            temporary.replace(status_path)
        finally:
            temporary.unlink(missing_ok=True)
    except Exception:
        # Reporting must never stop the daemon or its heartbeat.
        logger.debug("embed daemon: could not write status file %s", status_path, exc_info=True)
