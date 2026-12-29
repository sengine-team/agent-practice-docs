"""Private SQLite storage and incremental import for scoped memory."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.vectors import load_sqlite_vec
from agent_practice_docs.memory.search.schema import (
    base_schema_is_available,
    initialize_schema,
    stored_model_identity,
    write_model_identity,
)
from agent_practice_docs.memory.search.transport import (
    DefaultMemoryEmbeddingTransport,
    MemoryEmbeddingTransport,
    MemoryModelIdentity,
)
from agent_practice_docs.memory.search.writer import MemoryReindexResult, Writer, reindex_result
from agent_practice_docs.memory.search.writes import (
    MemoryIndexError,
    remove_unconfigured_sources,
    source_binding,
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

    from agent_practice_docs.memory.config import (
        MemoryConfig,
        MemoryProfileConfig,
    )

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
                    Writer(self.profile, connection, embedding, identity), scans
                )
            finally:
                connection.close()

    def _reindex_locked(
        self, writer: Writer, scans: tuple[MemorySourceScan, ...]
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
        return reindex_result(scans, results, removed, degraded[-1] if degraded else None)


def _count(connection: sqlite3.Connection, query: str) -> int:
    row = connection.execute(query).fetchone()
    return row[0] if row is not None and isinstance(row[0], int) else 0


def _optional_int(row: tuple[object, ...] | None) -> int | None:
    if row is None or not isinstance(row[0], int):
        return None
    return row[0]
