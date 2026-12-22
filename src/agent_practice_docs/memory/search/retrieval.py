"""Namespace-scoped lexical and vector retrieval over private memory state."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.index.store.backend import RetrievalReport, fts_query
from agent_practice_docs.index.store.vectors import (
    load_sqlite_vec,
    normalized_weighted_fusion,
    pack_vector,
)
from agent_practice_docs.memory.search.store import (
    DefaultMemoryEmbeddingTransport,
    MemoryEmbeddingTransport,
    MemoryIndex,
    MemoryModelIdentity,
)
from agent_practice_docs.memory.state import MemoryStateError, open_memory_connection, state_exists

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Sequence


MemorySearchScope = Literal["repo", "user", "all"]


class MemoryRetrievalError(ValueError):
    """Raised for invalid profile-local namespace selection or retrieval input."""


@dataclass(frozen=True)
class MemoryScopeRequest:
    """The requested namespace selection; a repo override always names one repository."""

    scope: MemorySearchScope = "repo"
    repo_id: str | None = None

    def __post_init__(self) -> None:
        if self.scope not in {"repo", "user", "all"}:
            raise MemoryRetrievalError("memory scope must be repo, user, or all")
        if self.scope == "user" and self.repo_id is not None:
            raise MemoryRetrievalError("user memory scope cannot include a repository id")


@dataclass(frozen=True)
class MemoryCitation:
    entry_id: str
    source_id: str
    source_path: str
    scope: Literal["user", "repo"]
    repo_id: str | None
    memory_type: str
    content_hash: str
    observed_mtime_ns: int
    age_seconds: int | None
    promotion_state: str


@dataclass(frozen=True)
class MemorySearchHit:
    citation: MemoryCitation
    score: float


@dataclass(frozen=True)
class MemorySearchResult:
    hits: tuple[MemorySearchHit, ...]
    report: RetrievalReport


@dataclass(frozen=True)
class MemoryEntryView:
    citation: MemoryCitation
    original_text: str


@dataclass(frozen=True)
class MemoryWakeupEntry:
    """A scoped memory entry and its descriptive date metadata for wakeup packets."""

    citation: MemoryCitation
    original_text: str
    last_verified: str | None
    expires_at: str | None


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
        connection = self._open_reader()
        if connection is None:
            return MemorySearchResult((), self.serving_report())
        try:
            namespaces = _resolve_namespaces(connection, self.index, request, current_repo_id)
            if not namespaces:
                return MemorySearchResult((), serving_report)
            lexical = _lexical_candidates(connection, self.index, namespaces, query, limit)
            if not self.semantic_enabled:
                return _build_result(
                    connection, lexical, {}, limit, RetrievalReport("lexical", False)
                )
            try:
                identity = _available_identity(self.embedding)
            except Exception as exc:
                return _build_result(
                    connection,
                    lexical,
                    {},
                    limit,
                    RetrievalReport("lexical", True, _exception_reason(exc)),
                )
            if identity is None or not _model_matches(connection, identity):
                return _build_result(
                    connection,
                    lexical,
                    {},
                    limit,
                    RetrievalReport(
                        "lexical", True, "embeddings unavailable or model index mismatch"
                    ),
                )
            try:
                query_vector = self.embedding.embed_query(query)
            except Exception as exc:
                return _build_result(
                    connection,
                    lexical,
                    {},
                    limit,
                    RetrievalReport("lexical", True, _exception_reason(exc)),
                )
            if query_vector is None or len(query_vector) != identity.dimension:
                return _build_result(
                    connection,
                    lexical,
                    {},
                    limit,
                    RetrievalReport("lexical", True, "query embedding is unavailable or invalid"),
                )
            try:
                if _vector_table_exists(connection):
                    load_sqlite_vec(connection)
                vector, incomplete = _vector_candidates(
                    connection, self.index, namespaces, query_vector, limit
                )
            except Exception as exc:
                return _build_result(
                    connection,
                    lexical,
                    {},
                    limit,
                    RetrievalReport("lexical", True, _exception_reason(exc)),
                )
            if incomplete:
                return _build_result(
                    connection,
                    lexical,
                    {},
                    limit,
                    RetrievalReport("lexical", True, "semantic coverage is incomplete"),
                )
            if not vector:
                report = RetrievalReport("lexical", True, "vector search matched no chunks")
            else:
                report = RetrievalReport("hybrid", False)
            return _build_result(connection, lexical, vector, limit, report)
        finally:
            connection.close()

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
        connection = self._open_reader()
        if connection is None:
            return None
        try:
            namespaces = _resolve_namespaces(connection, self.index, request, current_repo_id)
            if not namespaces:
                return None
            rows = connection.execute(
                "SELECT e.entry_id, e.source_id, e.source_path, n.scope, n.scope_id, e.memory_type, "
                "e.content_hash, e.observed_mtime_ns, COALESCE((SELECT p.state FROM memory_promotions p "
                "WHERE p.entry_id=e.entry_id ORDER BY p.created_ns DESC LIMIT 1), 'unpromoted'), e.original_text "
                "FROM memory_entries e JOIN memory_namespaces n ON n.namespace_id=e.namespace_id "
                f"WHERE e.entry_id=? AND e.namespace_id IN ({_placeholders(len(namespaces))}) "
                f"AND ({_active_source_predicate(self.index, len(self.index.profile.sources))})",
                [entry_id, *namespaces, *_active_source_parameters(self.index)],
            ).fetchone()
            if rows is None:
                return None
            citation = _citation_from_row(rows[:9])
            body = rows[9]
            if not isinstance(body, str):
                raise MemoryRetrievalError("memory entry body is malformed")
            return MemoryEntryView(citation, body)
        finally:
            connection.close()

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
        connection = self._open_reader()
        if connection is None:
            return ()
        try:
            namespaces = _resolve_namespaces(connection, self.index, request, current_repo_id)
            if not namespaces:
                return ()
            rows = connection.execute(
                "SELECT e.entry_id, e.source_id, e.source_path, n.scope, n.scope_id, e.memory_type, "
                "e.content_hash, e.observed_mtime_ns, COALESCE((SELECT p.state FROM memory_promotions p "
                "WHERE p.entry_id=e.entry_id ORDER BY p.created_ns DESC LIMIT 1), 'unpromoted'), "
                "e.original_text, e.last_verified, e.expires_at "
                "FROM memory_entries e JOIN memory_namespaces n ON n.namespace_id=e.namespace_id "
                f"WHERE e.namespace_id IN ({_placeholders(len(namespaces))}) "
                f"AND ({_active_source_predicate(self.index, len(self.index.profile.sources))})",
                [*namespaces, *_active_source_parameters(self.index)],
            ).fetchall()
            entries: list[MemoryWakeupEntry] = []
            for row in rows:
                citation = _citation_from_row(row[:9])
                original_text = row[9]
                last_verified = row[10]
                expires_at = row[11]
                if not isinstance(original_text, str):
                    raise MemoryRetrievalError("memory wakeup body is malformed")
                if last_verified is not None and not isinstance(last_verified, str):
                    raise MemoryRetrievalError("memory verification metadata is malformed")
                if expires_at is not None and not isinstance(expires_at, str):
                    raise MemoryRetrievalError("memory expiry metadata is malformed")
                entries.append(
                    MemoryWakeupEntry(citation, original_text, last_verified, expires_at)
                )
            return tuple(entries)
        finally:
            connection.close()

    def _open_reader(self) -> sqlite3.Connection | None:
        if not state_exists(self.index.paths):
            return None
        try:
            return open_memory_connection(self.index.paths, writable=False)
        except MemoryStateError:
            raise


def _resolve_namespaces(
    connection: sqlite3.Connection,
    index: MemoryIndex,
    request: MemoryScopeRequest,
    current_repo_id: str | None,
) -> tuple[int, ...]:
    if request.scope in {"repo", "all"}:
        selected_repo = request.repo_id if request.repo_id is not None else current_repo_id
        if selected_repo is None:
            raise MemoryRetrievalError(
                "repository memory scope requires a resolvable repository id"
            )
    else:
        selected_repo = None
    requested: list[tuple[str, str]] = []
    if request.scope in {"user", "all"}:
        requested.append(("user", index.profile.name))
    if selected_repo is not None:
        requested.append(("repo", selected_repo))
    allowed = _active_namespace_pairs(connection, index)
    namespace_ids: list[int] = []
    for scope, scope_id in requested:
        if (scope, scope_id) not in allowed:
            continue
        row = connection.execute(
            "SELECT namespace_id FROM memory_namespaces WHERE scope=? AND scope_id=?",
            (scope, scope_id),
        ).fetchone()
        if row is not None and isinstance(row[0], int):
            namespace_ids.append(row[0])
    return tuple(namespace_ids)


def _lexical_candidates(
    connection: sqlite3.Connection,
    index: MemoryIndex,
    namespaces: Sequence[int],
    query: str,
    limit: int,
) -> dict[str, float]:
    scores: dict[str, float] = {}
    if not namespaces:
        return scores
    source_predicate = _active_source_predicate(index, len(index.profile.sources))
    source_parameters = _active_source_parameters(index)
    for namespace_id in namespaces:
        rows = connection.execute(
            "SELECT e.entry_id, bm25(memory_fts) FROM memory_fts "
            "JOIN memory_entries e ON e.entry_id=memory_fts.entry_id "
            "WHERE memory_fts MATCH ? AND e.namespace_id=? AND "
            f"({source_predicate}) ORDER BY bm25(memory_fts), e.entry_id LIMIT ?",
            [fts_query(query), namespace_id, *source_parameters, 3 * limit],
        ).fetchall()
        for row in rows:
            if isinstance(row[0], str) and isinstance(row[1], float):
                scores[row[0]] = -row[1]
    return scores


def _vector_candidates(
    connection: sqlite3.Connection,
    index: MemoryIndex,
    namespaces: Sequence[int],
    vector: Sequence[float],
    limit: int,
) -> tuple[dict[str, float], bool]:
    scores: dict[str, float] = {}
    incomplete = False
    if not namespaces or not _vector_table_exists(connection):
        return scores, False
    packed = pack_vector(vector)
    for namespace_id in namespaces:
        if _namespace_vector_coverage_is_incomplete(connection, index, namespace_id):
            incomplete = True
        population = _eligible_vector_population(connection, index, namespace_id)
        if population == 0:
            continue
        rows = connection.execute(
            "SELECT chunk_id, distance FROM memory_chunks_vec "
            "WHERE embedding MATCH ? AND namespace_id=? AND k=?",
            (packed, namespace_id, min(12 * limit, population)),
        ).fetchall()
        chunk_ids = [row[0] for row in rows if isinstance(row[0], int)]
        distances = {
            row[0]: row[1] for row in rows if isinstance(row[0], int) and isinstance(row[1], float)
        }
        if not chunk_ids:
            continue
        metadata = connection.execute(
            "SELECT c.chunk_id, c.entry_id, c.content_hash, e.content_hash "
            "FROM memory_chunk_meta c JOIN memory_entries e ON e.entry_id=c.entry_id "
            f"WHERE c.chunk_id IN ({_placeholders(len(chunk_ids))}) AND e.namespace_id=? "
            f"AND ({_active_source_predicate(index, len(index.profile.sources))})",
            [*chunk_ids, namespace_id, *_active_source_parameters(index)],
        ).fetchall()
        current_chunk_ids: set[int] = set()
        for row in metadata:
            if (
                isinstance(row[0], int)
                and isinstance(row[1], str)
                and isinstance(row[2], str)
                and isinstance(row[3], str)
                and row[2] == row[3]
                and row[0] in distances
            ):
                current_chunk_ids.add(row[0])
                similarity = 1.0 - distances[row[0]]
                previous = scores.get(row[1])
                if previous is None or similarity > previous:
                    scores[row[1]] = similarity
        if len(current_chunk_ids) != len(chunk_ids):
            incomplete = True
    return scores, incomplete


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
    citations = _citations_for_entries(connection, [entry_id for entry_id, _score in selected])
    hits = tuple(
        MemorySearchHit(citations[entry_id], score)
        for entry_id, score in selected
        if entry_id in citations
    )
    return MemorySearchResult(hits, report)


def _citations_for_entries(
    connection: sqlite3.Connection, entry_ids: Sequence[str]
) -> dict[str, MemoryCitation]:
    if not entry_ids:
        return {}
    rows = connection.execute(
        "SELECT e.entry_id, e.source_id, e.source_path, n.scope, n.scope_id, e.memory_type, "
        "e.content_hash, e.observed_mtime_ns, COALESCE((SELECT p.state FROM memory_promotions p "
        "WHERE p.entry_id=e.entry_id ORDER BY p.created_ns DESC LIMIT 1), 'unpromoted') FROM memory_entries e "
        "JOIN memory_namespaces n ON n.namespace_id=e.namespace_id "
        f"WHERE e.entry_id IN ({_placeholders(len(entry_ids))})",
        list(entry_ids),
    ).fetchall()
    citations: dict[str, MemoryCitation] = {}
    for row in rows:
        citation = _citation_from_row(row)
        citations[citation.entry_id] = citation
    return citations


def _citation_from_row(row: Sequence[object]) -> MemoryCitation:
    if len(row) != 9:
        raise MemoryRetrievalError("memory entry metadata is malformed")
    (
        entry_id,
        source_id,
        source_path,
        scope,
        scope_id,
        memory_type,
        content_hash,
        observed_mtime,
        promotion_state,
    ) = row
    if (
        not isinstance(entry_id, str)
        or not isinstance(source_id, str)
        or not isinstance(source_path, str)
        or not isinstance(scope, str)
        or not isinstance(scope_id, str)
        or not isinstance(memory_type, str)
        or not isinstance(content_hash, str)
        or not isinstance(observed_mtime, int)
        or not isinstance(promotion_state, str)
    ):
        raise MemoryRetrievalError("memory entry metadata is malformed")
    if scope == "user":
        namespace_scope: Literal["user", "repo"] = "user"
    elif scope == "repo":
        namespace_scope = "repo"
    else:
        raise MemoryRetrievalError("memory entry has an invalid namespace scope")
    return MemoryCitation(
        entry_id,
        source_id,
        source_path,
        namespace_scope,
        scope_id if namespace_scope == "repo" else None,
        memory_type,
        content_hash,
        observed_mtime,
        max(0, (_now_ns() - observed_mtime) // 1_000_000_000),
        promotion_state,
    )


def _now_ns() -> int:
    return time.time_ns()


def _available_identity(embedding: MemoryEmbeddingTransport) -> MemoryModelIdentity | None:
    if not embedding.is_available(load=True):
        return None
    return embedding.model_identity()


def _model_matches(connection: sqlite3.Connection, identity: MemoryModelIdentity) -> bool:
    row = connection.execute(
        "SELECT model_id, revision, dim FROM memory_vec_meta LIMIT 1"
    ).fetchone()
    return row == (identity.model_id, identity.revision, identity.dimension)


def _active_namespace_pairs(
    connection: sqlite3.Connection, index: MemoryIndex
) -> set[tuple[str, str]]:
    if not index.profile.sources:
        return set()
    rows = connection.execute(
        "SELECT DISTINCT n.scope, n.scope_id FROM memory_entries e "
        "JOIN memory_namespaces n ON n.namespace_id=e.namespace_id "
        "JOIN memory_source_bindings b ON b.source_id=e.source_id "
        "AND b.binding=e.source_binding "
        f"WHERE e.source_id IN ({_placeholders(len(index.profile.sources))})",
        _active_source_parameters(index),
    ).fetchall()
    return {
        (scope, scope_id)
        for scope, scope_id in rows
        if isinstance(scope, str) and scope in {"user", "repo"} and isinstance(scope_id, str)
    }


def _active_source_predicate(index: MemoryIndex, count: int) -> str:
    if count == 0:
        return "0"
    return (
        f"e.source_id IN ({_placeholders(count)}) AND EXISTS ("
        "SELECT 1 FROM memory_source_bindings b WHERE b.source_id=e.source_id "
        "AND b.binding=e.source_binding)"
    )


def _active_source_parameters(index: MemoryIndex) -> list[str]:
    return [source.source_id for source in index.profile.sources]


def _vector_table_exists(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute("SELECT 1 FROM sqlite_master WHERE name='memory_chunks_vec'").fetchone()
        is not None
    )


def _eligible_vector_population(
    connection: sqlite3.Connection, index: MemoryIndex, namespace_id: int
) -> int:
    row = connection.execute(
        "SELECT COUNT(*) FROM memory_chunk_meta c JOIN memory_entries e ON e.entry_id=c.entry_id "
        "WHERE c.namespace_id=? AND c.content_hash=e.content_hash AND "
        f"({_active_source_predicate(index, len(index.profile.sources))})",
        [namespace_id, *_active_source_parameters(index)],
    ).fetchone()
    return row[0] if row is not None and isinstance(row[0], int) else 0


def _namespace_vector_coverage_is_incomplete(
    connection: sqlite3.Connection, index: MemoryIndex, namespace_id: int
) -> bool:
    row = connection.execute(
        "SELECT COUNT(*) FROM memory_entries e WHERE e.namespace_id=? AND "
        f"({_active_source_predicate(index, len(index.profile.sources))}) AND NOT EXISTS ("
        "SELECT 1 FROM memory_chunk_meta c WHERE c.entry_id=e.entry_id "
        "AND c.content_hash=e.content_hash)",
        [namespace_id, *_active_source_parameters(index)],
    ).fetchone()
    return row is not None and isinstance(row[0], int) and row[0] > 0


def _placeholders(count: int) -> str:
    if count < 1:
        raise ValueError("SQL placeholders require at least one value")
    return ",".join("?" for _ in range(count))


def _validate_limit(limit: int) -> None:
    if not 1 <= limit <= 50:
        raise MemoryRetrievalError("memory result limit must be between 1 and 50")


def _validate_scope_request(request: MemoryScopeRequest, current_repo_id: str | None) -> None:
    if request.scope in {"repo", "all"} and request.repo_id is None and current_repo_id is None:
        raise MemoryRetrievalError("repository memory scope requires a resolvable repository id")


def _exception_reason(exc: Exception) -> str:
    return str(exc).strip() or exc.__class__.__name__
