"""What the registered MCP tools share: result objects, closed value sets and the worker thread."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel

from agent_practice_docs.core.model import EdgeKind, Kind, Level, Status

type McpObject = dict[str, object]

# These mirror closed value sets the implementation enforces (search.py's VIEWS/BODY_MODES,
# graph.py's direction branches, Graph.neighbors' direction, and the writing_standard scope
# dispatch) so the JSON Schema sent to callers carries the valid values, not a bare ``string``.
SearchView = Literal["snippet", "compact", "agent_index"]

BodyMode = Literal[
    "none", "agent_index", "headings", "agent_index+headings", "section", "range", "full"
]

NeighborDirection = Literal["both", "in", "out"]

GraphFormat = Literal["json", "dot", "mermaid"]

WritingScope = Literal["communication", "doc"]

KindFilter = list[Kind]
LevelFilter = list[Level]
StatusFilter = list[Status]
EdgeKindFilter = list[EdgeKind]


def _unwrapped(value: object) -> object:
    """Return what a model, dataclass, enum or path holds, and any other value unchanged."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, Enum):
        return value.value
    return str(value) if isinstance(value, Path) else value


def jsonify(value: object) -> object:
    held = _unwrapped(value)
    if held is not value:
        return jsonify(held)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Mapping):
        mapping = cast("Mapping[object, object]", value)
        return {str(key): jsonify(item) for key, item in mapping.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        sequence = cast("Sequence[object]", value)
        return [jsonify(item) for item in sequence]
    return value


def as_mcp_object(value: object) -> McpObject:
    data = jsonify(value)
    if not isinstance(data, dict):
        raise TypeError("expected structured object result")
    return cast("McpObject", data)


def run_index_tool_in_thread[**P, T](
    function: Callable[P, T],
) -> Callable[P, Coroutine[None, None, T]]:
    """Keep synchronous index operations off FastMCP's event loop."""

    @functools.wraps(function)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        return await asyncio.to_thread(function, *args, **kwargs)

    return wrapper
