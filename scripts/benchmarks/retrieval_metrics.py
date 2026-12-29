"""Score ranked document paths against graded relevance judgments."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


RETRIEVAL_LIMIT = 10


MetricsResult = TypedDict(
    "MetricsResult",
    {"recall@1": float, "recall@5": float, "recall@10": float, "ndcg@10": float},
)


def deduplicated_paths(paths: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    unique_paths: list[str] = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            unique_paths.append(path)
    return unique_paths


def calculate_metrics(ranked_paths: Sequence[str], relevance: Mapping[str, int]) -> MetricsResult:
    """Return recall and graded nDCG after discarding duplicate result paths."""
    unique_paths = deduplicated_paths(ranked_paths)
    relevant_paths = {path for path, grade in relevance.items() if grade > 0}
    if not relevant_paths:
        raise ValueError("relevance must contain at least one positive grade")

    def recall_at(limit: int) -> float:
        retrieved = set(unique_paths[:limit])
        return len(relevant_paths & retrieved) / len(relevant_paths)

    dcg = sum(
        ((2 ** relevance.get(path, 0) - 1) / _discount(position))
        for position, path in enumerate(unique_paths[:RETRIEVAL_LIMIT], start=1)
    )
    ideal_grades = sorted(relevance.values(), reverse=True)[:RETRIEVAL_LIMIT]
    ideal_dcg = sum(
        ((2**grade - 1) / _discount(position))
        for position, grade in enumerate(ideal_grades, start=1)
    )
    return {
        "recall@1": recall_at(1),
        "recall@5": recall_at(5),
        "recall@10": recall_at(RETRIEVAL_LIMIT),
        "ndcg@10": dcg / ideal_dcg if ideal_dcg else 0.0,
    }


def _discount(position: int) -> float:
    from math import log2

    return log2(position + 1)


def mean_metrics(rows: Sequence[MetricsResult]) -> MetricsResult:
    if not rows:
        raise ValueError("cannot calculate metrics for zero queries")
    return {
        "recall@1": sum(row["recall@1"] for row in rows) / len(rows),
        "recall@5": sum(row["recall@5"] for row in rows) / len(rows),
        "recall@10": sum(row["recall@10"] for row in rows) / len(rows),
        "ndcg@10": sum(row["ndcg@10"] for row in rows) / len(rows),
    }
