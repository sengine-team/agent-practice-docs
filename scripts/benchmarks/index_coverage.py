"""Prove that a frozen hybrid index holds exactly one vector for every baseline chunk."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.index.store.vectors import connect_sqlite, load_sqlite_vec
from agent_practice_docs.semantic.embedding import embed

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class CaptureError(RuntimeError):
    """Raised when a diagnostic cannot be bound to one immutable baseline."""


class VectorModelReceipt(TypedDict):
    model_id: str
    revision: str
    dimensions: int


class VectorCoverageReceipt(TypedDict):
    expected_chunks: int
    stored_metadata: int
    stored_vectors: int
    missing: int
    unexpected: int
    body_hash_scheme: str
    model: VectorModelReceipt


def _stored_chunks(rows: Sequence[Sequence[object]]) -> tuple[set[tuple[str, str]], set[int]]:
    identities: set[tuple[str, str]] = set()
    chunk_ids: set[int] = set()
    for chunk_id, path, _heading, digest in rows:
        if type(chunk_id) is not int or not isinstance(path, str) or not isinstance(digest, str):
            raise CaptureError("hybrid index chunk metadata is invalid")
        if chunk_id in chunk_ids:
            raise CaptureError("hybrid index has duplicate chunk metadata IDs")
        chunk_ids.add(chunk_id)
        identities.add((path, digest))
    return identities, chunk_ids


def _stored_vector_ids(rows: Sequence[Sequence[object]]) -> set[int]:
    chunk_ids: set[int] = set()
    for row in rows:
        if len(row) != 1 or type(row[0]) is not int or row[0] in chunk_ids:
            raise CaptureError("hybrid index has invalid or duplicate vector chunk IDs")
        chunk_ids.add(row[0])
    return chunk_ids


def _only_model(rows: Sequence[Sequence[object]]) -> VectorModelReceipt:
    models: list[VectorModelReceipt] = []
    for model_id, revision, dimensions in rows:
        if (
            not isinstance(model_id, str)
            or not isinstance(revision, str)
            or type(dimensions) is not int
        ):
            raise CaptureError("hybrid index model metadata is invalid")
        models.append({"model_id": model_id, "revision": revision, "dimensions": dimensions})
    if len(models) != 1:
        raise CaptureError("hybrid index must declare exactly one vector model")
    return models[0]


def vector_coverage(
    index_path: Path, *, chunks: Sequence[tuple[str, str]]
) -> VectorCoverageReceipt:
    resolved = index_path.resolve()
    if not resolved.is_file():
        raise CaptureError(f"hybrid index must be a regular SQLite file: {index_path}")
    with connect_sqlite(f"{resolved.as_uri()}?mode=ro", uri=True) as connection:
        load_sqlite_vec(connection)
        metadata = connection.execute(
            "SELECT chunk_id, doc_path, heading, body_hash FROM chunk_meta"
        ).fetchall()
        vector_ids = connection.execute("SELECT chunk_id FROM chunks_vec").fetchall()
        model_rows = connection.execute("SELECT model_id, revision, dim FROM vec_meta").fetchall()
    expected = {
        (path, hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]) for path, text in chunks
    }
    actual, metadata_ids = _stored_chunks(metadata)
    vector_id_set = _stored_vector_ids(vector_ids)
    if expected != actual or len(metadata) != len(actual) or vector_id_set != metadata_ids:
        raise CaptureError("hybrid index does not have complete immutable vector coverage")
    model = _only_model(model_rows)
    return {
        "expected_chunks": len(expected),
        "stored_metadata": len(actual),
        "stored_vectors": len(vector_id_set),
        "missing": 0,
        "unexpected": 0,
        "body_hash_scheme": "sha256-first-16-hex",
        "model": model,
    }


def index_model_identity(coverage: VectorCoverageReceipt) -> VectorModelReceipt:
    model_id = coverage["model"]["model_id"]
    revision = coverage["model"]["revision"]
    dimensions = coverage["model"]["dimensions"]
    expected_revision = embed.PINNED_REVISION
    if (
        model_id != embed.MODEL_ID
        or dimensions != embed.DIM
        or (expected_revision is not None and revision != expected_revision)
    ):
        raise CaptureError("hybrid index vector model does not match the connect-only BGE client")
    return {"model_id": model_id, "revision": revision, "dimensions": dimensions}
