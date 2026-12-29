"""Write scanned memory sources into an open index."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.memory.search.prepare import embed_prepared, prepare_documents
from agent_practice_docs.memory.search.schema import (
    replace_vector_schema,
    write_model_identity,
)
from agent_practice_docs.memory.search.writes import (
    MemoryIndexError,
    delete_missing_entries,
    delete_source_entries,
    entry_changed,
    namespace_id,
    replace_entry_vectors,
    source_binding,
    stored_binding,
    upsert_binding,
    upsert_entry,
)

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Generator, Sequence

    from agent_practice_docs.memory.config import (
        MemoryProfileConfig,
        MemorySourceConfig,
    )
    from agent_practice_docs.memory.search.prepare import PreparedDocument
    from agent_practice_docs.memory.search.transport import (
        MemoryEmbeddingTransport,
        MemoryModelIdentity,
    )
    from agent_practice_docs.memory.sources import MemorySourceScan


Vectors = tuple[tuple[float, ...], ...]


@dataclass(frozen=True)
class MemoryReindexResult:
    scans: tuple[MemorySourceScan, ...]
    indexed_entries: int
    reused_entries: int
    removed_entries: int
    semantic_degraded_reason: str | None


@dataclass(frozen=True)
class SourceResult:
    indexed: int
    reused: int
    degraded_reason: str | None


def reindex_result(
    scans: tuple[MemorySourceScan, ...],
    results: Sequence[SourceResult],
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


@contextmanager
def transaction(connection: sqlite3.Connection) -> Generator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def source_for_id(sources: Sequence[MemorySourceConfig], source_id: str) -> MemorySourceConfig:
    for source in sources:
        if source.source_id == source_id:
            return source
    raise MemoryIndexError(f"configured source disappeared during reindex: {source_id}")


@dataclass(frozen=True)
class Writer:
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
        with transaction(self.connection):
            replace_vector_schema(self.connection, self.identity.dimension)
            write_model_identity(self.connection, self.identity)
            results = [
                self.apply_source(
                    source_for_id(self.profile.sources, scan.source_id),
                    scan,
                    staged_vectors=staged[scan.source_id],
                )
                for scan in scans
            ]
        return reindex_result(scans, results, removed, None)

    def _stage(self, scans: Sequence[MemorySourceScan]) -> dict[str, Vectors] | None:
        """Probe embeddings before invalidating a prior model's vector table."""
        if not all(scan.complete for scan in scans):
            return None
        staged: dict[str, Vectors] = {}
        for scan in scans:
            source = source_for_id(self.profile.sources, scan.source_id)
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
        staged_vectors: Vectors | None = None,
    ) -> SourceResult:
        """Write one source's changes.

        Staged vectors mean a model rebuild: every entry is rewritten inside the caller's
        transaction. Otherwise only changed entries are embedded, in a transaction of its own.
        """
        binding = source_binding(source)
        old_binding = stored_binding(self.connection, source.source_id)
        binding_changed = old_binding is not None and old_binding != binding
        if binding_changed and not scan.complete:
            return SourceResult(0, 0, None)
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
        with transaction(self.connection) if own else nullcontext():
            if binding_changed:
                delete_source_entries(self.connection, source.source_id)
            upsert_binding(self.connection, source, binding, scan)
            self._write_entries(changed, vectors)
            if scan.complete:
                current_ids = {item.entry_id for item in prepared}
                delete_missing_entries(self.connection, source.source_id, current_ids)
        return SourceResult(len(changed), len(prepared) - len(changed), degraded)

    def _embed_changed(
        self, source: MemorySourceConfig, changed: tuple[PreparedDocument, ...]
    ) -> tuple[Vectors | None, str | None]:
        if not changed:
            return (), None
        if self.identity is None:
            return None, None
        vectors = embed_prepared(changed, self.embedding)
        if vectors is None:
            return None, f"embedding failed for source {source.source_id}"
        return vectors, None

    def _write_entries(
        self, changed: tuple[PreparedDocument, ...], vectors: Vectors | None
    ) -> None:
        offset = 0
        for item in changed:
            upsert_entry(self.connection, item)
            if vectors is not None:
                chunks = vectors[offset : offset + len(item.chunks)]
                offset += len(item.chunks)
                replace_entry_vectors(self.connection, item, chunks)
