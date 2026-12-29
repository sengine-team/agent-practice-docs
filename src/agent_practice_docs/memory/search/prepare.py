"""Chunk and embed scanned documents before they are written."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.memory.identity import memory_entry_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.memory.config import MemorySourceConfig
    from agent_practice_docs.memory.search.transport import MemoryEmbeddingTransport
    from agent_practice_docs.memory.sources import MemorySourceDocument
from agent_practice_docs.memory.search.writes import source_binding


@dataclass(frozen=True)
class PreparedDocument:
    profile: str
    document: MemorySourceDocument
    entry_id: str
    namespace_id: int
    binding: str
    chunks: tuple[tuple[str | None, str], ...]
    vectors: tuple[tuple[float, ...], ...] | None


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
