from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING, TypeGuard, cast

if TYPE_CHECKING:
    from collections.abc import Iterable

type JsonPrimitive = str | int | float | bool | None
type JsonValue = JsonPrimitive | list["JsonValue"] | dict[str, "JsonValue"]
type JsonObject = dict[str, JsonValue]

type AgentAttrs = dict[str, str]
type InferMap = dict[str, AgentAttrs]


def is_json_value(value: object) -> TypeGuard[JsonValue]:
    return _is_json_value(value, set())


def _is_json_value(value: object, seen: set[int]) -> TypeGuard[JsonValue]:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return _are_json_values(items := cast("list[object]", value), id(items), seen)
    if isinstance(value, dict):
        mapping = cast("dict[object, object]", value)
        return is_object(mapping) and _are_json_values(mapping.values(), id(mapping), seen)
    return value is None or isinstance(value, str | bool | int)


def _are_json_values(children: Iterable[object], container_id: int, seen: set[int]) -> bool:
    """Check a container's children. *seen* holds its ancestors, so a cycle is refused."""
    if container_id in seen:
        return False
    seen.add(container_id)
    try:
        return all(_is_json_value(child, seen) for child in children)
    finally:
        seen.remove(container_id)


def is_json_object(value: object) -> TypeGuard[JsonObject]:
    if not isinstance(value, dict):
        return False
    mapping = cast("dict[object, object]", value)
    return all(
        isinstance(key, str) and _is_json_value(item, {id(mapping)})
        for key, item in mapping.items()
    )


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    if not isinstance(value, dict):
        return False
    mapping = cast("dict[object, object]", value)
    return all(isinstance(key, str) for key in mapping)


def parse_json_object(text: str | bytes, *, context: str) -> dict[str, object]:
    """Decode *text* and return its JSON object. *context* names the source in the error."""
    value: object = json.loads(text)
    if not is_object(value):
        raise TypeError(f"{context} must be a JSON object")
    return value


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def is_integer(value: object) -> TypeGuard[int]:
    # JSON true and false decode to bool, which is an int subclass.
    return isinstance(value, int) and not isinstance(value, bool)


def records(value: object) -> list[dict[str, object]]:
    """Keep the objects in a JSON list; anything else gives an empty list."""
    return [item for item in value if is_object(item)] if is_list(value) else []
