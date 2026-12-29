"""Validate candidate embedding vectors and rank documents by their best chunk."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from scripts.benchmarks.retrieval.frozen_baseline import TrialError

if TYPE_CHECKING:
    from collections.abc import Sequence


_EPSILON = 1e-12


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        raise TrialError("candidate vectors must have equal non-zero dimensions")
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm <= _EPSILON or right_norm <= _EPSILON:
        raise TrialError("candidate vectors must have non-zero norms")
    score = dot / (left_norm * right_norm)
    if not math.isfinite(score):
        raise TrialError("candidate cosine similarity was non-finite")
    return score


def validate_candidate_vectors(
    vectors: Sequence[Sequence[float]], *, expected_dimensions: int
) -> None:
    for index, vector in enumerate(vectors):
        if len(vector) != expected_dimensions:
            raise TrialError(
                f"candidate vector {index} has dimension {len(vector)}, expected {expected_dimensions}"
            )
        if any(not math.isfinite(value) for value in vector):
            raise TrialError(f"candidate vector {index} contains a non-finite value")


def vector_document_scores(
    *,
    query: Sequence[float],
    chunks: Sequence[tuple[str, Sequence[float]]],
    chunk_limit: int,
) -> dict[str, float]:
    """Keep the best chunk score per document after the fixed KNN-equivalent budget."""
    if chunk_limit < 1:
        raise ValueError("chunk_limit must be positive")
    scored = [(path, _cosine_similarity(query, vector)) for path, vector in chunks]
    scored.sort(key=lambda item: (-item[1], item[0]))
    best: dict[str, float] = {}
    for path, score in scored[:chunk_limit]:
        previous = best.get(path)
        if previous is None or score > previous:
            best[path] = score
    return best
