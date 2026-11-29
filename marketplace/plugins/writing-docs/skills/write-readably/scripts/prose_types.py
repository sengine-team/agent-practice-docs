"""Narrow decoded JSON values to the shapes the checker reads."""

from __future__ import annotations

from typing import TypeGuard


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    # Callers only pass decoded JSON, whose object keys are strings.
    return isinstance(value, dict)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def is_integer(value: object) -> TypeGuard[int]:
    # JSON true and false decode to bool, which is an int subclass.
    return isinstance(value, int) and not isinstance(value, bool)


def records(value: object) -> list[dict[str, object]]:
    """Keep the objects in a JSON list; anything else gives an empty list."""
    return [item for item in value if is_object(item)] if is_list(value) else []
