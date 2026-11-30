from __future__ import annotations

import math
from typing import TypeAlias, TypeGuard, cast

JsonPrimitive: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonPrimitive | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject: TypeAlias = dict[str, JsonValue]

AgentAttrs: TypeAlias = dict[str, str]
InferMap: TypeAlias = dict[str, AgentAttrs]


def is_json_value(value: object) -> TypeGuard[JsonValue]:
    return _is_json_value(value, set())


def _is_json_value(value: object, seen: set[int]) -> TypeGuard[JsonValue]:
    if value is None or isinstance(value, str | bool | int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        items = cast(list[object], value)
        obj_id = id(items)
        if obj_id in seen:
            return False
        seen.add(obj_id)
        try:
            return all(_is_json_value(item, seen) for item in items)
        finally:
            seen.remove(obj_id)
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        obj_id = id(mapping)
        if obj_id in seen:
            return False
        seen.add(obj_id)
        try:
            return all(
                isinstance(key, str) and _is_json_value(item, seen) for key, item in mapping.items()
            )
        finally:
            seen.remove(obj_id)
    return False


def is_json_object(value: object) -> TypeGuard[JsonObject]:
    if not isinstance(value, dict):
        return False
    mapping = cast(dict[object, object], value)
    return all(
        isinstance(key, str) and _is_json_value(item, {id(mapping)})
        for key, item in mapping.items()
    )


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    if not isinstance(value, dict):
        return False
    mapping = cast(dict[object, object], value)
    return all(isinstance(key, str) for key in mapping)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def is_integer(value: object) -> TypeGuard[int]:
    # JSON true and false decode to bool, which is an int subclass.
    return isinstance(value, int) and not isinstance(value, bool)


def records(value: object) -> list[dict[str, object]]:
    """Keep the objects in a JSON list; anything else gives an empty list."""
    return [item for item in value if is_object(item)] if is_list(value) else []
