"""Private SQLite storage and incremental import for scoped memory."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.index.store.vectors import (
    LOADABLE_OPERATIONAL_ERROR,
    load_sqlite_vec,
    pack_vector,
)
from agent_practice_docs.memory.identity import memory_entry_id
from agent_practice_docs.memory.sources import MemorySourceScan, scan_memory_sources
from agent_practice_docs.memory.state import (
    memory_state_paths,
    open_memory_connection,
    profile_write_lock,
    state_exists,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.type_defs import JsonValue
    from agent_practice_docs.memory.config import (
        MemoryConfig,
        MemoryProfileConfig,
        MemorySourceConfig,
    )
    from agent_practice_docs.memory.sources import MemorySourceDocument


class MemoryIndexError(RuntimeError):
    """Raised when a derived memory index cannot satisfy its storage contract."""


class MemoryEmbeddingTransport(Protocol):
    """The existing embedding owner as seen by memory storage and retrieval."""

    def is_available(self, *, load: bool) -> bool: ...

    def model_identity(self) -> MemoryModelIdentity: ...

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None: ...

    def embed_query(self, text: str) -> list[float] | None: ...


@dataclass(frozen=True)
class MemoryModelIdentity:
    model_id: str
    revision: str
    dimension: int

    def __post_init__(self) -> None:
        if not self.model_id or not self.revision or self.dimension < 1:
            raise ValueError("memory model identity must have id, revision, and positive dimension")


class DefaultMemoryEmbeddingTransport:
    """Small typed adapter around agent-practice-docs's sole embedding lifecycle."""

    def is_available(self, *, load: bool) -> bool:
        from agent_practice_docs.semantic.embedding import embed

        return embed.is_available(load=load)

    def model_identity(self) -> MemoryModelIdentity:
        from agent_practice_docs.semantic.embedding import embed

        return MemoryModelIdentity(embed.MODEL_ID, embed.model_revision(), embed.DIM)

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        from agent_practice_docs.semantic.embedding import embed

        return embed.embed_documents(texts)

    def embed_query(self, text: str) -> list[float] | None:
        from agent_practice_docs.semantic.embedding import embed

        return embed.embed_query(text)


@dataclass(frozen=True)
class MemoryReindexResult:
    scans: tuple[MemorySourceScan, ...]
    indexed_entries: int
    reused_entries: int
    removed_entries: int
    semantic_degraded_reason: str | None


@dataclass(frozen=True)
class MemoryIndexStatus:
    exists: bool
    entry_count: int
    vector_entry_count: int
    last_complete_scan_ns: int | None
    model: MemoryModelIdentity | None
    configured_source_ids: tuple[str, ...]
    exclusion_count: int
    explanation: str


@dataclass(frozen=True)
class _PreparedDocument:
    profile: str
    document: MemorySourceDocument
    entry_id: str
    namespace_id: int
    binding: str
    chunks: tuple[tuple[str | None, str], ...]
    vectors: tuple[tuple[float, ...], ...] | None


