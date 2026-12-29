"""Read the frozen retrieval baseline that every trial and diagnostic replays.

The baseline index is opened with SQLite URI ``mode=ro``.  These helpers bind a
run to the corpus, queries, configuration and baseline report it was measured
against, and refuse any input that no longer matches.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.index.store.vectors import is_sqlite_connection, normalized_weighted_fusion
from scripts.benchmarks.retrieval.receipts import read_json_object

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


PUBLIC_LIMIT = 10
RAW_CANDIDATE_LIMIT = 30
BACKEND_OVERSAMPLE = 4


class TrialError(RuntimeError):
    """Raised when a trial cannot produce provenance-safe evidence."""


class HttpProtocolError(TrialError):
    """Raised when a candidate HTTP service violates its declared contract."""


class ProvenanceError(TrialError):
    """Raised when an input changes or cannot be tied to the frozen baseline."""


@dataclass(frozen=True)
class TrialInputs:
    """The immutable inputs whose fingerprints bind a trial report."""

    corpus_sha256: str
    dataset_sha256: str
    configuration_sha256: str
    baseline_report_sha256: str
    chunks_sha256: str


@dataclass(frozen=True)
class RankedPath:
    """One raw result before Agent Practice Docs's lifecycle presentation order."""

    path: str
    score: float
    excluded_reason: str | None


@dataclass(frozen=True)
class CaptureInputs:
    """The fingerprints a diagnostic capture binds, including the hybrid index."""

    corpus_sha256: str
    dataset_sha256: str
    configuration_sha256: str
    baseline_report_sha256: str
    hybrid_index_sha256: str
    chunks_sha256: str


def ranked_payload(items: Sequence[RankedPath]) -> list[dict[str, object]]:
    return [
        {"path": item.path, "score": item.score, "excluded_reason": item.excluded_reason}
        for item in items
    ]


def as_object(value: object, *, context: str) -> JsonObject:
    if not is_json_object(value):
        raise HttpProtocolError(f"{context} must be a JSON object")
    return value


def _is_json_list(value: object) -> TypeGuard[list[JsonValue]]:
    return is_json_value(value) and isinstance(value, list)


def as_list(value: object, *, context: str) -> list[JsonValue]:
    if not _is_json_list(value):
        raise HttpProtocolError(f"{context} must be a JSON array")
    return value


def finite_float(value: object, *, context: str) -> float:
    if isinstance(value, int):
        numeric = float(value)
    elif isinstance(value, float):
        numeric = value
    else:
        raise HttpProtocolError(f"{context} must be a finite number")
    if not math.isfinite(numeric):
        raise HttpProtocolError(f"{context} must be a finite number")
    return numeric


def lifecycle_reasons_from_control(control: Mapping[str, object]) -> dict[str, str | None]:
    """Load immutable lifecycle classifications saved with the baseline control."""
    try:
        rows_object = as_list(
            control.get("raw_candidates"), context="baseline control.raw_candidates"
        )
    except HttpProtocolError as exc:
        raise ProvenanceError("baseline control lacks raw_candidates") from exc
    reasons: dict[str, str | None] = {}
    for row_value in rows_object:
        row = as_object(row_value, context="baseline control raw candidate")
        path = row.get("path")
        reason = row.get("excluded_reason")
        if not isinstance(path, str) or not path:
            raise ProvenanceError("baseline lifecycle control has an invalid path")
        if reason is not None and not isinstance(reason, str):
            raise ProvenanceError("baseline lifecycle control has an invalid excluded reason")
        if path in reasons and reasons[path] != reason:
            raise ProvenanceError("baseline lifecycle control has inconsistent duplicate paths")
        reasons[path] = reason
    return reasons


def frozen_lifecycle_reasons(repo: Path) -> dict[str, str | None]:
    """Derive the current public lifecycle reason for every frozen corpus path."""
    config = load_config(repo)
    index = build_index(repo, config, Path(":memory:"), BuildOptions(semantic=False, cache=False))
    try:
        reasons: dict[str, str | None] = {}
        deprioritize = set(config.deprioritize)
        for path, node in index.graph.nodes.items():
            parts: list[str] = []
            if node.status and node.status.value in deprioritize:
                parts.append(f"status={node.status.value}")
            if node.stale_since:
                parts.append(f"stale_since={node.stale_since.isoformat()}")
            reasons[path] = "; ".join(parts) or None
        return reasons
    finally:
        connection = getattr(index.backend, "con", None)
        if is_sqlite_connection(connection):
            connection.close()


def apply_lifecycle_order(
    scores: Sequence[tuple[str, float]], *, reasons: Mapping[str, str | None]
) -> tuple[RankedPath, ...]:
    """Apply the public sort after preserving exact frozen lifecycle reasons."""
    ranked: list[RankedPath] = []
    for path, score in scores:
        if path not in reasons:
            raise ProvenanceError(
                f"candidate {path!r} lacks a frozen lifecycle classification; refusing inference"
            )
        if not math.isfinite(score):
            raise TrialError("fused score was non-finite")
        ranked.append(RankedPath(path=path, score=score, excluded_reason=reasons[path]))
    ranked.sort(key=lambda item: (item.excluded_reason is not None, -item.score, item.path))
    return tuple(ranked)


def fuse_and_present(
    *,
    lexical: Mapping[str, float],
    vector: Mapping[str, float],
    reasons: Mapping[str, str | None],
    candidate_limit: int,
    alpha: float = 0.5,
) -> tuple[RankedPath, ...]:
    """Use Agent Practice Docs's exact fusion helper, then its public lifecycle order.

    The candidate budget is imposed before the presentation sort.  This
    matches the baseline's raw-control boundary, so lifecycle deprioritization
    cannot silently add a candidate that dense or lexical retrieval did not
    select.
    """
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    fused = normalized_weighted_fusion(lexical, vector, alpha=alpha)
    return apply_lifecycle_order(fused[:candidate_limit], reasons=reasons)


def load_json_object(path: Path, *, context: str) -> JsonObject:
    value, _digest = load_json_object_with_digest(path, context=context)
    return value


def load_json_object_with_digest(path: Path, *, context: str) -> tuple[JsonObject, str]:
    return read_json_object(
        path, context=context, error=ProvenanceError, shape_error=HttpProtocolError
    )


def load_baseline_query_vectors(
    path: Path, *, expected_dimensions: int
) -> dict[str, tuple[float, ...]]:
    """Load externally recorded connect-only BGE query vectors without inference."""
    root = load_json_object(path, context="baseline query vectors")
    records = as_object(root.get("vectors"), context="baseline query vectors.vectors")
    result: dict[str, tuple[float, ...]] = {}
    for identifier, raw_vector in records.items():
        values = as_list(raw_vector, context=f"baseline vector {identifier}")
        vector = tuple(
            finite_float(value, context=f"baseline vector {identifier}") for value in values
        )
        if len(vector) != expected_dimensions:
            raise ProvenanceError(
                f"baseline vector {identifier!r} has dimension {len(vector)}, expected {expected_dimensions}"
            )
        result[identifier] = vector
    return result
