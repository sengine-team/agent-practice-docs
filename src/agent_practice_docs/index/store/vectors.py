"""Shared low-level vector validation, packing, and hybrid score fusion."""

from __future__ import annotations

import importlib
import struct
from typing import TYPE_CHECKING

from agent_practice_docs.core.sqlite_budget import (
    LOADABLE_DATABASE_ERROR as LOADABLE_DATABASE_ERROR,
)
from agent_practice_docs.core.sqlite_budget import (
    LOADABLE_OPERATIONAL_ERROR as LOADABLE_OPERATIONAL_ERROR,
)
from agent_practice_docs.core.sqlite_budget import (
    connect_sqlite as connect_sqlite,
)
from agent_practice_docs.core.sqlite_budget import (
    is_sqlite_connection as is_sqlite_connection,
)

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Mapping, Sequence


def load_sqlite_vec(connection: sqlite3.Connection) -> None:
    """Load sqlite-vec through its one small dynamic import boundary."""
    module = importlib.import_module("sqlite_vec")
    loader = getattr(module, "load", None)
    if not callable(loader):
        raise TypeError("sqlite_vec module does not expose load(connection)")
    connection.enable_load_extension(True)
    try:
        loader(connection)
    finally:
        connection.enable_load_extension(False)


def pack_vector(vector: Sequence[float]) -> bytes:
    """Return sqlite-vec's little-endian float representation."""
    return struct.pack(f"{len(vector)}f", *vector)


def embedding_validation_error(
    vectors: Sequence[Sequence[float]] | None, expected_count: int, expected_dimension: int
) -> str | None:
    """Validate an embedding batch at the transport boundary."""
    if vectors is None:
        return f"expected {expected_count} embedding vectors, got none"
    if len(vectors) != expected_count:
        return f"expected {expected_count} embedding vectors, got {len(vectors)}"
    for index, vector in enumerate(vectors):
        if len(vector) != expected_dimension:
            return (
                f"embedding vector {index} has dimension {len(vector)}, "
                f"expected {expected_dimension}"
            )
    return None


def normalized_weighted_fusion(
    lexical_scores: Mapping[str, float],
    vector_similarities: Mapping[str, float],
    *,
    alpha: float = 0.5,
) -> list[tuple[str, float]]:
    """Fuse positive higher-is-better scores with the document index's zero anchor."""
    identifiers = set(lexical_scores) | set(vector_similarities)
    if not identifiers:
        return []
    lexical_min, lexical_max = _bounds(list(lexical_scores.values()))
    vector_min, vector_max = _bounds(list(vector_similarities.values()))
    fused = [
        (
            identifier,
            alpha * _normalized(lexical_scores.get(identifier, 0.0), lexical_min, lexical_max)
            + (1.0 - alpha)
            * _normalized(vector_similarities.get(identifier, 0.0), vector_min, vector_max),
        )
        for identifier in identifiers
    ]
    fused.sort(key=lambda item: item[1], reverse=True)
    return fused


def _bounds(values: Sequence[float]) -> tuple[float, float]:
    return min([*values, 0.0]), max([*values, 0.0])


def _normalized(value: float, minimum: float, maximum: float) -> float:
    return (value - minimum) / (maximum - minimum + 1e-9)