class MemoryIndex:
    """One profile-local derived index. It never writes configured source files."""

    def __init__(self, config: MemoryConfig, profile: MemoryProfileConfig) -> None:
        self.config = config
        self.profile = profile
        self.paths = memory_state_paths(config, profile)

    def status(self) -> MemoryIndexStatus:
        """Inspect existing derived metadata without scanning sources or loading a model."""
        if not state_exists(self.paths):
            return MemoryIndexStatus(
                False,
                0,
                0,
                None,
                None,
                tuple(source.source_id for source in self.profile.sources),
                0,
                "memory index has not been created",
            )
        connection = open_memory_connection(self.paths, writable=False)
        try:
            if not _base_schema_is_available(connection):
                return MemoryIndexStatus(
                    False,
                    0,
                    0,
                    None,
                    None,
                    tuple(source.source_id for source in self.profile.sources),
                    0,
                    "memory index schema is incomplete",
                )
            entry_count = _count(connection, "SELECT COUNT(*) FROM memory_entries")
            vector_entry_count = _count(
                connection,
                "SELECT COUNT(DISTINCT c.entry_id) FROM memory_chunk_meta c "
                "JOIN memory_entries e ON e.entry_id=c.entry_id AND e.content_hash=c.content_hash",
            )
            last_complete = _optional_int(
                connection.execute(
                    "SELECT MAX(last_complete_scan_ns) FROM memory_source_bindings"
                ).fetchone()
            )
            model = _stored_model_identity(connection)
            exclusion_count = _count(
                connection, "SELECT COALESCE(SUM(exclusion_count), 0) FROM memory_source_bindings"
            )
            return MemoryIndexStatus(
                True,
                entry_count,
                vector_entry_count,
                last_complete,
                model,
                tuple(source.source_id for source in self.profile.sources),
                exclusion_count,
                "derived private index is available",
            )
        finally:
            connection.close()

    def reindex(self, embedding: MemoryEmbeddingTransport) -> MemoryReindexResult:
        """Incrementally import declared Markdown sources under the profile write lock."""
        with profile_write_lock(self.paths):
            scans = scan_memory_sources(self.profile.sources)
            semantic_available = embedding.is_available(load=True)
            identity = embedding.model_identity() if semantic_available else None
            connection = open_memory_connection(self.paths, writable=True)
            try:
                load_sqlite_vec(connection)
                _initialize_schema(connection, identity.dimension if identity is not None else None)
                return self._reindex_locked(connection, scans, embedding, identity)
            finally:
                connection.close()

    def _reindex_locked(
        self,
        connection: sqlite3.Connection,
        scans: tuple[MemorySourceScan, ...],
        embedding: MemoryEmbeddingTransport,
        identity: MemoryModelIdentity | None,
    ) -> MemoryReindexResult:
        configured = {source.source_id: source for source in self.profile.sources}
        removed_entries = _remove_unconfigured_sources(connection, configured)
        model_matches = identity is not None and _model_matches(connection, identity)
        rebuild_vectors = identity is not None and not model_matches
        indexed = 0
        reused = 0
        degraded_reason: str | None = None
        staged_vectors_by_source: dict[str, tuple[tuple[float, ...], ...]] = {}
        if identity is None:
            degraded_reason = "embeddings unavailable"
        if rebuild_vectors:
            if identity is None:
                raise MemoryIndexError("model rebuild requires a validated model identity")
            staged = self._prepare_all_for_model_rebuild(scans, connection, embedding)
            if staged is None:
                return MemoryReindexResult(
                    scans,
                    indexed,
                    reused,
                    removed_entries,
                    "embedding failed while rebuilding vectors",
                )
            staged_vectors_by_source = staged
            connection.execute("BEGIN IMMEDIATE")
            try:
                _replace_vector_schema(connection, identity.dimension)
                _write_model_identity(connection, identity)
                for scan in scans:
                    source = configured[scan.source_id]
                    source_result = self._apply_source(
                        connection,
                        source,
                        scan,
                        embedding,
                        identity,
                        force_vectors=True,
                        staged_vectors=staged_vectors_by_source.get(source.source_id),
                        transaction=False,
                    )
                    indexed += source_result[0]
                    reused += source_result[1]
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        else:
            for scan in scans:
                source = configured[scan.source_id]
                source_result = self._apply_source(
                    connection,
                    source,
                    scan,
                    embedding,
                    identity,
                    force_vectors=False,
                    staged_vectors=None,
                )
                indexed += source_result[0]
                reused += source_result[1]
                if source_result[2] is not None:
                    degraded_reason = source_result[2]
        if (
            identity is not None
            and not rebuild_vectors
            and _stored_model_identity(connection) is None
        ):
            _write_model_identity(connection, identity)
        return MemoryReindexResult(scans, indexed, reused, removed_entries, degraded_reason)

    def _prepare_all_for_model_rebuild(
        self,
        scans: Sequence[MemorySourceScan],
        connection: sqlite3.Connection,
        embedding: MemoryEmbeddingTransport,
    ) -> dict[str, tuple[tuple[float, ...], ...]] | None:
        """Probe embeddings before invalidating a prior model's vector table."""
        staged: dict[str, tuple[tuple[float, ...], ...]] = {}
        for scan in scans:
            if not scan.complete:
                return None
        for scan in scans:
            source = _source_for_id(self.profile.sources, scan.source_id)
            namespace_id = _namespace_id(connection, self.profile.name, source)
            documents = _prepare_documents(scan.documents, self.profile.name, namespace_id, source)
            vectors = _embed_prepared(documents, embedding)
            if vectors is None:
                return None
            staged[source.source_id] = vectors
        return staged

    def _apply_source(
        self,
        connection: sqlite3.Connection,
        source: MemorySourceConfig,
        scan: MemorySourceScan,
        embedding: MemoryEmbeddingTransport,
        identity: MemoryModelIdentity | None,
        *,
        force_vectors: bool,
        staged_vectors: tuple[tuple[float, ...], ...] | None,
        transaction: bool = True,
    ) -> tuple[int, int, str | None]:
        binding = source_binding(source)
        old_binding = _stored_binding(connection, source.source_id)
        binding_changed = old_binding is not None and old_binding != binding
        if binding_changed and not scan.complete:
            return 0, 0, None
        namespace_id = _namespace_id(connection, self.profile.name, source)
        prepared = _prepare_documents(scan.documents, self.profile.name, namespace_id, source)
        changed = tuple(
            item
            for item in prepared
            if _entry_changed(connection, item, force_vectors, require_vectors=identity is not None)
        )
        vectors: tuple[tuple[float, ...], ...] | None = ()
        degraded: str | None = None
        if staged_vectors is not None:
            vectors = staged_vectors
        elif changed and identity is not None:
            vectors = _embed_prepared(changed, embedding)
            if vectors is None:
                degraded = f"embedding failed for source {source.source_id}"
        elif changed:
            vectors = None
        if transaction:
            connection.execute("BEGIN IMMEDIATE")
        try:
            if binding_changed:
                _delete_source_entries(connection, source.source_id)
            _upsert_binding(connection, source, binding, scan)
            vector_offset = 0
            for item in prepared:
                if item not in changed:
                    continue
                vector_chunks: tuple[tuple[float, ...], ...] | None = None
                if vectors is not None:
                    vector_chunks = vectors[vector_offset : vector_offset + len(item.chunks)]
                    vector_offset += len(item.chunks)
                _upsert_entry(connection, item)
                if vector_chunks is not None:
                    _replace_entry_vectors(connection, item, vector_chunks)
            if scan.complete:
                current_ids = {item.entry_id for item in prepared}
                _delete_missing_entries(connection, source.source_id, current_ids)
            if transaction:
                connection.commit()
        except Exception:
            if transaction:
                connection.rollback()
            raise
        reused = len(prepared) - len(changed)
        return len(changed), reused, degraded


