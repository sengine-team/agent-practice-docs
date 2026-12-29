"""Find the Agent Index block and the frontmatter block by scanning a document's lines."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from agent_practice_docs.core.type_defs import AgentAttrs

_INDEX_ROW = re.compile(r"^[-*]\s*\*\*(?P<key>[^:*]+):\*\*\s*(?P<val>.+?)\s*$")
_AGENT_INDEX_HEADING = re.compile(r"^\s{0,3}##\s+Agent Index\s*#*\s*$", re.IGNORECASE)
_BLOCK_TERMINATOR = re.compile(r"^\s{0,3}#{2,6}\s+")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_KEY_NORMALIZE = re.compile(r"[^0-9a-z]+")
_YAML_ROW = re.compile(r"^(?P<key>[^:#\n][^:]*)\s*:\s*(?P<val>.*)$")
_BULLET_START = re.compile(r"^[-*]\s")


def _scan_agent_index(lines: list[str]) -> tuple[AgentAttrs, tuple[int, int]] | None:
    """Scan the Agent Index block once, returning both its parsed fields and span.

    Returns ``(attrs, (start_line, end_line))`` where the line numbers are 1-based
    inclusive: ``start_line`` is the ``## Agent Index`` heading and ``end_line`` is
    the last bullet (or continuation) line consumed as content, never the block
    terminator. Returns ``None`` when there is no (non-fenced) Agent Index heading.

    This is the single source of truth shared by :func:`parse_agent_index` and
    :func:`agent_index_span` so their scanning logic can never desync.
    """
    out: AgentAttrs = {}
    heading_idx = -1
    end_idx = -1
    for i in _unfenced_lines(lines):
        if _AGENT_INDEX_HEADING.match(lines[i]):
            if heading_idx >= 0:
                # A second ``## Agent Index`` heading terminates the first block;
                # the first block is authoritative for both attrs and span so the
                # two can never describe different blocks.
                break
            heading_idx = end_idx = i
        elif heading_idx >= 0:
            if _BLOCK_TERMINATOR.match(lines[i]):
                break
            if i > end_idx and (m := _INDEX_ROW.match(lines[i].strip())):
                end_idx = _read_row(lines, i, m, out)
    if heading_idx < 0:
        return None
    return out, (heading_idx + 1, end_idx + 1)


def _unfenced_lines(lines: list[str]) -> Iterator[int]:
    """Yield the indexes of lines outside fenced code blocks, without the fences."""
    in_fence = False
    for i, line in enumerate(lines):
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            yield i


def _read_row(lines: list[str], start: int, row: re.Match[str], out: AgentAttrs) -> int:
    """Store one bullet with its wrapped lines in *out*; return its last line index."""
    end = start
    while end + 1 < len(lines) and _is_continuation_line(lines[end + 1]):
        end += 1
    if key := _normalize_key(row.group("key")):
        parts = [row.group("val"), *lines[start + 1 : end + 1]]
        out[key] = " ".join(part.strip() for part in parts)
    return end


def parse_agent_index(text: str) -> AgentAttrs | None:
    scanned = _scan_agent_index(text.splitlines())
    if scanned is None:
        return None
    out, _ = scanned
    return out or None


def agent_index_span(text: str) -> tuple[int, int] | None:
    """1-based inclusive line span of the Agent Index block.

    Runs from the ``## Agent Index`` heading line through the last bullet (or
    continuation) line before the block terminator. Returns ``None`` when there
    is no Agent Index block; a heading appearing inside a fenced code block is
    ignored, exactly as :func:`parse_agent_index` does.
    """
    scanned = _scan_agent_index(text.splitlines())
    if scanned is None:
        return None
    _, span = scanned
    return span


def _is_continuation_line(line: str) -> bool:
    """True for an indented line that wraps the previous bullet's value.

    A continuation line: is non-blank, carries leading indentation (so it is
    visually attached to the bullet above it), and does not itself start a
    new bullet, a fence, or a heading (which would terminate the block).
    """
    stripped = line.strip()
    if not stripped:
        return False
    if line == line.lstrip():
        return False
    if _FENCE.match(line) or _BLOCK_TERMINATOR.match(line):
        return False
    return not _BULLET_START.match(stripped)


def _normalize_key(key: str) -> str:
    return _KEY_NORMALIZE.sub("_", key.strip().lower()).strip("_")


def _scan_metadata_span(lines: list[str]) -> tuple[int, int] | None:
    """1-based inclusive span of the YAML frontmatter fence, or ``None``.

    The opening fence exists only when the first line is exactly ``---``; the
    close is the next ``---`` line. Returns ``None`` when the fence is absent or
    never closed. Shared by :func:`parse_metadata` and :func:`metadata_span`.
    """
    if not lines or lines[0].strip() != "---":
        return None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return (1, idx + 1)
    return None


def metadata_span(text: str) -> tuple[int, int] | None:
    """1-based inclusive line span of the YAML frontmatter block.

    Covers the opening ``---`` (line 1) through the closing ``---`` line. Returns
    ``None`` when there is no opening ``---`` on line 1 or the fence is unclosed.
    """
    return _scan_metadata_span(text.splitlines())


def parse_metadata(text: str) -> AgentAttrs | None:
    lines = text.splitlines()
    span = _scan_metadata_span(lines)
    if span is None:
        return None
    _, close = span
    out: AgentAttrs = {}
    for line in lines[1 : close - 1]:
        m = _YAML_ROW.match(line)
        if not m:
            continue
        key = _normalize_key(m.group("key"))
        if key:
            out[key] = m.group("val").strip()
    return out or None
