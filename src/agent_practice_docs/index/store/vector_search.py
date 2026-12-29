"""Score documents by vector similarity to a query."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.core.search_budget import SearchDeadlineExceeded
from agent_practice_docs.index.store.vectors import pack_vector
from agent_practice_docs.semantic.embedding import embed as _embed

if TYPE_CHECKING:
    import sqlite3

logger = logging.getLogger(__name__)


class VectorSearchFailed(Exception):
    """The vector side cannot serve this query; the message is the fallback reason."""


def _reason(exc: Exception) -> str:
    """Return a non-empty fallback reason for a caught semantic-search failure."""
    return str(exc).strip() or exc.__class__.__name__


def _query_vector(query: str) -> list[float]:
    try:
        qvec = _embed.embed_query(query)
    except SearchDeadlineExceeded:
        raise
    except _embed.SemanticDaemonError as exc:
        if _embed.daemon_mode_forced():
            raise
        logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
        raise VectorSearchFailed(_reason(exc)) from exc
    except Exception as exc:
        logger.exception("hybrid vector search failed (%s); returning BM25 results", exc)
        raise VectorSearchFailed(_reason(exc)) from exc

    if qvec is None:
        raise VectorSearchFailed("embed_query returned no result")
    if len(qvec) != _embed.DIM:
        msg = f"query embedding has dimension {len(qvec)}, expected {_embed.DIM}"
        if _embed.daemon_mode_forced():
            raise _embed.SemanticDaemonError(msg)
        logger.warning("hybrid query embedding invalid (%s); returning BM25 results", msg)
        raise VectorSearchFailed(msg)
    return qvec


def _with_status(
    con: sqlite3.Connection, scores: dict[str, float], statuses: list[str]
) -> dict[str, float]:
    """Keep the documents whose FTS row has one of *statuses*."""
    if not scores:
        return scores
    paths = ",".join("?" for _ in scores)
    wanted = ",".join("?" for _ in statuses)
    rows = con.execute(
        f"SELECT path FROM docs WHERE path IN ({paths}) AND status IN ({wanted})",
        [*scores, *statuses],
    )
    allowed = {row[0] for row in rows}
    return {path: score for path, score in scores.items() if path in allowed}


def vector_scores(
    con: sqlite3.Connection, query: str, statuses: list[str] | None, limit: int
) -> dict[str, float] | None:
    """Best chunk similarity per document, or ``None`` when no chunk matched."""
    qvec = _query_vector(query)
    try:
        knn_rows = con.execute(
            "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k=?",
            (pack_vector(qvec), limit * 4),
        ).fetchall()
    except Exception as exc:
        logger.exception("hybrid vector search failed (%s); returning BM25 results", exc)
        raise VectorSearchFailed(_reason(exc)) from exc
    if not knn_rows:
        return None

    distances: dict[int, float] = {row[0]: row[1] for row in knn_rows}
    placeholders = ",".join("?" for _ in knn_rows)
    meta_rows = con.execute(
        f"SELECT chunk_id, doc_path FROM chunk_meta WHERE chunk_id IN ({placeholders})",
        [row[0] for row in knn_rows],
    ).fetchall()

    best: dict[str, float] = {}
    for cid, doc_path in meta_rows:
        similarity = 1.0 - distances[cid]  # cosine distance → similarity
        if doc_path not in best or similarity > best[doc_path]:
            best[doc_path] = similarity
    return _with_status(con, best, statuses) if statuses else best
