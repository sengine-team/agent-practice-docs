"""Read a document's declared kind and how much of it is code, tables and lists."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from agent_practice_docs.writing.scan.document import ProseScope, Span


_FM_KIND = re.compile(r"^\s*kind\s*:\s*(.+?)\s*$", re.IGNORECASE)
_AI_HEADING = re.compile(r"^\s*##\s+agent\s+index\s*$", re.IGNORECASE)
_AI_KIND = re.compile(r"^\s*-\s*\*\*kind:\*\*\s*(.+?)\s*$", re.IGNORECASE)
_HEADING_LINE = re.compile(r"^\s*#{1,6}(?:\s|$)")
_CHECKBOX_LINE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+\[[ xX]\]\s+")
_LIST_LINE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")


def _clean_kind(raw: str) -> str | None:
    cleaned = raw.strip().strip("'\"").strip().casefold()
    if not cleaned or ("{{" in cleaned and "}}" in cleaned):
        return None
    return cleaned


def _lines(scope: ProseScope) -> Iterator[tuple[int, bytes]]:
    """Yield each source line with the byte offset it starts at."""
    offset = 0
    for raw_line in scope.source.splitlines(keepends=True):
        yield offset, raw_line
        offset += len(raw_line)


def _spans_of(scope: ProseScope, prefixes: tuple[str, ...]) -> list[Span]:
    return [(r.start, r.end) for r in scope.protected if r.key.startswith(prefixes)]


def _in_spans(spans: list[Span], pos: int) -> bool:
    return any(left <= pos < right for left, right in spans)


def extract_doc_kind(scope: ProseScope) -> str | None:
    """Return the declared kind, the Agent Index winning over frontmatter."""
    fm_spans = _spans_of(scope, ("markdown:frontmatter:",))
    code_spans = _spans_of(scope, ("markdown:fence:", "markdown:code_block:"))
    fm_kind: str | None = None
    body: list[str] = []
    for start, raw_line in _lines(scope):
        line = raw_line.decode("utf-8", errors="replace").lstrip("\ufeff")
        if _in_spans(fm_spans, start):
            if fm_kind is None and (match := _FM_KIND.match(line)):
                fm_kind = _clean_kind(match.group(1))
        elif not _in_spans(code_spans, start):
            body.append(line)
    found, kind = _agent_index_kind(body)
    return (kind or fm_kind) if found else fm_kind


def _agent_index_kind(lines: list[str]) -> tuple[bool, str | None]:
    """Find the first kind entry of an Agent Index section."""
    in_index = False
    for line in lines:
        if _AI_HEADING.match(line):
            in_index = True
        elif in_index and _HEADING_LINE.match(line):
            in_index = False
        elif in_index and (match := _AI_KIND.match(line)):
            return True, _clean_kind(match.group(1))
    return False, None


def protected_ratios(scope: ProseScope) -> tuple[float, float]:
    front_bytes = sum(
        r.end - r.start
        for r in scope.protected
        if r.key.startswith(("markdown:frontmatter:", "markdown:bom:"))
    )
    body_bytes = max(0, len(scope.source) - front_bytes)
    if not body_bytes:
        return 0.0, 0.0
    block_ct = sum(
        r.end - r.start
        for r in scope.protected
        if r.key.startswith(("markdown:fence:", "markdown:code_block:", "markdown:table_open:"))
    )
    inline_code = sum(
        r.end - r.start for r in scope.protected if r.key.startswith("markdown:backticks:")
    )
    return round(block_ct / body_bytes, 4), round((block_ct + inline_code) / body_bytes, 4)


def _classify_body_line(line: str, *, in_code_or_table: bool) -> str | None:
    if not line:
        return None
    if in_code_or_table:
        return "structured"
    if _HEADING_LINE.match(line) or line.startswith("<!--"):
        return None
    if _CHECKBOX_LINE.match(line):
        return "checklist"
    return "structured" if _LIST_LINE.match(line) else "prose"


def line_structure(scope: ProseScope) -> tuple[int, int, int, float]:
    fm_spans = _spans_of(scope, ("markdown:frontmatter:",))
    ct_spans = _spans_of(scope, ("markdown:fence:", "markdown:code_block:", "markdown:table_open:"))
    checklist = structured = body = structured_bytes = body_bytes = 0
    for start, raw_line in _lines(scope):
        if _in_spans(fm_spans, start):
            continue
        line = raw_line.decode("utf-8", errors="replace").strip()
        kind = _classify_body_line(line, in_code_or_table=_in_spans(ct_spans, start))
        if kind is None:
            continue
        body += 1
        body_bytes += len(raw_line)
        if kind in ("checklist", "structured"):
            structured += 1
            structured_bytes += len(raw_line)
            checklist += int(kind == "checklist")
    return (
        checklist,
        structured,
        body,
        (round(structured_bytes / body_bytes, 4) if body_bytes else 0.0),
    )
