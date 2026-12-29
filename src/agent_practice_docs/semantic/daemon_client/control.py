"""Client-side lifecycle control for the embedding daemon."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import (
    daemon_files,
    daemon_names,
)
from agent_practice_docs.semantic.daemon_client import (
    client,
    daemon_state,
    recorded_process,
    recovery,
    remote_daemon,
    shutdown,
    startup,
    timeouts,
)
from agent_practice_docs.semantic.settings import (
    load_search_settings,
    load_semantic_settings,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject

logger = logging.getLogger(__name__)

DAEMON_CONTROL_TIMEOUT_SEC = 2.0


def _local_daemon() -> recovery.LocalDaemon:
    return recovery.LocalDaemon(startup.ensure_daemon)


def request(op: str, payload: JsonObject) -> object | None:
    settings = load_semantic_settings()
    remote = remote_daemon.active_remote(settings)
    if remote is not None:
        try:
            return remote_daemon.RemoteSession(settings, remote).request(op, payload)
        except remote_daemon.PASSTHROUGH_ERRORS:
            raise
        except client.TRANSPORT_ERRORS as exc:
            remote_daemon.allow_fallback_after(exc, settings=settings, remote=remote)
    return recovery.request(_local_daemon(), op, payload)


def request_document_embeddings(texts: Sequence[str]) -> list[object] | None:
    pending = list(texts)
    if not pending:
        return []
    settings = load_semantic_settings()
    remote = remote_daemon.active_remote(settings)
    if remote is None:
        return recovery.request_document_embeddings(_local_daemon(), pending)
    session = remote_daemon.RemoteSession(settings, remote)
    batches = recovery.document_request_batches(pending, nonce=session.token)
    budget = timeouts.RetryBudget(timeouts.client_deadline_sec("embed_documents"))
    vectors: list[object] = []
    try:
        if not recovery.embed_batches(batches, vectors, lambda m: session.send(m, budget)):
            return None
    except remote_daemon.PASSTHROUGH_ERRORS:
        raise
    except client.TRANSPORT_ERRORS as exc:
        remote_daemon.allow_fallback_after(exc, settings=settings, remote=remote)
        rest = recovery.request_document_embeddings(_local_daemon(), pending[len(vectors) :])
        return None if rest is None else [*vectors, *rest]
    remote_daemon.mark_reachable(remote)
    return vectors


def stop_daemon(
    path: Path | None = None, *, timeout_sec: float = DAEMON_CONTROL_TIMEOUT_SEC
) -> JsonObject:
    return shutdown.stop_daemon(
        path, timeout_sec=timeout_sec, daemon_status=daemon_state.daemon_status
    )


def kill_daemon(
    path: Path | None = None,
    *,
    force: bool = False,
    timeout_sec: float = DAEMON_CONTROL_TIMEOUT_SEC,
) -> JsonObject:
    return shutdown.kill_daemon(
        path, force=force, timeout_sec=timeout_sec, daemon_status=daemon_state.daemon_status
    )


def reap_recorded_daemon_if_any() -> None:
    """Best-effort reap of an idle-exited local daemon zombie; no-op for connect-only clients."""
    if startup.connect_only(load_search_settings()):
        return
    try:
        pid = daemon_files.read_metadata(daemon_names.socket_path()).pid
    except daemon_files.METADATA_ERRORS as exc:
        logger.debug("embed daemon: could not read metadata to reap a daemon: %s", exc)
        return
    recorded_process.reap_recorded_daemon(pid)