def _initialize_schema(connection: sqlite3.Connection, dimension: int | None) -> None:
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
    if dimension is not None and not _table_exists(connection, "memory_chunks_vec"):
        _create_vector_table(connection, dimension)


def _create_vector_table(connection: sqlite3.Connection, dimension: int) -> None:
    connection.execute(
        "CREATE VIRTUAL TABLE memory_chunks_vec USING vec0("
        "chunk_id INTEGER PRIMARY KEY, namespace_id INTEGER PARTITION KEY, "
        f"embedding FLOAT[{dimension}] distance_metric=cosine)"
    )


def _replace_vector_schema(connection: sqlite3.Connection, dimension: int) -> None:
    connection.execute("DROP TABLE IF EXISTS memory_chunks_vec")
    connection.execute("DELETE FROM memory_chunk_meta")
    _create_vector_table(connection, dimension)
    connection.execute("DELETE FROM memory_vec_meta")


def _model_matches(connection: sqlite3.Connection, identity: MemoryModelIdentity) -> bool:
    stored = _stored_model_identity(connection)
    return stored == identity


def _stored_model_identity(connection: sqlite3.Connection) -> MemoryModelIdentity | None:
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


def _write_model_identity(connection: sqlite3.Connection, identity: MemoryModelIdentity) -> None:
    connection.execute("DELETE FROM memory_vec_meta")
    connection.execute(
        "INSERT INTO memory_vec_meta(model_id, revision, dim) VALUES (?,?,?)",
        (identity.model_id, identity.revision, identity.dimension),
    )


