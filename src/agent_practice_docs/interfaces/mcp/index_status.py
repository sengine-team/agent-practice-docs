"""Describe the index a repository's tools have published, for the ``status`` tool."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.workflows.documents.checks import list_issues

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.index.indexer import Index
    from agent_practice_docs.index.store.backend import RetrievalReport
    from agent_practice_docs.interfaces.mcp.tool_contract import McpObject


@dataclass(frozen=True)
class SemanticHealth:
    embeddings_available: bool
    vector_count: int
    model_id: str | None
    revision: str | None


@dataclass(frozen=True)
class PublishedIndex:
    """An index and its database health, published together so a status never mixes two."""

    index: Index
    health: SemanticHealth


def read_semantic_health(db_path: Path) -> SemanticHealth:
    """Load semantic health only after an index tool has actually been called."""
    from agent_practice_docs.index.store.db_health import read_semantic_index_health

    health = read_semantic_index_health(db_path)
    return SemanticHealth(
        embeddings_available=health.embeddings_available,
        vector_count=health.vector_count,
        model_id=health.model_id,
        revision=health.revision,
    )


def semantic_error() -> str | None:
    """The last serving trouble in this process, else the one the daemon recorded."""
    from agent_practice_docs.semantic.embedding import embed

    marker_error = daemon_names.read_semantic_error()
    return embed.last_serving_fallback() or marker_error


def backend_name(index: Index) -> str:
    return "hybrid" if type(index.backend).__name__ == "HybridBackend" else "lexical"


def status_payload(
    published: PublishedIndex, *, last_search: RetrievalReport | None, error: str | None
) -> McpObject:
    from agent_practice_docs.semantic.embedding import embed

    index, health = published.index, published.health
    return {
        "node_count": len(index.graph.nodes),
        "edge_count": len(index.graph.edges),
        "issue_count": len(list_issues(index)),
        "reindexed_at": index.reindexed_at,
        "backend": backend_name(index),
        "last_query_backend": None if last_search is None else last_search.backend,
        "embeddings_available": health.embeddings_available,
        "vector_count": health.vector_count,
        "model_id": health.model_id,
        "revision": health.revision,
        "device": embed.model_device(),
        "semantic_error": error,
        **embed.semantic_search_configuration(),
    }
