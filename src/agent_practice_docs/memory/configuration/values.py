"""Narrow decoded values and check single configuration tables, keys, identifiers and paths."""

from __future__ import annotations

from collections.abc import Mapping as MappingABC
from typing import TYPE_CHECKING, TypeGuard

from agent_practice_docs.memory.configuration.model import (
    MAX_IDENTIFIER_LENGTH,
    MAX_REPO_CONFIG_VALUE_LENGTH,
    MemoryConfigError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


def is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def is_object_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, MappingABC)


def require_table(raw: object, label: str) -> dict[str, object]:
    if not is_object_mapping(raw):
        raise MemoryConfigError(f"{label} must be a table")
    table: dict[str, object] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            raise MemoryConfigError(f"{label} contains a non-string key")
        table[key] = value
    return table


def require_exact_keys(table: Mapping[str, object], allowed: set[str], label: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise MemoryConfigError(f"{label} has unknown fields: {', '.join(unknown)}")


def validate_absolute_path(path: Path, label: str) -> None:
    if not path.is_absolute():
        raise MemoryConfigError(f"{label} must be absolute: {path}")


def parse_optional_repo_value(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise MemoryConfigError(f"{label} must be a nonempty string when set")
    if len(value) > MAX_REPO_CONFIG_VALUE_LENGTH:
        raise MemoryConfigError(
            f"{label} must be at most {MAX_REPO_CONFIG_VALUE_LENGTH} characters"
        )
    if contains_control_character(value):
        raise MemoryConfigError(f"{label} must not contain control characters")
    return value


def validate_identifier(value: str, label: str) -> None:
    if not value or len(value) > MAX_IDENTIFIER_LENGTH:
        raise MemoryConfigError(
            f"{label} must contain 1 through {MAX_IDENTIFIER_LENGTH} characters"
        )
    if value.startswith("-") or value.endswith("-"):
        raise MemoryConfigError(f"{label} must not start or end with a hyphen")
    if any(character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in value):
        raise MemoryConfigError(f"{label} must use lowercase letters, digits, and hyphens")


def contains_control_character(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)
