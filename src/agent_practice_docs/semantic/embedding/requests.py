"""Answer the embedding daemon's operations."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.type_defs import is_list
from agent_practice_docs.semantic.provider import RerankingEmbeddingProvider

if TYPE_CHECKING:
    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.embedding.residency import ModelHost


def answer(message: JsonObject, host: ModelHost) -> JsonObject:
    """Run the operation *message* names on *host* and return the reply."""
    op = message.get("op")
    if op == "status":
        # A pure read, safe at any poll rate: only ``ensure`` and the embed ops load the model.
        return {"ok": True, "result": host.snapshot()}
    if op == "ensure":
        # Start a load without waiting for it. Callers then poll ``status``.
        host.start_loading()
        return {"ok": True, "result": host.snapshot()}
    if op == "shutdown":
        return {"ok": True, "result": {"stopping": True}}
    if op in {"embed_query", "embed_documents"} and not host.configuration.supports_embeddings:
        raise ValueError("embedding operations are unavailable for this daemon configuration")
    if op == "embed_query":
        return _embed_query(message, host)
    if op == "embed_documents":
        texts = _texts(message.get("texts"), "embed_documents texts must be a string list")
        return host.answer(lambda: host.provider.embed_documents(texts))
    if op == "rerank" and host.configuration.supports_rerank:
        return _rerank(message, host)
    raise ValueError(f"unknown embedding daemon operation: {op!r}")


def _embed_query(message: JsonObject, host: ModelHost) -> JsonObject:
    text = message.get("text")
    if not isinstance(text, str):
        raise TypeError("embed_query text must be a string")
    return host.answer(lambda: host.provider.embed_query(text))


def _rerank(message: JsonObject, host: ModelHost) -> JsonObject:
    provider = host.provider
    if not isinstance(provider, RerankingEmbeddingProvider):
        raise RuntimeError("experimental rerank configuration lacks a reranking provider")
    problem = "rerank requires a query string and document string list"
    query = message.get("query")
    if not isinstance(query, str):
        raise TypeError(problem)
    documents = _texts(message.get("documents"), problem)
    return host.answer(lambda: provider.rerank(query, documents))


def _texts(value: object, problem: str) -> list[str]:
    if not is_list(value) or not all(isinstance(item, str) for item in value):
        raise TypeError(problem)
    return cast("list[str]", value)
