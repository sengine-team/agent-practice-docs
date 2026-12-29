"""Check embedding results and turn them into plain lists of floats."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, cast, runtime_checkable

from agent_practice_docs.semantic.provider import PRODUCTION_DIM


@runtime_checkable
class _ToList(Protocol):
    def tolist(self) -> object: ...


def coerce_vector(value: object) -> list[float]:
    raw = value.tolist() if isinstance(value, _ToList) else value
    if not isinstance(raw, Iterable) or isinstance(raw, str | bytes):
        raise TypeError("embedding vector must be an iterable of numbers")
    vector: list[float] = []
    for item in cast("Iterable[object]", raw):
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise TypeError("embedding vector items must be numeric")
        vector.append(float(item))
    return vector


def coerce_vectors(value: object) -> list[list[float]]:
    if not isinstance(value, Iterable) or isinstance(value, str | bytes):
        raise TypeError("embedding result must be an iterable of vectors")
    return [coerce_vector(row) for row in cast("Iterable[object]", value)]


def daemon_vector(value: object, *, action: str) -> list[float]:
    """Read one vector from a daemon reply; raise when it is not one of this model's vectors."""
    vector = coerce_vector(value)
    _check_dimension(vector, action)
    return vector


def daemon_vectors(value: object, *, expected_count: int, action: str) -> list[list[float]]:
    vectors = coerce_vectors(value)
    if len(vectors) != expected_count:
        raise ValueError(
            f"semantic daemon returned {len(vectors)} vectors during {action}; "
            f"expected {expected_count}"
        )
    for index, vector in enumerate(vectors):
        _check_dimension(vector, f"{action}[{index}]")
    return vectors


def _check_dimension(vector: list[float], action: str) -> None:
    if len(vector) != PRODUCTION_DIM:
        raise ValueError(
            f"semantic daemon returned vector dimension {len(vector)} during {action}; "
            f"expected {PRODUCTION_DIM}"
        )
