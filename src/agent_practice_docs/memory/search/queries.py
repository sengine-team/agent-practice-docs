"""Namespace-scoped SQL reads over the memory index's text and vector tables."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.index.store.backend import fts_query
from agent_practice_docs.index.store.vectors import pack_vector
from agent_practice_docs.memory.search.results import (
    MemoryRetrievalError,
    citation_from_row,
)

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Sequence

    from agent_practice_docs.memory.search.results import MemoryCitation, MemoryScopeRequest
    from agent_practice_docs.memory.search.store import MemoryIndex, MemoryModelIdentity

_CITATION_COLUMNS = (
    "e.entry_id, e.source_id, e.source_path, n.scope, n.scope_id, e.memory_type, "
    "e.content_hash, e.observed_mtime_ns, COALESCE((SELECT p.state FROM memory_promotions p "
    "WHERE p.entry_id=e.entry_id ORDER BY p.created_ns DESC LIMIT 1), 'unpromoted')"
)


def entry_row(
    connection: sqlite3.Connection,
    index: MemoryIndex,
    namespaces: Sequence[int],
    entry_id: str,
) -> Sequence[object] | None:
    """The citation columns and body of one active entry in ``namespaces``."""
    return connection.execute(
        f"SELECT {_CITATION_COLUMNS}, e.original_text "
        "FROM memory_entries e JOIN memory_namespaces n ON n.namespace_id=e.namespace_id "
        f"WHERE e.entry_id=? AND e.namespace_id IN ({_placeholders(len(namespaces))}) "
        f"AND ({_active_source_predicate(index)})",
        [entry_id, *namespaces, *_active_source_parameters(index)],
    ).fetchone()


def wakeup_rows(
    connection: sqlite3.Connection, index: MemoryIndex, namespaces: Sequence[int]
) -> list[Sequence[object]]:
    return connection.execute(
        f"SELECT {_CITATION_COLUMNS}, e.original_text, e.last_verified, e.expires_at "
        "FROM memory_entries e JOIN memory_namespaces n ON n.namespace_id=e.namespace_id "
        f"WHERE e.namespace_id IN ({_placeholders(len(namespaces))}) "
        f"AND ({_active_source_predicate(index)})",
        [*namespaces, *_active_source_parameters(index)],
    ).fetchall()


def citations_for_entries(
    connection: sqlite3.Connection, entry_ids: Sequence[str]
) -> dict[str, MemoryCitation]:
    if not entry_ids:
        return {}
    rows = connection.execute(
        f"SELECT {_CITATION_COLUMNS} FROM memory_entries e "
        "JOIN memory_namespaces n ON n.namespace_id=e.namespace_id "
        f"WHERE e.entry_id IN ({_placeholders(len(entry_ids))})",
        list(entry_ids),
    ).fetchall()
    citations = [citation_from_row(row) for row in rows]
    return {citation.entry_id: citation for citation in citations}


def resolve_namespaces(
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


def lexical_candidates(
    connection: sqlite3.Connection,
    index: MemoryIndex,
    namespaces: Sequence[int],
    query: str,
    limit: int,
) -> dict[str, float]:
    scores: dict[str, float] = {}
    if not namespaces:
        return scores
    source_predicate = _active_source_predicate(index)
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


def vector_candidates(
    connection: sqlite3.Connection,
    index: MemoryIndex,
    namespaces: Sequence[int],
    vector: Sequence[float],
    limit: int,
) -> tuple[dict[str, float], bool]:
    """Best similarity per entry, and whether any namespace's vectors are stale or missing."""
    scores: dict[str, float] = {}
    incomplete = False
    if not namespaces or not vector_table_exists(connection):
        return scores, False
    packed = pack_vector(vector)
    for namespace_id in namespaces:
        if _namespace_vector_coverage_is_incomplete(connection, index, namespace_id):
            incomplete = True
        population = _eligible_vector_population(connection, index, namespace_id)
        if population == 0:
            continue
        distances = _nearest_chunks(connection, packed, namespace_id, min(12 * limit, population))
        if not distances:
            continue
        current = _current_chunk_entries(connection, index, namespace_id, list(distances))
        for chunk_id, entry_id in current.items():
            distance = distances[chunk_id]
            if distance is None:
                continue
            similarity = 1.0 - distance
            scores[entry_id] = max(similarity, scores.get(entry_id, similarity))
        if sum(distances[chunk_id] is not None for chunk_id in current) != len(distances):
            incomplete = True
    return scores, incomplete


def _nearest_chunks(
    connection: sqlite3.Connection, packed: bytes, namespace_id: int, k: int
) -> dict[int, float | None]:
    rows = connection.execute(
        "SELECT chunk_id, distance FROM memory_chunks_vec "
        "WHERE embedding MATCH ? AND namespace_id=? AND k=?",
        (packed, namespace_id, k),
    ).fetchall()
    return {
        row[0]: row[1] if isinstance(row[1], float) else None
        for row in rows
        if isinstance(row[0], int)
    }


def _current_chunk_entries(
    connection: sqlite3.Connection,
    index: MemoryIndex,
    namespace_id: int,
    chunk_ids: Sequence[int],
) -> dict[int, str]:
    """Map each chunk that still matches its active entry's content to that entry."""
    rows = connection.execute(
        "SELECT c.chunk_id, c.entry_id, c.content_hash, e.content_hash "
        "FROM memory_chunk_meta c JOIN memory_entries e ON e.entry_id=c.entry_id "
        f"WHERE c.chunk_id IN ({_placeholders(len(chunk_ids))}) AND e.namespace_id=? "
        f"AND ({_active_source_predicate(index)})",
        [*chunk_ids, namespace_id, *_active_source_parameters(index)],
    ).fetchall()
    return {
        chunk_id: entry_id
        for chunk_id, entry_id, chunk_hash, entry_hash in rows
        if isinstance(chunk_id, int)
        and isinstance(entry_id, str)
        and isinstance(chunk_hash, str)
        and chunk_hash == entry_hash
    }


def model_matches(connection: sqlite3.Connection, identity: MemoryModelIdentity) -> bool:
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


def _active_source_predicate(index: MemoryIndex) -> str:
    count = len(index.profile.sources)
    if count == 0:
        return "0"
    return (
        f"e.source_id IN ({_placeholders(count)}) AND EXISTS ("
        "SELECT 1 FROM memory_source_bindings b WHERE b.source_id=e.source_id "
        "AND b.binding=e.source_binding)"
    )


def _active_source_parameters(index: MemoryIndex) -> list[str]:
    return [source.source_id for source in index.profile.sources]


def vector_table_exists(connection: sqlite3.Connection) -> bool:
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
        f"({_active_source_predicate(index)})",
        [namespace_id, *_active_source_parameters(index)],
    ).fetchone()
    return row[0] if row is not None and isinstance(row[0], int) else 0


def _namespace_vector_coverage_is_incomplete(
    connection: sqlite3.Connection, index: MemoryIndex, namespace_id: int
) -> bool:
    row = connection.execute(
        "SELECT COUNT(*) FROM memory_entries e WHERE e.namespace_id=? AND "
        f"({_active_source_predicate(index)}) AND NOT EXISTS ("
        "SELECT 1 FROM memory_chunk_meta c WHERE c.entry_id=e.entry_id "
        "AND c.content_hash=e.content_hash)",
        [namespace_id, *_active_source_parameters(index)],
    ).fetchone()
    return row is not None and isinstance(row[0], int) and row[0] > 0


def _placeholders(count: int) -> str:
    if count < 1:
        raise ValueError("SQL placeholders require at least one value")
    return ",".join("?" for _ in range(count))