def _namespace_id(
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


def _prepare_documents(
    documents: Sequence[MemorySourceDocument],
    profile_name: str,
    namespace_id: int,
    source: MemorySourceConfig,
) -> tuple[_PreparedDocument, ...]:
    binding = source_binding(source)
    return tuple(
        _PreparedDocument(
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


def _embed_prepared(
    prepared: Sequence[_PreparedDocument], embedding: MemoryEmbeddingTransport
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


def _entry_changed(
    connection: sqlite3.Connection,
    item: _PreparedDocument,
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


def _upsert_entry(connection: sqlite3.Connection, item: _PreparedDocument) -> None:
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


def _replace_entry_vectors(
    connection: sqlite3.Connection,
    item: _PreparedDocument,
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


def _remove_unconfigured_sources(
    connection: sqlite3.Connection, configured: dict[str, MemorySourceConfig]
) -> int:
    rows = connection.execute("SELECT source_id FROM memory_source_bindings").fetchall()
    removed = 0
    connection.execute("BEGIN IMMEDIATE")
    try:
        for row in rows:
            source_id = row[0]
            if isinstance(source_id, str) and source_id not in configured:
                removed += _delete_source_entries(connection, source_id)
                connection.execute(
                    "DELETE FROM memory_source_bindings WHERE source_id=?", (source_id,)
                )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return removed


def _delete_source_entries(connection: sqlite3.Connection, source_id: str) -> int:
    rows = connection.execute(
        "SELECT entry_id FROM memory_entries WHERE source_id=?", (source_id,)
    ).fetchall()
    for row in rows:
        if isinstance(row[0], str):
            _delete_entry(connection, row[0])
    return len(rows)


def _delete_missing_entries(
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
        if isinstance(row[0], int) and _table_exists(connection, "memory_chunks_vec"):
            connection.execute("DELETE FROM memory_chunks_vec WHERE chunk_id=?", (row[0],))
    connection.execute("DELETE FROM memory_chunk_meta WHERE entry_id=?", (entry_id,))
    connection.execute("DELETE FROM memory_fts WHERE entry_id=?", (entry_id,))
    connection.execute("DELETE FROM memory_entries WHERE entry_id=?", (entry_id,))


def _stored_binding(connection: sqlite3.Connection, source_id: str) -> str | None:
    row = connection.execute(
        "SELECT binding FROM memory_source_bindings WHERE source_id=?", (source_id,)
    ).fetchone()
    return row[0] if row is not None and isinstance(row[0], str) else None


def _upsert_binding(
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


def _source_for_id(sources: Sequence[MemorySourceConfig], source_id: str) -> MemorySourceConfig:
    for source in sources:
        if source.source_id == source_id:
            return source
    raise MemoryIndexError(f"configured source disappeared during reindex: {source_id}")


def _metadata_string(metadata: dict[str, JsonValue], key: str) -> str | None:
    value = metadata.get(key)
    return value if isinstance(value, str) else None


def _body_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name=?", (name,)
    ).fetchone()
    return row is not None


def _base_schema_is_available(connection: sqlite3.Connection) -> bool:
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


def _count(connection: sqlite3.Connection, query: str) -> int:
    row = connection.execute(query).fetchone()
    return row[0] if row is not None and isinstance(row[0], int) else 0


def _optional_int(row: tuple[object, ...] | None) -> int | None:
    if row is None or not isinstance(row[0], int):
        return None
    return row[0]
