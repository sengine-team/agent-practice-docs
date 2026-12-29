"""Create and probe the memory index tables and the stored embedding model identity."""

from __future__ import annotations

import sqlite3

from agent_practice_docs.index.store.vectors import LOADABLE_OPERATIONAL_ERROR
from agent_practice_docs.memory.search.transport import MemoryModelIdentity

# What a caller of memory search catches for a failed index database.
MemoryDatabaseError = sqlite3.Error


def initialize_schema(connection: sqlite3.Connection, dimension: int | None) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS memory_namespaces (
            namespace_id INTEGER PRIMARY KEY,
            scope TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            UNIQUE(scope, scope_id)
        );
        CREATE TABLE IF NOT EXISTS memory_source_bindings (
            source_id TEXT PRIMARY KEY,
            binding TEXT NOT NULL,
            last_complete_scan_ns INTEGER,
            exclusion_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS memory_entries (
            entry_id TEXT PRIMARY KEY,
            profile TEXT NOT NULL,
            namespace_id INTEGER NOT NULL REFERENCES memory_namespaces(namespace_id),
            source_id TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            source_path TEXT NOT NULL,
            source_binding TEXT NOT NULL,
            original_text TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            memory_type TEXT NOT NULL,
            trust_level TEXT NOT NULL,
            visibility TEXT NOT NULL,
            observed_mtime_ns INTEGER NOT NULL,
            last_seen_ns INTEGER NOT NULL,
            last_verified TEXT,
            expires_at TEXT,
            frontmatter_json TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
            entry_id UNINDEXED, body
        );
        CREATE TABLE IF NOT EXISTS memory_chunk_meta (
            chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id TEXT NOT NULL REFERENCES memory_entries(entry_id),
            namespace_id INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            heading TEXT,
            body_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_vec_meta (
            model_id TEXT NOT NULL,
            revision TEXT NOT NULL,
            dim INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_promotions (
            promotion_id TEXT PRIMARY KEY,
            entry_id TEXT NOT NULL,
            created_ns INTEGER NOT NULL,
            state TEXT NOT NULL,
            receipt_json TEXT
        );
        """
    )
    if dimension is not None and not table_exists(connection, "memory_chunks_vec"):
        _create_vector_table(connection, dimension)


def _create_vector_table(connection: sqlite3.Connection, dimension: int) -> None:
    connection.execute(
        "CREATE VIRTUAL TABLE memory_chunks_vec USING vec0("
        "chunk_id INTEGER PRIMARY KEY, namespace_id INTEGER PARTITION KEY, "
        f"embedding FLOAT[{dimension}] distance_metric=cosine)"
    )


def replace_vector_schema(connection: sqlite3.Connection, dimension: int) -> None:
    connection.execute("DROP TABLE IF EXISTS memory_chunks_vec")
    connection.execute("DELETE FROM memory_chunk_meta")
    _create_vector_table(connection, dimension)
    connection.execute("DELETE FROM memory_vec_meta")


def stored_model_identity(connection: sqlite3.Connection) -> MemoryModelIdentity | None:
    row = connection.execute(
        "SELECT model_id, revision, dim FROM memory_vec_meta LIMIT 1"
    ).fetchone()
    if (
        row is None
        or not isinstance(row[0], str)
        or not isinstance(row[1], str)
        or not isinstance(row[2], int)
    ):
        return None
    return MemoryModelIdentity(row[0], row[1], row[2])


def write_model_identity(connection: sqlite3.Connection, identity: MemoryModelIdentity) -> None:
    connection.execute("DELETE FROM memory_vec_meta")
    connection.execute(
        "INSERT INTO memory_vec_meta(model_id, revision, dim) VALUES (?,?,?)",
        (identity.model_id, identity.revision, identity.dimension),
    )


def table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name=?", (name,)
    ).fetchone()
    return row is not None


def base_schema_is_available(connection: sqlite3.Connection) -> bool:
    """Check every non-vector table and column required by read-only memory access."""
    probes = (
        "SELECT namespace_id, scope, scope_id FROM memory_namespaces LIMIT 0",
        "SELECT source_id, binding, last_complete_scan_ns, exclusion_count "
        "FROM memory_source_bindings LIMIT 0",
        "SELECT entry_id, profile, namespace_id, source_id, source_kind, source_path, "
        "source_binding, original_text, content_hash, memory_type, trust_level, visibility, "
        "observed_mtime_ns, last_seen_ns, last_verified, expires_at, frontmatter_json "
        "FROM memory_entries LIMIT 0",
        "SELECT entry_id, body FROM memory_fts LIMIT 0",
        "SELECT chunk_id, entry_id, namespace_id, content_hash, heading, body_hash "
        "FROM memory_chunk_meta LIMIT 0",
        "SELECT model_id, revision, dim FROM memory_vec_meta LIMIT 0",
        "SELECT promotion_id, entry_id, created_ns, state, receipt_json "
        "FROM memory_promotions LIMIT 0",
    )
    try:
        for probe in probes:
            connection.execute(probe)
    except LOADABLE_OPERATIONAL_ERROR as exc:
        code = getattr(exc, "sqlite_errorcode", None)
        if code == sqlite3.SQLITE_ERROR:
            return False
        raise
    return True
