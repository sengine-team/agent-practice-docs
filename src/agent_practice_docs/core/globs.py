"""Validate and match the repo-relative glob patterns used in configuration."""

from __future__ import annotations

import fnmatch
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

PATH_SEP = "/"
_NON_GLOB_MARKERS = ("*", "?", "[", "]")


def _class_end(pattern: str, start: int) -> int:
    """Return the index of the ``]`` closing the class opened at *start*, or -1."""
    j = start + 1
    if j < len(pattern) and pattern[j] in {"!", "^"}:
        j += 1
    if j < len(pattern) and pattern[j] == "]":
        j += 1
    return pattern.find("]", j)


def _validate_pattern(pattern: str) -> None:
    i = 0
    while i < len(pattern):
        if pattern[i] == "]":
            raise ValueError(f"invalid glob pattern {pattern!r}")
        if pattern[i] == "[":
            i = _class_end(pattern, i)
            if i == -1:
                raise ValueError(f"invalid glob pattern {pattern!r}")
        i += 1


def _glob_match(path: str, pattern: str) -> bool:
    try:
        path_parts = tuple(part for part in path.split(PATH_SEP) if part)
        pattern_parts = tuple(part for part in pattern.split(PATH_SEP) if part)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid glob pattern {pattern!r}") from exc
    return _match_segments(path_parts, pattern_parts)


def _match_segments(path_parts: tuple[str, ...], pattern_parts: tuple[str, ...]) -> bool:
    if not pattern_parts:
        return not path_parts
    head, *tail_list = pattern_parts
    tail = tuple(tail_list)
    if head == "**":
        return _match_segments(path_parts, tail) or (
            bool(path_parts) and _match_segments(path_parts[1:], pattern_parts)
        )
    return (
        bool(path_parts)
        and fnmatch.fnmatchcase(path_parts[0], head)
        and _match_segments(path_parts[1:], tail)
    )


def _normalize_pattern(pattern: str) -> str:
    return pattern.replace("\\", PATH_SEP).strip()


def has_glob_magic(pattern: str) -> bool:
    return any(ch in pattern for ch in _NON_GLOB_MARKERS)


def normalize_patterns(patterns: Iterable[object], label: str) -> list[str]:
    normalized: list[str] = []
    for pattern in patterns:
        if not isinstance(pattern, str):
            raise ValueError(f"invalid glob pattern for {label}: {pattern!r}")
        if not pattern:
            continue
        normalized_pattern = _normalize_pattern(pattern)
        _validate_pattern(normalized_pattern)
        normalized.append(normalized_pattern)
    return normalized


def matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(_glob_match(path, pattern) for pattern in patterns)
