"""The embedding boundary memory storage and retrieval share."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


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
