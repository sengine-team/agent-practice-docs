"""Request and recovery logic for the embedding daemon client."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, TypeIs

from agent_practice_docs import search_budget

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

type JsonObject = dict[str, object]


class DaemonUnavailableError(RuntimeError):
    """The embedding daemon could not be started or contacted at all (empty)."""


class DaemonBusyError(RuntimeError):
    """The embedding daemon socket is alive but did not answer the request (busy)."""


class _RequestTimeout(Protocol):
    def __call__(self, op: str, message: JsonObject, *, nonce: str | None) -> float: ...


class _SendFrame(Protocol):
    def __call__(
        self,
        path: Path,
        message: JsonObject,
        *,
        nonce: str | None,
        timeout_sec: float,
        deadline_sec: float,
        started: float,
    ) -> object | None: ...


class _DocumentBatches(Protocol):
    def __call__(
        self, texts: Sequence[str], *, nonce: str | None, start_index: int
    ) -> list[list[str]]: ...


@dataclass(frozen=True, slots=True)
class RequestTransport:
    """Operations supplied by the runtime owning sockets, metadata and frame exchange."""

    socket_path: Callable[[], Path]
    ensure_daemon: Callable[[Path], None]
    read_nonce: Callable[[Path], str | None]
    can_connect: Callable[[Path], bool]
    timeout_sec: _RequestTimeout
    deadline_sec: Callable[[str], float]
    send_frame: _SendFrame
    document_batches: _DocumentBatches


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def request(transport: RequestTransport, op: str, payload: JsonObject) -> object | None:
    search_budget.check()
    path = transport.socket_path()
    try:
        transport.ensure_daemon(path)
    except search_budget.SearchDeadlineExceeded:
        raise
    except Exception as exc:
        raise DaemonUnavailableError(f"embedding daemon could not be started: {exc}") from exc
    message: JsonObject = {"op": op, **payload}
    try:
        nonce = transport.read_nonce(path)
    except Exception:
        return None
    timeout_sec = transport.timeout_sec(op, message, nonce=nonce)
    deadline_sec = transport.deadline_sec(op)
    started = time.monotonic()
    try:
        return transport.send_frame(
            path,
            message,
            nonce=nonce,
            timeout_sec=timeout_sec,
            deadline_sec=deadline_sec,
            started=started,
        )
    except search_budget.SearchDeadlineExceeded:
        raise
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        search_budget.check()
        # An alive (connectable) socket that fails the request is BUSY, not empty — surface
        # it as DaemonBusyError so callers do not collapse a mid-load daemon to "no result".
        if transport.can_connect(path):
            raise DaemonBusyError(f"embedding daemon is not responding: {exc}") from exc
        # Socket is dead: try a single respawn + retry; a still-dead socket is unavailable.
        try:
            transport.ensure_daemon(path)
        except search_budget.SearchDeadlineExceeded:
            raise
        except Exception as respawn_exc:
            raise DaemonUnavailableError(
                f"embedding daemon could not be restarted: {respawn_exc}"
            ) from respawn_exc
        try:
            nonce = transport.read_nonce(path)
            return transport.send_frame(
                path,
                message,
                nonce=nonce,
                timeout_sec=timeout_sec,
                deadline_sec=deadline_sec,
                started=started,
            )
        except search_budget.SearchDeadlineExceeded:
            raise
        except (OSError, ValueError, json.JSONDecodeError):
            search_budget.check()
            return None


def request_document_embeddings(
    transport: RequestTransport, texts: Sequence[str]
) -> list[object] | None:
    """Request ordered document vectors without ever returning a partial result."""
    search_budget.check()
    pending_texts = list(texts)
    if not pending_texts:
        return []

    path = transport.socket_path()
    try:
        transport.ensure_daemon(path)
    except search_budget.SearchDeadlineExceeded:
        raise
    except Exception as exc:
        raise DaemonUnavailableError(f"embedding daemon could not be started: {exc}") from exc
    try:
        nonce = transport.read_nonce(path)
    except Exception:
        return None

    deadline_sec = transport.deadline_sec("embed_documents")
    started = time.monotonic()
    completed: list[object] = []
    pending_start_index = 0
    recovered = False
    while pending_texts:
        batches = transport.document_batches(
            pending_texts,
            nonce=nonce,
            start_index=pending_start_index,
        )
        consumed = 0
        retry_with_replacement_nonce = False
        for batch in batches:
            search_budget.check()
            message: JsonObject = {"op": "embed_documents", "texts": batch}
            timeout_sec = transport.timeout_sec("embed_documents", message, nonce=nonce)
            try:
                result = transport.send_frame(
                    path,
                    message,
                    nonce=nonce,
                    timeout_sec=timeout_sec,
                    deadline_sec=deadline_sec,
                    started=started,
                )
            except search_budget.SearchDeadlineExceeded:
                raise
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                search_budget.check()
                if transport.can_connect(path):
                    raise DaemonBusyError(f"embedding daemon is not responding: {exc}") from exc
                if recovered:
                    return None
                recovered = True
                pending_texts = pending_texts[consumed:]
                pending_start_index += consumed
                try:
                    transport.ensure_daemon(path)
                except search_budget.SearchDeadlineExceeded:
                    raise
                except Exception as recovery_exc:
                    raise DaemonUnavailableError(
                        f"embedding daemon could not be restarted: {recovery_exc}"
                    ) from recovery_exc
                try:
                    nonce = transport.read_nonce(path)
                except Exception:
                    return None
                retry_with_replacement_nonce = True
                break
            if not _is_object_list(result):
                return None
            batch_result = result
            if len(batch_result) != len(batch):
                return None
            completed.extend(batch_result)
            consumed += len(batch)
        if not retry_with_replacement_nonce:
            return completed
    return completed
