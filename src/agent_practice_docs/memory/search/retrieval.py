"""Namespace-scoped lexical and vector retrieval over private memory state."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.backend import RetrievalReport
from agent_practice_docs.index.store.vectors import load_sqlite_vec, normalized_weighted_fusion
from agent_practice_docs.memory.search.namespaces import resolve_namespaces
from agent_practice_docs.memory.search.queries import (
    citations_for_entries,
    entry_row,
    lexical_candidates,
    model_matches,
    vector_candidates,
    vector_table_exists,
    wakeup_rows,
)
from agent_practice_docs.memory.search.results import (
    MemoryEntryView,
    MemoryRetrievalError,
    MemoryScopeRequest,
    MemorySearchHit,
    MemorySearchResult,
    MemorySearchScope,
    MemoryWakeupEntry,
    citation_from_row,
    wakeup_entry_from_row,
)
from agent_practice_docs.memory.search.store import DefaultMemoryEmbeddingTransport
from agent_practice_docs.memory.state import open_memory_connection, state_exists

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Generator, Sequence

    from agent_practice_docs.memory.search.store import MemoryEmbeddingTransport, MemoryIndex

__all__ = [
    "MemoryEntryView",
    "MemoryRetrieval",
    "MemoryRetrievalError",
    "MemoryScopeRequest",
    "MemorySearchHit",
    "MemorySearchResult",
    "MemorySearchScope",
    "MemoryWakeupEntry",
]

logger = logging.getLogger(__name__)

_DEFAULT_SCOPE_REQUEST = MemoryScopeRequest()


class MemoryRetrieval:
    """Read-only profile retrieval; content is selected only after namespaces resolve."""

    def __init__(
        self,
        index: MemoryIndex,
        embedding: MemoryEmbeddingTransport | None = None,
        *,
        semantic_enabled: bool = True,
    ) -> None:
        self.index = index
        self.embedding = embedding if embedding is not None else DefaultMemoryEmbeddingTransport()
        self.semantic_enabled = semantic_enabled

    def search(
        self,
        query: str,
        *,
        request: MemoryScopeRequest = _DEFAULT_SCOPE_REQUEST,
        current_repo_id: str | None,
        limit: int,
    ) -> MemorySearchResult:
        """Search only the selected namespaces, applying both scope predicates before ranking."""
        _validate_limit(limit)
        _validate_scope_request(request, current_repo_id)
        serving_report = self.serving_report()
        if serving_report.degraded:
            return MemorySearchResult((), serving_report)
        with self._reader() as connection:
            if connection is None:
                return MemorySearchResult((), self.serving_report())
            namespaces = resolve_namespaces(connection, self.index, request, current_repo_id)
            if not namespaces:
                return MemorySearchResult((), serving_report)
            lexical = lexical_candidates(connection, self.index, namespaces, query, limit)
            vector, report = self._semantic(connection, namespaces, query, limit)
            return _build_result(connection, lexical, vector, limit, report)

    def _semantic(
        self,
        connection: sqlite3.Connection,
        namespaces: Sequence[int],
        query: str,
        limit: int,
    ) -> tuple[dict[str, float], RetrievalReport]:
        """Vector scores and the retrieval report; any failure falls back to lexical only."""
        if not self.semantic_enabled:
            return {}, RetrievalReport("lexical", False)
        try:
            identity = (
                self.embedding.model_identity() if self.embedding.is_available(load=True) else None
            )
        except Exception as exc:
            logger.warning("memory embeddings are unavailable; using lexical", exc_info=True)
            return _lexical_only(_exception_reason(exc))
        # Outside the fallback: an index that cannot name its model is a failed search.
        if identity is None or not model_matches(connection, identity):
            return _lexical_only("embeddings unavailable or model index mismatch")
        try:
            query_vector = self.embedding.embed_query(query)
            if query_vector is None or len(query_vector) != identity.dimension:
                return _lexical_only("query embedding is unavailable or invalid")
            return self._vector_scores(connection, namespaces, query_vector, limit)
        except Exception as exc:
            logger.warning("memory semantic search failed; using lexical", exc_info=True)
            return _lexical_only(_exception_reason(exc))

    def _vector_scores(
        self,
        connection: sqlite3.Connection,
        namespaces: Sequence[int],
        query_vector: list[float],
        limit: int,
    ) -> tuple[dict[str, float], RetrievalReport]:
        if vector_table_exists(connection):
            load_sqlite_vec(connection)
        vector, incomplete = vector_candidates(
            connection, self.index, namespaces, query_vector, limit
        )
        if incomplete:
            return _lexical_only("semantic coverage is incomplete")
        if not vector:
            return _lexical_only("vector search matched no chunks")
        return vector, RetrievalReport("hybrid", False)

    def serving_report(self) -> RetrievalReport:
        """Report whether this configured derived index can serve read requests."""
        status = self.index.status()
        if not status.exists:
            return RetrievalReport("lexical", True, status.explanation)
        return RetrievalReport("lexical", False)

    def show(
        self,
        entry_id: str,
        *,
        request: MemoryScopeRequest = _DEFAULT_SCOPE_REQUEST,
        current_repo_id: str | None,
    ) -> MemoryEntryView | None:
        """Return one original body only when it belongs to the selected active namespace."""
        _validate_scope_request(request, current_repo_id)
        if self.serving_report().degraded:
            return None
        with self._reader() as connection:
            if connection is None:
                return None
            namespaces = resolve_namespaces(connection, self.index, request, current_repo_id)
            if not namespaces:
                return None
            row = entry_row(connection, self.index, namespaces, entry_id)
            if row is None:
                return None
            citation = citation_from_row(row[:9])
            body = row[9]
            if not isinstance(body, str):
                raise MemoryRetrievalError("memory entry body is malformed")
            return MemoryEntryView(citation, body)

    def wakeup_entries(
        self,
        *,
        request: MemoryScopeRequest = _DEFAULT_SCOPE_REQUEST,
        current_repo_id: str | None,
    ) -> tuple[MemoryWakeupEntry, ...]:
        """Return all active entries in selected namespaces for bounded wakeup assembly."""
        _validate_scope_request(request, current_repo_id)
        if self.serving_report().degraded:
            return ()
        with self._reader() as connection:
            if connection is None:
                return ()
            namespaces = resolve_namespaces(connection, self.index, request, current_repo_id)
            if not namespaces:
                return ()
            rows = wakeup_rows(connection, self.index, namespaces)
            return tuple(wakeup_entry_from_row(row) for row in rows)

    @contextmanager
    def _reader(self) -> Generator[sqlite3.Connection | None]:
        """A read-only connection closed on exit, or ``None`` before the first reindex."""
        if not state_exists(self.index.paths):
            yield None
            return
        connection = open_memory_connection(self.index.paths, writable=False)
        try:
            yield connection
        finally:
            connection.close()


def _lexical_only(reason: str) -> tuple[dict[str, float], RetrievalReport]:
    return {}, RetrievalReport("lexical", True, reason)


def _build_result(
    connection: sqlite3.Connection,
    lexical: dict[str, float],
    vector: dict[str, float],
    limit: int,
    report: RetrievalReport,
) -> MemorySearchResult:
    identifiers = set(lexical) | set(vector)
    if not identifiers:
        return MemorySearchResult((), report)
    scores = normalized_weighted_fusion(lexical, vector)
    scores.sort(key=lambda item: (-item[1], item[0]))
    selected = scores[:limit]
    citations = citations_for_entries(connection, [entry_id for entry_id, _score in selected])
    hits = tuple(
        MemorySearchHit(citations[entry_id], score)
        for entry_id, score in selected
        if entry_id in citations
    )
    return MemorySearchResult(hits, report)


def _validate_limit(limit: int) -> None:
    if not 1 <= limit <= 50:
        raise MemoryRetrievalError("memory result limit must be between 1 and 50")


def _validate_scope_request(request: MemoryScopeRequest, current_repo_id: str | None) -> None:
    if request.scope in {"repo", "all"} and request.repo_id is None and current_repo_id is None:
        raise MemoryRetrievalError("repository memory scope requires a resolvable repository id")


def _exception_reason(exc: Exception) -> str:
    return str(exc).strip() or exc.__class__.__name__
