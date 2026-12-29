"""Read required fields from baseline evidence, failing with one error type."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_json_object, is_json_value

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import JsonObject, JsonValue


class BaselineRerankError(RuntimeError):
    """Raised when baseline evidence cannot safely support reranking."""


def required_object(value: JsonValue | None, *, context: str) -> JsonObject:
    if not is_json_object(value):
        raise BaselineRerankError(f"{context} must be a JSON object")
    return value


def required_list(value: JsonValue | None, *, context: str) -> list[JsonValue]:
    if not is_json_value(value) or not isinstance(value, list):
        raise BaselineRerankError(f"{context} must be a JSON array")
    return value


def required_paths(value: JsonValue | None, *, context: str) -> list[str]:
    rows = required_list(value, context=context)
    if not all(isinstance(row, str) and row for row in rows):
        raise BaselineRerankError(f"{context} must be non-empty strings")
    return [row for row in rows if isinstance(row, str)]


def finite_score(value: JsonValue | None, *, context: str) -> float:
    if isinstance(value, int):
        score = float(value)
    elif isinstance(value, float):
        score = value
    else:
        raise BaselineRerankError(f"{context} must be a finite number")
    if not math.isfinite(score):
        raise BaselineRerankError(f"{context} must be a finite number")
    return score
