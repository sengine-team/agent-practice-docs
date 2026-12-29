"""Require the frozen BGE control to reproduce its saved rankings exactly."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.vectors import normalized_weighted_fusion
from scripts.benchmarks.retrieval import frozen_index
from scripts.benchmarks.retrieval.frozen_baseline import (
    PUBLIC_LIMIT,
    RAW_CANDIDATE_LIMIT,
    ProvenanceError,
    apply_lifecycle_order,
    as_list,
    as_object,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject, JsonValue
    from scripts.benchmarks.retrieval.dataset import EvalQuery


def _saved_controls(diagnostic: Mapping[str, JsonValue]) -> dict[str, JsonObject]:
    controls = as_object(diagnostic.get("per_query_controls"), context="diagnostic controls")
    hybrid = as_object(controls.get("hybrid"), context="diagnostic hybrid controls")
    saved_rows = as_list(hybrid.get("queries"), context="diagnostic hybrid query controls")
    saved_by_id: dict[str, JsonObject] = {}
    for value in saved_rows:
        row = as_object(value, context="diagnostic hybrid query control")
        identifier = row.get("id")
        if not isinstance(identifier, str) or identifier in saved_by_id:
            raise ProvenanceError("diagnostic hybrid controls have duplicate or invalid query IDs")
        saved_by_id[identifier] = row
    return saved_by_id


def _require_same_ranking(
    raw: Sequence[tuple[str, float]],
    expected: JsonObject,
    *,
    identifier: str,
    lifecycle_reasons: Mapping[str, str | None],
) -> None:
    expected_candidates = as_list(
        expected.get("raw_candidates"), context="diagnostic raw candidates"
    )
    if len(expected_candidates) != len(raw):
        raise ProvenanceError(f"baseline replay candidate count differs for {identifier!r}")
    for actual, expected_value in zip(raw, expected_candidates, strict=True):
        expected_row = as_object(expected_value, context="diagnostic raw candidate")
        expected_path = expected_row.get("path")
        expected_score = expected_row.get("score")
        if not isinstance(expected_path, str) or not isinstance(expected_score, int | float):
            raise ProvenanceError(f"baseline raw replay has an invalid row for {identifier!r}")
        if actual[0] != expected_path or not math.isclose(
            actual[1], float(expected_score), rel_tol=0.0, abs_tol=1e-9
        ):
            raise ProvenanceError(f"baseline raw replay differs for {identifier!r}")
        if expected_row.get("excluded_reason") != lifecycle_reasons.get(actual[0]):
            raise ProvenanceError(f"baseline lifecycle replay differs for {identifier!r}")
    public_paths = [item.path for item in apply_lifecycle_order(raw, reasons=lifecycle_reasons)][
        :PUBLIC_LIMIT
    ]
    expected_public = as_list(
        expected.get("public_ranked_paths"), context="diagnostic public paths"
    )
    if public_paths != expected_public:
        raise ProvenanceError(f"baseline public replay differs for {identifier!r}")


def replay_baseline_hybrid(
    *,
    queries: Sequence[EvalQuery],
    index_path: Path,
    query_vectors: Mapping[str, Sequence[float]],
    diagnostic: Mapping[str, JsonValue],
    lifecycle_reasons: Mapping[str, str | None],
) -> None:
    """Require the frozen BGE control to match saved raw and public rankings exactly."""
    saved_by_id = _saved_controls(diagnostic)
    if set(saved_by_id) != {query.identifier for query in queries}:
        raise ProvenanceError("diagnostic hybrid controls do not cover the current query set")
    for query in queries:
        vector = query_vectors.get(query.identifier)
        if vector is None:
            raise ProvenanceError(f"baseline query vector is missing for {query.identifier!r}")
        lexical = frozen_index.lexical_scores(
            index_path=index_path, query=query.query, candidate_limit=RAW_CANDIDATE_LIMIT
        )
        dense = frozen_index.baseline_vector_scores(
            index_path=index_path, query_vector=vector, candidate_limit=RAW_CANDIDATE_LIMIT
        )
        raw = normalized_weighted_fusion(lexical, dense, alpha=0.5)[:RAW_CANDIDATE_LIMIT]
        _require_same_ranking(
            raw,
            saved_by_id[query.identifier],
            identifier=query.identifier,
            lifecycle_reasons=lifecycle_reasons,
        )
