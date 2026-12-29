"""Resolve which memory namespaces a search covers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.memory.search.results import (
    MemoryRetrievalError,
)

if TYPE_CHECKING:
    import sqlite3

    from agent_practice_docs.memory.search.results import MemoryScopeRequest
    from agent_practice_docs.memory.search.store import MemoryIndex
from agent_practice_docs.memory.search.queries import active_source_parameters, placeholders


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
        f"WHERE e.source_id IN ({placeholders(len(index.profile.sources))})",
        active_source_parameters(index),
    ).fetchall()
    return {
        (scope, scope_id)
        for scope, scope_id in rows
        if isinstance(scope, str) and scope in {"user", "repo"} and isinstance(scope_id, str)
    }
