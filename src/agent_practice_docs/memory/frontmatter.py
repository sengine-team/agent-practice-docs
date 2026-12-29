"""Split and validate a memory document's YAML frontmatter into bounded JSON values."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

import yaml
from yaml.tokens import AliasToken

from agent_practice_docs.memory.configuration.values import is_object_list, is_object_mapping
from agent_practice_docs.memory.reading.model import MemorySourceDiagnostic, diagnostic

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonValue

MAX_MEMORY_FRONTMATTER_DEPTH = 64
MAX_MEMORY_FRONTMATTER_NODES = 10_000


class _FrontmatterValidationError(ValueError):
    """A known frontmatter constraint with a diagnostic safe to disclose."""


@dataclass
class _FrontmatterBudget:
    remaining_nodes: int
    max_depth: int

    def consume(self, depth: int) -> None:
        if depth > self.max_depth:
            raise _FrontmatterValidationError("frontmatter exceeds the maximum depth")
        if self.remaining_nodes == 0:
            raise _FrontmatterValidationError("frontmatter exceeds the maximum node count")
        self.remaining_nodes -= 1


def split_frontmatter(
    root: Path, path: Path, text: str
) -> tuple[str, JsonValue | None] | MemorySourceDiagnostic:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text, None
    closing_index = next(
        (index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"), None
    )
    if closing_index is None:
        return diagnostic(
            "malformed_frontmatter", root, path, "opening frontmatter fence is unclosed"
        )
    try:
        frontmatter = _load_frontmatter("".join(lines[1:closing_index]))
    except (yaml.YAMLError, RecursionError, ValueError) as exc:
        return diagnostic("malformed_frontmatter", root, path, _failure_detail(exc))
    return "".join(lines[closing_index + 1 :]), frontmatter


def _load_frontmatter(raw_frontmatter: str) -> JsonValue | None:
    _reject_yaml_aliases(raw_frontmatter)
    loaded: object = yaml.safe_load(raw_frontmatter)
    budget = _FrontmatterBudget(
        remaining_nodes=MAX_MEMORY_FRONTMATTER_NODES,
        max_depth=MAX_MEMORY_FRONTMATTER_DEPTH,
    )
    return _yaml_to_json(loaded, set(), budget, depth=0)


def _failure_detail(exc: Exception) -> str:
    """Describe a frontmatter failure without echoing any source text."""
    if isinstance(exc, _FrontmatterValidationError):
        return str(exc)
    if isinstance(exc, yaml.YAMLError):
        return "frontmatter YAML is invalid"
    if isinstance(exc, RecursionError):
        return "frontmatter is too deeply nested"
    return "frontmatter contains unsupported values"


def _yaml_to_json(
    value: object, active: set[int], budget: _FrontmatterBudget, *, depth: int
) -> JsonValue | None:
    budget.consume(depth)
    if value is None or isinstance(value, str | bool | int):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _FrontmatterValidationError("frontmatter floating-point values must be finite")
        return value
    if is_object_list(value):
        return _yaml_list_to_json(value, active, budget, depth=depth)
    if is_object_mapping(value):
        return _yaml_mapping_to_json(value, active, budget, depth=depth)
    raise _FrontmatterValidationError("frontmatter contains an unsupported value type")


def _reject_yaml_aliases(raw_frontmatter: str) -> None:
    loader = yaml.SafeLoader(raw_frontmatter)
    try:
        while loader.check_token():
            if loader.check_token(AliasToken):
                raise _FrontmatterValidationError("frontmatter aliases are not supported")
            _consume_yaml_token(loader)
    finally:
        loader.dispose()


def _consume_yaml_token(loader: object) -> None:
    """Advance a PyYAML scanner through its intentionally incomplete stub boundary."""
    candidate = getattr(loader, "get_token", None)
    if not callable(candidate):
        raise _FrontmatterValidationError("frontmatter token scanner cannot advance")
    consumed: object = candidate()
    if consumed is None:
        raise _FrontmatterValidationError("frontmatter token scanner ended unexpectedly")


def _yaml_list_to_json(
    value: list[object], active: set[int], budget: _FrontmatterBudget, *, depth: int
) -> list[JsonValue]:
    identity = id(value)
    if identity in active:
        raise _FrontmatterValidationError("frontmatter must not contain recursive aliases")
    active.add(identity)
    try:
        return [_yaml_to_json(item, active, budget, depth=depth + 1) for item in value]
    finally:
        active.remove(identity)


def _yaml_mapping_to_json(
    value: Mapping[object, object], active: set[int], budget: _FrontmatterBudget, *, depth: int
) -> dict[str, JsonValue]:
    identity = id(value)
    if identity in active:
        raise _FrontmatterValidationError("frontmatter must not contain recursive aliases")
    active.add(identity)
    try:
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise _FrontmatterValidationError("frontmatter mapping keys must be strings")
            result[key] = _yaml_to_json(item, active, budget, depth=depth + 1)
        return result
    finally:
        active.remove(identity)
