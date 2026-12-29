"""Check a loopback endpoint URL and parse its OpenAI-compatible answers."""

from __future__ import annotations

from urllib.parse import urlsplit

from scripts.benchmarks.retrieval.frozen_baseline import (
    HttpProtocolError,
    as_list,
    as_object,
    finite_float,
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})


def validate_loopback_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS or not parsed.path:
        raise ValueError("candidate endpoint must be an explicit http loopback URL with a path")
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "candidate endpoint must not contain credentials, query parameters, or fragments"
        )


def parse_embedding_response(
    response: object, *, expected_count: int, expected_dimensions: int
) -> tuple[tuple[float, ...], ...]:
    root = as_object(response, context="embedding response")
    data = as_list(root.get("data"), context="embedding response.data")
    if len(data) != expected_count:
        raise HttpProtocolError(
            f"embedding response returned {len(data)} vectors, expected {expected_count}"
        )
    parsed: list[tuple[int, tuple[float, ...]]] = []
    seen_indexes: set[int] = set()
    for position, item in enumerate(data):
        row = as_object(item, context=f"embedding response.data[{position}]")
        index = row.get("index")
        if type(index) is not int or index < 0 or index >= expected_count or index in seen_indexes:
            raise HttpProtocolError(
                "embedding response indexes must be a unique complete input permutation"
            )
        seen_indexes.add(index)
        values = as_list(
            row.get("embedding"), context=f"embedding response.data[{position}].embedding"
        )
        if len(values) != expected_dimensions:
            raise HttpProtocolError(
                f"embedding response vector {index} has dimension {len(values)}, "
                f"expected {expected_dimensions}"
            )
        parsed.append(
            (
                index,
                tuple(
                    finite_float(value, context=f"embedding response vector {index}")
                    for value in values
                ),
            )
        )
    if len(seen_indexes) != expected_count:
        raise HttpProtocolError("embedding response indexes are incomplete")
    return tuple(vector for _index, vector in sorted(parsed))


def parse_rerank_response(response: object, *, expected_count: int) -> tuple[float, ...]:
    root = as_object(response, context="rerank response")
    rows = as_list(root.get("results"), context="rerank response.results")
    if len(rows) != expected_count:
        raise HttpProtocolError(
            f"rerank response returned {len(rows)} scores, expected {expected_count}"
        )
    scores: list[float | None] = [None] * expected_count
    for position, item in enumerate(rows):
        row = as_object(item, context=f"rerank response.results[{position}]")
        index = row.get("index")
        if (
            type(index) is not int
            or index < 0
            or index >= expected_count
            or scores[index] is not None
        ):
            raise HttpProtocolError(
                "rerank response indexes must be a unique complete input permutation"
            )
        scores[index] = finite_float(row.get("relevance_score"), context="rerank relevance_score")
    if any(score is None for score in scores):
        raise HttpProtocolError("rerank response indexes are incomplete")
    return tuple(score for score in scores if score is not None)
