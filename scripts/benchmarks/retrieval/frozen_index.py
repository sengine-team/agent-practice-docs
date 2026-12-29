"""Read and replay the frozen baseline SQLite index without ever writing to it."""

from __future__ import annotations

import hashlib
import math
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.backend import fts_query
from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.index.store.vectors import (
    LOADABLE_DATABASE_ERROR,
    connect_sqlite,
    load_sqlite_vec,
    pack_vector,
)
from scripts.benchmarks.retrieval.frozen_baseline import (
    BACKEND_OVERSAMPLE,
    ProvenanceError,
)

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Mapping, Sequence
    from pathlib import Path


def _readonly_connection(path: Path) -> sqlite3.Connection:
    resolved = path.resolve()
    if not resolved.is_file():
        raise ValueError(f"baseline index must be a regular SQLite file: {path}")
    return connect_sqlite(f"{resolved.as_uri()}?mode=ro", uri=True)


def lexical_scores(*, index_path: Path, query: str, candidate_limit: int) -> dict[str, float]:
    """Read the frozen FTS control using its existing scoring and candidate budget."""
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    with _readonly_connection(index_path) as connection:
        try:
            rows = connection.execute(
                "SELECT path, bm25(docs, 0.0, 0.0, 10.0, 5.0, 1.0) "
                "FROM docs WHERE docs MATCH ? ORDER BY 2 LIMIT ?",
                (fts_query(query), candidate_limit * BACKEND_OVERSAMPLE),
            ).fetchall()
        except LOADABLE_DATABASE_ERROR as exc:
            raise ProvenanceError(f"cannot query frozen lexical index: {exc}") from exc
    result: dict[str, float] = {}
    for path, raw_score in rows:
        if not isinstance(path, str) or type(raw_score) not in {int, float}:
            raise ProvenanceError("frozen lexical index returned an invalid row")
        score = -float(raw_score)
        if not math.isfinite(score):
            raise ProvenanceError("frozen lexical index returned a non-finite score")
        if path in result:
            raise ProvenanceError(f"frozen lexical index returned duplicate path {path!r}")
        result[path] = score
    return result


def frozen_chunks(index_path: Path) -> tuple[tuple[str, str], ...]:
    """Read chunk text from the immutable FTS document bodies and verify metadata hashes."""
    with _readonly_connection(index_path) as connection:
        documents = connection.execute("SELECT path, body FROM docs ORDER BY path").fetchall()
        metadata = connection.execute(
            "SELECT doc_path, heading, body_hash FROM chunk_meta ORDER BY chunk_id"
        ).fetchall()
    chunks: list[tuple[str, str, str | None, str]] = []
    for path, body in documents:
        if not isinstance(path, str) or not isinstance(body, str):
            raise ProvenanceError("frozen index contains an invalid document body")
        for heading, text in chunk_doc(body):
            chunks.append(
                (path, text, heading, hashlib.sha256(text.encode("utf-8")).hexdigest()[:16])
            )
    expected = [(path, heading, digest) for path, _text, heading, digest in chunks]
    actual: list[tuple[str, str | None, str]] = []
    for path, heading, digest in metadata:
        if (
            not isinstance(path, str)
            or not isinstance(heading, str | type(None))
            or not isinstance(digest, str)
        ):
            raise ProvenanceError("frozen chunk metadata has an invalid row")
        actual.append((path, heading, digest))
    if sorted(expected) != sorted(actual):
        raise ProvenanceError("frozen chunk metadata does not match document chunk identities")
    return tuple((path, text) for path, text, _heading, _digest in chunks)


def baseline_vector_scores(
    *, index_path: Path, query_vector: Sequence[float], candidate_limit: int
) -> dict[str, float]:
    """Run frozen BGE query vectors through sqlite-vec without mutating its database."""
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    with _readonly_connection(index_path) as connection:
        connection.enable_load_extension(True)
        try:
            load_sqlite_vec(connection)
        finally:
            connection.enable_load_extension(False)
        distances = _knn_distances(
            connection, query_vector, neighbours=candidate_limit * BACKEND_OVERSAMPLE
        )
        placeholders = ",".join("?" for _ in distances)
        metadata = connection.execute(
            f"SELECT chunk_id, doc_path FROM chunk_meta WHERE chunk_id IN ({placeholders})",
            list(distances),
        ).fetchall()
    return _best_similarity_by_path(metadata, distances)


def _knn_distances(
    connection: sqlite3.Connection, query_vector: Sequence[float], *, neighbours: int
) -> dict[int, float]:
    rows = connection.execute(
        "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k=?",
        (pack_vector(query_vector), neighbours),
    ).fetchall()
    distances: dict[int, float] = {}
    for chunk_id, distance in rows:
        if type(chunk_id) is not int or type(distance) not in {int, float}:
            raise ProvenanceError("frozen vector index returned an invalid KNN row")
        if chunk_id in distances or not math.isfinite(float(distance)):
            raise ProvenanceError("frozen vector index returned duplicate or non-finite KNN rows")
        distances[chunk_id] = float(distance)
    if not distances:
        raise ProvenanceError("frozen vector index returned no chunks for baseline replay")
    return distances


def _best_similarity_by_path(
    metadata: Sequence[Sequence[object]], distances: Mapping[int, float]
) -> dict[str, float]:
    metadata_ids: set[int] = set()
    best: dict[str, float] = {}
    for chunk_id, path in metadata:
        if type(chunk_id) is not int or not isinstance(path, str) or chunk_id not in distances:
            raise ProvenanceError("frozen vector metadata did not match KNN rows")
        if chunk_id in metadata_ids:
            raise ProvenanceError("frozen vector metadata returned duplicate KNN chunk IDs")
        metadata_ids.add(chunk_id)
        similarity = 1.0 - distances[chunk_id]
        prior = best.get(path)
        if prior is None or similarity > prior:
            best[path] = similarity
    if metadata_ids != set(distances):
        raise ProvenanceError("frozen vector metadata is incomplete for KNN rows")
    return best


def frozen_document_text(index_path: Path) -> dict[str, str]:
    """Return the immutable FTS bodies used to build the frozen chunk control."""
    with _readonly_connection(index_path) as connection:
        rows = connection.execute("SELECT path, title, body FROM docs ORDER BY path").fetchall()
    documents: dict[str, str] = {}
    for path, title, body in rows:
        if not isinstance(path, str) or not isinstance(title, str) or not isinstance(body, str):
            raise ProvenanceError("frozen index contains an invalid rerank document")
        if path in documents:
            raise ProvenanceError(f"frozen index contains duplicate document {path!r}")
        # This is deliberately explicit in the report's model preprocessing identity.
        documents[path] = f"title: {title}\ntext: {body}"
    return documents
