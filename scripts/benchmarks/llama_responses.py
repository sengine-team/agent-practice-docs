"""Validate what a llama.cpp server answers before the daemon trusts it."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, TypeIs

if TYPE_CHECKING:
    from collections.abc import Iterator


type JsonObject = dict[str, object]


def is_json_object(value: object) -> TypeIs[JsonObject]:
    # json.loads() produces string-keyed dicts for JSON objects. Keeping this boundary narrow
    # prevents its untyped return value from leaking into the provider implementation.
    return isinstance(value, dict)


def is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


class DaemonRuntimeTrialError(RuntimeError):
    """Raised when a candidate runtime cannot prove its configured identity or output."""


def _indexed_entries(
    raw: object, *, expected_count: int, noun: str
) -> Iterator[tuple[int, JsonObject]]:
    """Yield each response item with its index, proving the indexes are a permutation."""
    if not is_object_list(raw) or len(raw) != expected_count:
        raise DaemonRuntimeTrialError(f"candidate {noun} response has an invalid item count")
    seen: set[int] = set()
    for entry in raw:
        if not is_json_object(entry):
            raise DaemonRuntimeTrialError(f"candidate {noun} response has an invalid item")
        index = entry.get("index")
        if not isinstance(index, int) or not 0 <= index < expected_count or index in seen:
            raise DaemonRuntimeTrialError(f"candidate {noun} response has invalid indexes")
        seen.add(index)
        yield index, entry


def embedding_response(
    response: JsonObject, *, expected_count: int, dimensions: int
) -> list[list[float]]:
    vectors = {
        index: _vector(entry.get("embedding"), dimensions)
        for index, entry in _indexed_entries(
            response.get("data"), expected_count=expected_count, noun="embedding"
        )
    }
    return [vectors[index] for index in range(expected_count)]


def rerank_response(response: JsonObject, *, expected_count: int) -> list[float]:
    scores = {
        index: _score(entry.get("relevance_score"))
        for index, entry in _indexed_entries(
            response.get("results"), expected_count=expected_count, noun="rerank"
        )
    }
    return [scores[index] for index in range(expected_count)]


def _score(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise DaemonRuntimeTrialError("candidate rerank score must be numeric")
    score = float(value)
    if not math.isfinite(score):
        raise DaemonRuntimeTrialError("candidate rerank score must be finite")
    return score


def _vector(value: object, dimensions: int) -> list[float]:
    if not is_object_list(value) or len(value) != dimensions:
        raise DaemonRuntimeTrialError("candidate embedding vector has an invalid dimension")
    vector: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise DaemonRuntimeTrialError("candidate embedding vector values must be numeric")
        number = float(item)
        if not math.isfinite(number):
            raise DaemonRuntimeTrialError("candidate embedding vector values must be finite")
        vector.append(number)
    return vector
