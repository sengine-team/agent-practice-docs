"""Locate fenced and indented code in Markdown, where references are not live."""

from __future__ import annotations

import re
from dataclasses import dataclass

_FENCE_LINE_RE = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})(?P<rest>[^\r\n]*)")


_BLOCKQUOTE_PREFIX_RE = re.compile(r"^[ \t]{0,3}>[ \t]?")


def ignored_code_spans(text: str) -> list[tuple[int, int]]:
    return [*_fenced_code_spans(text), *_indented_code_spans(text)]


@dataclass(frozen=True)
class _OpenFence:
    char: str
    length: int
    start: int
    in_blockquote: bool

    def is_closed_by(self, match: re.Match[str]) -> bool:
        fence = match.group("fence")
        return (
            fence[0] == self.char
            and len(fence) >= self.length
            and _is_closing_fence_rest(match.group("rest"))
        )


def _fenced_code_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    opened: _OpenFence | None = None
    offset = 0
    for line in text.splitlines(keepends=True):
        literal = opened is not None and not opened.in_blockquote
        match = _FENCE_LINE_RE.match(line if literal else _strip_blockquote_prefix(line))
        if match is not None:
            if opened is None:
                fence = match.group("fence")
                opened = _OpenFence(fence[0], len(fence), offset, _has_blockquote_prefix(line))
            elif opened.is_closed_by(match):
                spans.append((opened.start, offset + len(line)))
                opened = None
        offset += len(line)
    if opened is not None:
        spans.append((opened.start, len(text)))
    return spans


def _indented_code_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        marker_line = _strip_blockquote_prefix(line)
        if marker_line.startswith(("    ", "\t")):
            spans.append((offset, offset + len(line)))
        offset += len(line)
    return spans


def _strip_blockquote_prefix(line: str) -> str:
    out = line
    while True:
        match = _BLOCKQUOTE_PREFIX_RE.match(out)
        if match is None:
            return out
        out = out[match.end() :]


def _has_blockquote_prefix(line: str) -> bool:
    return _BLOCKQUOTE_PREFIX_RE.match(line) is not None


def _is_closing_fence_rest(rest: str) -> bool:
    return rest.strip(" \t\r\n") == ""


def inside_spans(position: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)
