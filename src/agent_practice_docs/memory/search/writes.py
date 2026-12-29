"""Prepare source documents and write their entries, chunks, vectors and bindings."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.index.store.vectors import pack_vector
from agent_practice_docs.memory.identity import memory_entry_id
from agent_practice_docs.memory.search.schema import table_exists

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Sequence

    from agent_practice_docs.core.type_defs import JsonValue
    from agent_practice_docs.memory.config import MemorySourceConfig
    from agent_practice_docs.memory.search.transport import MemoryEmbeddingTransport
    from agent_practice_docs.memory.sources import MemorySourceDocument, MemorySourceScan


class MemoryIndexError(RuntimeError):
    """Raised when a derived memory index cannot satisfy its storage contract."""


@dataclass(frozen=True)
class PreparedDocument:
    profile: str
    document: MemorySourceDocument
    entry_id: str
    namespace_id: int
    binding: str
    chunks: tuple[tuple[str | None, str], ...]
    vectors: tuple[tuple[float, ...], ...] | None


def namespace_id(
    connection: sqlite3.Connection, profile_name: str, source: MemorySourceConfig
) -> int:
    scope_id = profile_name if source.scope == "user" else source.repo_id
    if scope_id is None:
        raise MemoryIndexError("repo-scoped source lacks a repository identity")
    connection.execute(
        "INSERT OR IGNORE INTO memory_namespaces(scope, scope_id) VALUES (?,?)",
        (source.scope, scope_id),
    )
    row = connection.execute(
        "SELECT namespace_id FROM memory_namespaces WHERE scope=? AND scope_id=?",
        (source.scope, scope_id),
    ).fetchone()
    if row is None or not isinstance(row[0], int):
        raise MemoryIndexError("memory namespace could not be resolved")
    return row[0]


def prepare_documents(
    documents: Sequence[MemorySourceDocument],
    profile_name: str,
    namespace_id: int,
    source: MemorySourceConfig,
) -> tuple[PreparedDocument, ...]:
    binding = source_binding(source)
    return tuple(
        PreparedDocument(
            profile=profile_name,
            document=document,
            entry_id=memory_entry_id(profile_name, source.source_id, document.relative_path),
            namespace_id=namespace_id,
            binding=binding,
            chunks=tuple(chunk_doc(document.body)),
            vectors=None,
        )
        for document in documents
    )


def embed_prepared(
    prepared: Sequence[PreparedDocument], embedding: MemoryEmbeddingTransport
) -> tuple[tuple[float, ...], ...] | None:
    texts = [text for item in prepared for _heading, text in item.chunks]
    vectors = embedding.embed_documents(texts)
    if vectors is None or len(vectors) != len(texts):
        return None
    identity = embedding.model_identity()
    converted: list[tuple[float, ...]] = []
    for vector in vectors:
        if len(vector) != identity.dimension:
            return None
        converted.append(tuple(vector))
    return tuple(converted)


def entry_changed(
    connection: sqlite3.Connection,
    item: PreparedDocument,
    force_vectors: bool,
    *,
    require_vectors: bool,
) -> bool:
    row = connection.execute(
        "SELECT content_hash, source_binding FROM memory_entries WHERE entry_id=?", (item.entry_id,)
    ).fetchone()
    if row is None:
        return True
    if force_vectors or row[0] != item.document.content_hash or row[1] != item.binding:
        return True
    if not require_vectors:
        return False
    vector = connection.execute(
        "SELECT 1 FROM memory_chunk_meta WHERE entry_id=? AND content_hash=? LIMIT 1",
        (item.entry_id, item.document.content_hash),
    ).fetchone()
    return vector is None


def upsert_entry(connection: sqlite3.Connection, item: PreparedDocument) -> None:
    metadata = item.document.frontmatter
    metadata_object = metadata if isinstance(metadata, dict) else {}
    memory_type = _metadata_string(metadata_object, "type") or "raw"
    last_verified = _metadata_string(metadata_object, "last_verified")
    expires_at = _metadata_string(metadata_object, "expires_at")
    now = time.time_ns()
    connection.execute("DELETE FROM memory_fts WHERE entry_id=?", (item.entry_id,))
    connection.execute(
        """INSERT INTO memory_entries(
             entry_id, profile, namespace_id, source_id, source_kind, source_path, source_binding,
             original_text, content_hash, memory_type, trust_level, visibility, observed_mtime_ns,
             last_seen_ns, last_verified, expires_at, frontmatter_json
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(entry_id) DO UPDATE SET
             namespace_id=excluded.namespace_id, source_id=excluded.source_id,
             source_kind=excluded.source_kind, source_path=excluded.source_path,
             source_binding=excluded.source_binding, original_text=excluded.original_text,
             content_hash=excluded.content_hash, memory_type=excluded.memory_type,
             trust_level=excluded.trust_level, visibility=excluded.visibility,
             observed_mtime_ns=excluded.observed_mtime_ns, last_seen_ns=excluded.last_seen_ns,
             last_verified=excluded.last_verified, expires_at=excluded.expires_at,
             frontmatter_json=excluded.frontmatter_json""",
        (
            item.entry_id,
            item.profile,
            item.namespace_id,
            item.document.source_id,
            item.document.source_kind,
            item.document.relative_path,
            item.binding,
            item.document.original_text,
            item.document.content_hash,
            memory_type,
            "raw",
            "private",
            item.document.observed_mtime_ns,
            now,
            last_verified,
            expires_at,
            json.dumps(metadata_object, ensure_ascii=False, sort_keys=True),
        ),
    )
    connection.execute(
        "INSERT INTO memory_fts(entry_id, body) VALUES (?,?)", (item.entry_id, item.document.body)
    )


def replace_entry_vectors(
    connection: sqlite3.Connection,
    item: PreparedDocument,
    vectors: Sequence[tuple[float, ...]],
) -> None:
    chunk_rows = connection.execute(
        "SELECT chunk_id FROM memory_chunk_meta WHERE entry_id=?", (item.entry_id,)
    ).fetchall()
    for row in chunk_rows:
        if isinstance(row[0], int):
            connection.execute("DELETE FROM memory_chunks_vec WHERE chunk_id=?", (row[0],))
    connection.execute("DELETE FROM memory_chunk_meta WHERE entry_id=?", (item.entry_id,))
    if len(vectors) != len(item.chunks):
        raise MemoryIndexError("prepared vector count does not match memory chunks")
    for (heading, text), vector in zip(item.chunks, vectors, strict=True):
        cursor = connection.execute(
            "INSERT INTO memory_chunk_meta(entry_id, namespace_id, content_hash, heading, body_hash) "
            "VALUES (?,?,?,?,?)",
            (
                item.entry_id,
                item.namespace_id,
                item.document.content_hash,
                heading,
                _body_hash(text),
            ),
        )
        chunk_id = cursor.lastrowid
        if not isinstance(chunk_id, int):
            raise MemoryIndexError("memory chunk insert did not return an integer id")
        connection.execute(
            "INSERT INTO memory_chunks_vec(chunk_id, namespace_id, embedding) VALUES (?,?,?)",
            (chunk_id, item.namespace_id, pack_vector(vector)),
        )


def remove_unconfigured_sources(
    connection: sqlite3.Connection, configured: dict[str, MemorySourceConfig]
) -> int:
    rows = connection.execute("SELECT source_id FROM memory_source_bindings").fetchall()
    removed = 0
    connection.execute("BEGIN IMMEDIATE")
    try:
        for row in rows:
            source_id = row[0]
            if isinstance(source_id, str) and source_id not in configured:
                removed += delete_source_entries(connection, source_id)
                connection.execute(
                    "DELETE FROM memory_source_bindings WHERE source_id=?", (source_id,)
                )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return removed


def delete_source_entries(connection: sqlite3.Connection, source_id: str) -> int:
    rows = connection.execute(
        "SELECT entry_id FROM memory_entries WHERE source_id=?", (source_id,)
    ).fetchall()
    for row in rows:
        if isinstance(row[0], str):
            _delete_entry(connection, row[0])
    return len(rows)


def delete_missing_entries(
    connection: sqlite3.Connection, source_id: str, current_ids: set[str]
) -> None:
    rows = connection.execute(
        "SELECT entry_id FROM memory_entries WHERE source_id=?", (source_id,)
    ).fetchall()
    for row in rows:
        if isinstance(row[0], str) and row[0] not in current_ids:
            _delete_entry(connection, row[0])


def _delete_entry(connection: sqlite3.Connection, entry_id: str) -> None:
    for row in connection.execute(
        "SELECT chunk_id FROM memory_chunk_meta WHERE entry_id=?", (entry_id,)
    ):
        if isinstance(row[0], int) and table_exists(connection, "memory_chunks_vec"):
            connection.execute("DELETE FROM memory_chunks_vec WHERE chunk_id=?", (row[0],))
    connection.execute("DELETE FROM memory_chunk_meta WHERE entry_id=?", (entry_id,))
    connection.execute("DELETE FROM memory_fts WHERE entry_id=?", (entry_id,))
    connection.execute("DELETE FROM memory_entries WHERE entry_id=?", (entry_id,))


def stored_binding(connection: sqlite3.Connection, source_id: str) -> str | None:
    row = connection.execute(
        "SELECT binding FROM memory_source_bindings WHERE source_id=?", (source_id,)
    ).fetchone()
    return row[0] if row is not None and isinstance(row[0], str) else None


def upsert_binding(
    connection: sqlite3.Connection, source: MemorySourceConfig, binding: str, scan: MemorySourceScan
) -> None:
    completed_at = time.time_ns() if scan.complete else None
    connection.execute(
        """INSERT INTO memory_source_bindings(source_id, binding, last_complete_scan_ns, exclusion_count)
           VALUES (?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET
           binding=excluded.binding,
           last_complete_scan_ns=COALESCE(excluded.last_complete_scan_ns,
                                          memory_source_bindings.last_complete_scan_ns),
           exclusion_count=excluded.exclusion_count""",
        (source.source_id, binding, completed_at, len(scan.diagnostics)),
    )


def source_binding(source: MemorySourceConfig) -> str:
    parts = (
        source.source_id,
        source.source_kind,
        source.scope,
        str(source.root),
        source.repo_id or "",
    )
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _metadata_string(metadata: dict[str, JsonValue], key: str) -> str | None:
    value = metadata.get(key)
    return value if isinstance(value, str) else None


def _body_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
