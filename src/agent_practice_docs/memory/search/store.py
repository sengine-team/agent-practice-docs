"""Private SQLite storage and incremental import for scoped memory."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.vectors import load_sqlite_vec
from agent_practice_docs.memory.search.schema import (
    base_schema_is_available,
    initialize_schema,
    replace_vector_schema,
    stored_model_identity,
    write_model_identity,
)
from agent_practice_docs.memory.search.transport import (
    DefaultMemoryEmbeddingTransport,
    MemoryEmbeddingTransport,
    MemoryModelIdentity,
)
from agent_practice_docs.memory.search.writes import (
    MemoryIndexError,
    delete_missing_entries,
    delete_source_entries,
    embed_prepared,
    entry_changed,
    namespace_id,
    prepare_documents,
    remove_unconfigured_sources,
    replace_entry_vectors,
    source_binding,
    stored_binding,
    upsert_binding,
    upsert_entry,
)
from agent_practice_docs.memory.sources import MemorySourceScan, scan_memory_sources
from agent_practice_docs.memory.state import (
    memory_state_paths,
    open_memory_connection,
    profile_write_lock,
    state_exists,
)

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Generator, Sequence

    from agent_practice_docs.memory.config import (
        MemoryConfig,
        MemoryProfileConfig,
        MemorySourceConfig,
    )
    from agent_practice_docs.memory.search.writes import PreparedDocument

__all__ = [
    "DefaultMemoryEmbeddingTransport",
    "MemoryEmbeddingTransport",
    "MemoryIndex",
    "MemoryIndexError",
    "MemoryIndexStatus",
    "MemoryModelIdentity",
    "MemoryReindexResult",
    "source_binding",
]

_Vectors = tuple[tuple[float, ...], ...]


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
class _SourceResult:
    indexed: int
    reused: int
    degraded_reason: str | None


class MemoryIndex:
    """One profile-local derived index. It never writes configured source files."""

    def __init__(self, config: MemoryConfig, profile: MemoryProfileConfig) -> None:
        self.config = config
        self.profile = profile
        self.paths = memory_state_paths(config, profile)

    def status(self) -> MemoryIndexStatus:
        """Inspect existing derived metadata without scanning sources or loading a model."""
        if not state_exists(self.paths):
            return self._unavailable("memory index has not been created")
        connection = open_memory_connection(self.paths, writable=False)
        try:
            if not base_schema_is_available(connection):
                return self._unavailable("memory index schema is incomplete")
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
            model = stored_model_identity(connection)
            exclusion_count = _count(
                connection, "SELECT COALESCE(SUM(exclusion_count), 0) FROM memory_source_bindings"
            )
            return MemoryIndexStatus(
                True,
                entry_count,
                vector_entry_count,
                last_complete,
                model,
                self._source_ids(),
                exclusion_count,
                "derived private index is available",
            )
        finally:
            connection.close()

    def _source_ids(self) -> tuple[str, ...]:
        return tuple(source.source_id for source in self.profile.sources)

    def _unavailable(self, explanation: str) -> MemoryIndexStatus:
        return MemoryIndexStatus(False, 0, 0, None, None, self._source_ids(), 0, explanation)

    def reindex(self, embedding: MemoryEmbeddingTransport) -> MemoryReindexResult:
        """Incrementally import declared Markdown sources under the profile write lock."""
        with profile_write_lock(self.paths):
            scans = scan_memory_sources(self.profile.sources)
            semantic_available = embedding.is_available(load=True)
            identity = embedding.model_identity() if semantic_available else None
            connection = open_memory_connection(self.paths, writable=True)
            try:
                load_sqlite_vec(connection)
                initialize_schema(connection, identity.dimension if identity is not None else None)
                return self._reindex_locked(
                    _Writer(self.profile, connection, embedding, identity), scans
                )
            finally:
                connection.close()

    def _reindex_locked(
        self, writer: _Writer, scans: tuple[MemorySourceScan, ...]
    ) -> MemoryReindexResult:
        configured = {source.source_id: source for source in self.profile.sources}
        removed = remove_unconfigured_sources(writer.connection, configured)
        identity = writer.identity
        if identity is not None and stored_model_identity(writer.connection) != identity:
            return writer.rebuild(scans, removed)
        results = [writer.apply_source(configured[scan.source_id], scan) for scan in scans]
        if identity is not None and stored_model_identity(writer.connection) is None:
            write_model_identity(writer.connection, identity)
        degraded = [r.degraded_reason for r in results if r.degraded_reason is not None]
        if identity is None:
            degraded = degraded or ["embeddings unavailable"]
        return _reindex_result(scans, results, removed, degraded[-1] if degraded else None)


def _reindex_result(
    scans: tuple[MemorySourceScan, ...],
    results: Sequence[_SourceResult],
    removed: int,
    degraded_reason: str | None,
) -> MemoryReindexResult:
    return MemoryReindexResult(
        scans,
        sum(result.indexed for result in results),
        sum(result.reused for result in results),
        removed,
        degraded_reason,
    )


@dataclass(frozen=True)
class _Writer:
    """One locked reindex pass: the connection and embedding every source is applied with."""

    profile: MemoryProfileConfig
    connection: sqlite3.Connection
    embedding: MemoryEmbeddingTransport
    identity: MemoryModelIdentity | None

    def rebuild(self, scans: tuple[MemorySourceScan, ...], removed: int) -> MemoryReindexResult:
        """Replace the vector table for a new model, all sources in one transaction."""
        if self.identity is None:
            raise MemoryIndexError("model rebuild requires a validated model identity")
        staged = self._stage(scans)
        if staged is None:
            return MemoryReindexResult(
                scans, 0, 0, removed, "embedding failed while rebuilding vectors"
            )
        with _transaction(self.connection):
            replace_vector_schema(self.connection, self.identity.dimension)
            write_model_identity(self.connection, self.identity)
            results = [
                self.apply_source(
                    _source_for_id(self.profile.sources, scan.source_id),
                    scan,
                    staged_vectors=staged[scan.source_id],
                )
                for scan in scans
            ]
        return _reindex_result(scans, results, removed, None)

    def _stage(self, scans: Sequence[MemorySourceScan]) -> dict[str, _Vectors] | None:
        """Probe embeddings before invalidating a prior model's vector table."""
        if not all(scan.complete for scan in scans):
            return None
        staged: dict[str, _Vectors] = {}
        for scan in scans:
            source = _source_for_id(self.profile.sources, scan.source_id)
            vectors = embed_prepared(self._prepare(source, scan), self.embedding)
            if vectors is None:
                return None
            staged[source.source_id] = vectors
        return staged

    def _prepare(
        self, source: MemorySourceConfig, scan: MemorySourceScan
    ) -> tuple[PreparedDocument, ...]:
        source_namespace = namespace_id(self.connection, self.profile.name, source)
        return prepare_documents(scan.documents, self.profile.name, source_namespace, source)

    def apply_source(
        self,
        source: MemorySourceConfig,
        scan: MemorySourceScan,
        *,
        staged_vectors: _Vectors | None = None,
    ) -> _SourceResult:
        """Write one source's changes.

        Staged vectors mean a model rebuild: every entry is rewritten inside the caller's
        transaction. Otherwise only changed entries are embedded, in a transaction of its own.
        """
        binding = source_binding(source)
        old_binding = stored_binding(self.connection, source.source_id)
        binding_changed = old_binding is not None and old_binding != binding
        if binding_changed and not scan.complete:
            return _SourceResult(0, 0, None)
        prepared = self._prepare(source, scan)
        changed = tuple(
            item
            for item in prepared
            if entry_changed(
                self.connection,
                item,
                staged_vectors is not None,
                require_vectors=self.identity is not None,
            )
        )
        vectors, degraded = (
            (staged_vectors, None)
            if staged_vectors is not None
            else self._embed_changed(source, changed)
        )
        own = staged_vectors is None
        with _transaction(self.connection) if own else nullcontext():
            if binding_changed:
                delete_source_entries(self.connection, source.source_id)
            upsert_binding(self.connection, source, binding, scan)
            self._write_entries(changed, vectors)
            if scan.complete:
                current_ids = {item.entry_id for item in prepared}
                delete_missing_entries(self.connection, source.source_id, current_ids)
        return _SourceResult(len(changed), len(prepared) - len(changed), degraded)

    def _embed_changed(
        self, source: MemorySourceConfig, changed: tuple[PreparedDocument, ...]
    ) -> tuple[_Vectors | None, str | None]:
        if not changed:
            return (), None
        if self.identity is None:
            return None, None
        vectors = embed_prepared(changed, self.embedding)
        if vectors is None:
            return None, f"embedding failed for source {source.source_id}"
        return vectors, None

    def _write_entries(
        self, changed: tuple[PreparedDocument, ...], vectors: _Vectors | None
    ) -> None:
        offset = 0
        for item in changed:
            upsert_entry(self.connection, item)
            if vectors is not None:
                chunks = vectors[offset : offset + len(item.chunks)]
                offset += len(item.chunks)
                replace_entry_vectors(self.connection, item, chunks)


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Generator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def _source_for_id(sources: Sequence[MemorySourceConfig], source_id: str) -> MemorySourceConfig:
    for source in sources:
        if source.source_id == source_id:
            return source
    raise MemoryIndexError(f"configured source disappeared during reindex: {source_id}")


def _count(connection: sqlite3.Connection, query: str) -> int:
    row = connection.execute(query).fetchone()
    return row[0] if row is not None and isinstance(row[0], int) else 0


def _optional_int(row: tuple[object, ...] | None) -> int | None:
    if row is None or not isinstance(row[0], int):
        return None
    return row[0]
