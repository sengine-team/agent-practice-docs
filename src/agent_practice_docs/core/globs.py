"""Validate and match the repo-relative glob patterns used in configuration."""

from __future__ import annotations

import fnmatch
import functools
import re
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


_GLOB_TOKEN_RE = re.compile(r"\*|\?|\[[!^]?\]?[^\]]*\]|.", re.DOTALL)


def _replace_token(match: re.Match[str]) -> str:
    tok = match.group(0)
    if tok == "*":
        return "[^/]*"
    if tok == "?":
        return "[^/]"
    if len(tok) > 1:
        return "(?!/)" + fnmatch.translate(tok).removeprefix("(?s:").removesuffix(r")\Z")
    return re.escape(tok)


def _part_regex(part: str, index: int, parts: list[str]) -> str:
    if part == "**":
        if index == 0:
            return "(?:[^/]+/)*"
        return "(?:/.*)?" if index == len(parts) - 1 else "/(?:[^/]+/)*"
    prefix = "/" if index > 0 and parts[index - 1] != "**" else ""
    return prefix + _GLOB_TOKEN_RE.sub(_replace_token, part)


@functools.lru_cache(maxsize=512)
def _compile_glob(pattern: str) -> re.Pattern[str]:
    parts = [p for p in pattern.split(PATH_SEP) if p]
    collapsed = [p for i, p in enumerate(parts) if p != "**" or i == 0 or parts[i - 1] != "**"]
    if not collapsed:
        return re.compile(r"\A\Z")
    if collapsed == ["**"]:
        return re.compile(r"\A.*\Z", re.DOTALL)
    body = "".join(_part_regex(p, i, collapsed) for i, p in enumerate(collapsed))
    return re.compile(rf"\A{body}\Z", re.DOTALL)


def _glob_match(path: str, pattern: str) -> bool:
    try:
        compiled = _compile_glob(pattern)
        norm = (
            path.strip(PATH_SEP)
            if "//" not in path
            else PATH_SEP.join(p for p in path.split(PATH_SEP) if p)
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid glob pattern {pattern!r}") from exc
    return compiled.match(norm) is not None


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
