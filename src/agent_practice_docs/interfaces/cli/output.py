"""Print a command's result as JSON or as plain lines."""

from __future__ import annotations

import dataclasses
import enum
import json as _json
from typing import TYPE_CHECKING, cast

import typer

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.type_defs import JsonValue


def _unwrapped(value: object) -> object:
    """Return what an enum, model or dataclass holds, and any other value unchanged."""
    if isinstance(value, enum.Enum):
        return value.value
    if callable(to_json_method := getattr(value, "to_json", None)):
        return to_json_method()
    if callable(model_dump := getattr(value, "model_dump", None)):
        return model_dump(mode="json")
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    return value


def jsonable(value: object) -> JsonValue:
    held = _unwrapped(value)
    if held is not value:
        return jsonable(held)
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in cast("dict[object, object]", value).items()}
    if isinstance(value, tuple | list):
        return [jsonable(item) for item in cast("Sequence[object]", value)]
    return str(value)
    if callable(to_json_method := getattr(value, "to_json", None)):
        return jsonable(to_json_method())
    if callable(model_dump := getattr(value, "model_dump", None)):
        return jsonable(model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in cast("dict[object, object]", value).items()}
    if isinstance(value, tuple | list):
        return [jsonable(item) for item in cast("Sequence[object]", value)]
    return str(value)


def echo_json(value: object) -> None:
    typer.echo(_json.dumps(jsonable(value), indent=2))


def echo_lines(*lines: str) -> None:
    typer.echo("\n".join(lines))
