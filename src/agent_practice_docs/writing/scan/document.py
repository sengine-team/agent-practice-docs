"""The mapped document: its source map, its blocks, its protected regions and its parser."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from markdown_it import MarkdownIt

if TYPE_CHECKING:
    from collections.abc import Iterator

# Replaces bytes of a block's text that no rule may read.
SKIP = "\0"

type Span = tuple[int, int]
type SectionPath = tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class SectionPosition:
    section: int
    block: Span


@dataclass(frozen=True)
class Region:
    key: str
    start: int
    end: int
    position: SectionPosition | None = None

    @property
    def span(self) -> Span:
        return self.start, self.end


@dataclass(frozen=True)
class ScopeContract:
    editable: Span | None = None
    regions: tuple[Region, ...] = ()
    anchor_lines: frozenset[int] = frozenset()
    anchor_issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class InlineReference:
    syntax_span: Span
    value_span: Span
    value: str


@dataclass(frozen=True)
class Block:
    kind: str
    text: str
    offsets: tuple[Span, ...]
    references: tuple[InlineReference, ...]
    link_labels: tuple[Span, ...]
    row_context: str = ""
    column_label: str = ""

    def span(self, start: int, end: int) -> Span:
        return self.offsets[start][0], self.offsets[end - 1][1]


@dataclass(frozen=True)
class ProseScope:
    source: bytes
    blocks: tuple[Block, ...]
    protected: tuple[Region, ...]
    sections: tuple[SectionPath, ...]
    issues: tuple[str, ...]
    cells: tuple[Block, ...] = ()


@dataclass(frozen=True)
class Source:
    text: str
    lines: tuple[str, ...]
    line_starts: tuple[int, ...]
    offsets: tuple[Span, ...]

    @classmethod
    def from_bytes(cls, source: bytes) -> Source:
        text = source.decode("utf-8")
        offset = 0
        line_starts = [0]
        chars: list[str] = []
        offsets: list[Span] = []
        for match in re.finditer(r"\r\n|[\s\S]", text):
            raw = match.group()
            char = "\n" if raw in ("\r\n", "\r") else raw
            end = offset + len(raw.encode())
            chars.append(char)
            offsets.append((offset, end))
            if char == "\n":
                line_starts.append(len(chars))
            offset = end
        normalized = "".join(chars)
        return cls(
            normalized,
            tuple(normalized.split("\n")),
            tuple(line_starts),
            tuple(offsets),
        )

    def bytes_for(self, start: int, end: int) -> Span:
        return self.offsets[start][0], self.offsets[end - 1][1]

    def line_bytes(self, start: int, end: int) -> Span:
        first = self.line_starts[start]
        last = self.line_starts[end] if end < len(self.line_starts) else len(self.text)
        return self.bytes_for(first, last)


def markdown() -> MarkdownIt:
    parser = MarkdownIt("commonmark", {"inline_definitions": True})
    parser.enable("table")
    return parser


def markdown_source(source: Source) -> tuple[str, int]:
    """Hide frontmatter and the BOM while preserving parser line numbers."""
    text = source.text
    if text.startswith("\ufeff"):
        text = text[1:]
    if source.lines[0].lstrip("\ufeff") != "---":
        return text, 0
    end = next(
        (i for i, line in enumerate(source.lines[1:], 1) if line in ("---", "...")),
        None,
    )
    if end is None:
        raise ValueError("Open YAML frontmatter has no closing delimiter.")
    return "\n" * (end + 1) + "\n".join(source.lines[end + 1 :]), end + 1


def inline_reference(text: str, kind: str, start: int, end: int) -> InlineReference | None:
    if kind == "backticks":
        raw = text[start:end]
        delimiter = len(raw) - len(raw.lstrip("`"))
    elif kind == "autolink":
        delimiter = 1
    else:
        return None
    inner = text[start + delimiter : end - delimiter]
    value = inner.strip()
    if not value or any(char.isspace() for char in value):
        return None
    value_start = start + delimiter + len(inner) - len(inner.lstrip())
    return InlineReference((start, end), (value_start, value_start + len(value)), value)


def validate_contract(contract: ScopeContract, source: bytes, offsets: tuple[Span, ...]) -> None:
    boundaries = {0, *(end for _, end in offsets)}
    ranges = [region.span for region in contract.regions]
    if contract.editable is not None:
        ranges.append(contract.editable)
    if any(
        start not in boundaries or end not in boundaries or start > end for start, end in ranges
    ):
        raise ValueError("A contract range is outside the source or splits a source character.")
    if any(not region.key or region.start == region.end for region in contract.regions):
        raise ValueError("Protected regions need a key and a nonempty range.")
    keys = [region.key for region in contract.regions]
    if len(set(keys)) != len(keys):
        raise ValueError("Protected region keys must be unique.")
    if b"\x00" in source:
        raise ValueError("Markdown contains a NUL byte.")


def container_prefixes(
    raw: Source, content: str, token_map: list[int], positions: list[int]
) -> Iterator[Span]:
    starts = (position for i, position in enumerate(positions) if i == 0 or content[i - 1] == "\n")
    for line_index, start in zip(range(token_map[0], token_map[1]), starts, strict=True):
        line_start = raw.line_starts[line_index]
        if raw.text[line_start:start].strip().lstrip("\ufeff"):
            yield raw.bytes_for(line_start, start)


def next_section(path: SectionPath, level: int, title: str) -> SectionPath:
    parents = tuple(heading for heading in path if heading[0] < level)
    return (*parents, (level, " ".join(title.split())))
