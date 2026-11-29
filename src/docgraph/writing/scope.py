"""Extract editable Markdown with a source map and exact protected regions."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import TYPE_CHECKING, final

from markdown_it import MarkdownIt
from markdown_it.rules_inline import (
    autolink,
    backtick,
    entity,
    escape,
    html_inline,
    image,
    link,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from markdown_it.rules_inline import StateInline
    from markdown_it.token import Token
    from markdown_it.utils import EnvType

type Span = tuple[int, int]
type SectionPath = tuple[tuple[int, str], ...]
_SKIP = "\0"
_CITATION = re.compile(r"\[(?:[A-Z]+\d+)(?:\s*,\s*[A-Z]+\d+)*\]")
_PREFIX = re.compile(r"(?:[ \t]|> ?|(?:[-+*]|\d+[.)]) +|#{1,6} +|\[[ xX]\] +)*")
_SUFFIX = re.compile(r"\s*#*\s*")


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


def _mapping(
    source: Source, token: Token, token_map: list[int], *, heading: bool
) -> list[int] | None:
    positions: list[int] = []
    for index, fragment in enumerate(token.content.split("\n"), start=token_map[0]):
        raw = source.lines[index]
        line = raw.removeprefix("\ufeff") if index == 0 else raw
        bom = len(raw) - len(line)
        candidates = [
            match.start()
            for match in re.finditer(re.escape(fragment), line)
            if _PREFIX.fullmatch(line[: match.start()])
            and (
                not line[match.end() :].strip()
                or (heading and _SUFFIX.fullmatch(line[match.end() :]))
            )
        ]
        if len(candidates) != 1:
            return None
        start = source.line_starts[index] + candidates[0] + bom
        if positions:
            positions.append(source.line_starts[index] - 1)
        positions.extend(range(start, start + len(fragment)))
    return positions


@dataclass(frozen=True)
class _Inline:
    spans: tuple[tuple[str, int, int], ...]
    unsupported: bool
    link_labels: tuple[Span, ...]


def _inline_ranges(parser: MarkdownIt, env: EnvType, text: str) -> _Inline:
    # Wrap the parser's recognizers so repeated labels and identical code spans
    # retain distinct source positions. Position changes in silent lookahead
    # are skipped by design.
    spans: list[tuple[str, int, int]] = []
    link_labels: list[Span] = []
    unsupported = False
    outer_state: StateInline | None = None

    def record(
        name: str, rule: Callable[[StateInline, bool], bool]
    ) -> Callable[[StateInline, bool], bool]:
        def traced(state: StateInline, silent: bool) -> bool:
            nonlocal outer_state, unsupported
            if outer_state is None:
                outer_state = state
            if state is not outer_state:
                # Image alt text has its own substring and position space.
                return rule(state, silent)
            start = state.pos
            label_end = (
                state.md.helpers.parseLinkLabel(state, start, True)
                if not silent and name == "link" and state.src[start : start + 1] == "["
                else -1
            )
            if not rule(state, silent):
                return False
            if silent:
                return True
            end = state.pos
            if name == "link" and label_end >= 0:
                link_labels.append((start + 1, label_end))
            if name in ("entity", "html_inline"):
                unsupported = True
            elif (
                name == "link"
                and label_end >= 0
                and state.src[label_end + 1 : end] not in ("", "[]")
            ):
                spans.extend([("link-open", start, start + 1), ("link-target", label_end, end)])
            else:
                spans.append((name, start, end))
            return True

        return traced

    rules = {
        "backticks": backtick,
        "escape": escape,
        "link": link,
        "image": image,
        "autolink": autolink,
        "html_inline": html_inline,
        "entity": entity,
    }
    for name, rule in rules.items():
        parser.inline.ruler.at(name, record(name, rule))
    try:
        parser.inline.parse(text, parser, env, [])
    finally:
        for name, rule in rules.items():
            parser.inline.ruler.at(name, rule)
    for match in _CITATION.finditer(text):
        if not any(start < match.end() and match.start() < end for _, start, end in spans):
            spans.append(("citation", match.start(), match.end()))
    return _Inline(tuple(sorted(spans, key=lambda item: item[1])), unsupported, tuple(link_labels))


@dataclass(frozen=True)
class InlineLink:
    """One link with a target, located by its source bytes."""

    destination: str
    span: Span
    label: Span
    heading_line: int | None


def _block_links(
    parser: MarkdownIt,
    env: EnvType,
    text: str,
    offsets: tuple[Span, ...],
    heading_line: int | None,
) -> list[InlineLink]:
    inline = _inline_ranges(parser, env, text)
    opens = {end: start - 1 for start, end in inline.link_labels}
    links: list[InlineLink] = []
    for kind, label_end, end in inline.spans:
        start = opens.get(label_end)
        if kind != "link-target" or start is None:
            continue
        # The label's own position space stays valid in the snippet; the
        # document env supplies reference definitions.
        parsed = parser.parseInline(text[start:end], env)
        href = next(
            (
                child.attrGet("href")
                for token in parsed
                for child in token.children or ()
                if child.type == "link_open"
            ),
            None,
        )
        if not isinstance(href, str):
            continue
        links.append(
            InlineLink(
                href,
                (offsets[start][0], offsets[end - 1][1]),
                (offsets[start][1], offsets[label_end - 1][1]),
                heading_line,
            )
        )
    return links


def inline_links(source: bytes) -> tuple[InlineLink, ...]:
    """Locate the links in paragraphs and headings by their source bytes.

    Links in tables, image text or unmapped blocks are not listed.
    """
    raw = Source.from_bytes(source)
    parser = markdown()
    doc, _ = markdown_source(raw)
    env: EnvType = {}
    tokens = parser.parse(doc, env)
    links: list[InlineLink] = []
    for opener, token in pairwise(tokens):
        token_map = token.map
        if token.type != "inline" or not token_map:
            continue
        if opener.type not in {"paragraph_open", "heading_open"}:
            continue
        heading = opener.type == "heading_open"
        positions = _mapping(raw, token, token_map, heading=heading)
        if positions is None or len(positions) != len(token.content):
            continue
        offsets = tuple(raw.offsets[i] for i in positions)
        line = token_map[0] + 1 if heading else None
        links.extend(_block_links(parser, env, token.content, offsets, line))
    return tuple(links)


def _reference(text: str, kind: str, start: int, end: int) -> InlineReference | None:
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


def _validated(contract: ScopeContract, source: bytes, offsets: tuple[Span, ...]) -> None:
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


type Limits = tuple[int, int, list[Span]]


def _masked(first: int, last: int, limits: Limits) -> bool:
    """Say whether bytes ``first:last`` leave the editable range or touch a fixed span."""
    limit_start, limit_end, fixed = limits
    return (
        first < limit_start
        or last > limit_end
        or any(first < right and left < last for left, right in fixed)
    )


def _locate_cell(raw: Source, token: Token, cursor: int) -> tuple[tuple[Span, ...] | None, int]:
    """Find a cell's source bytes on its row line, searching from ``cursor``."""
    token_map = token.map
    if not token_map or not token.content:
        return None, cursor
    line_index = token_map[0]
    full = raw.lines[line_index]
    line = full.removeprefix("\ufeff") if line_index == 0 else full
    found = line.find(token.content, cursor)
    if found < 0:
        return None, cursor
    start = raw.line_starts[line_index] + found + len(full) - len(line)
    offsets = tuple(raw.offsets[i] for i in range(start, start + len(token.content)))
    return offsets, found + len(token.content)


def _cell_block(
    parser: MarkdownIt,
    env: EnvType,
    raw: Source,
    token: Token,
    cursor: int,
    limits: Limits,
) -> tuple[Block | None, int]:
    """Map one table cell to a read-only block; None when it cannot be mapped."""
    offsets, cursor = _locate_cell(raw, token, cursor)
    if offsets is None:
        return None, cursor
    inline = _inline_ranges(parser, env, token.content)
    if inline.unsupported:
        return None, cursor
    chars = list(token.content)
    references: list[InlineReference] = []
    limit_start, limit_end, _ = limits
    for kind, left, right in inline.spans:
        chars[left:right] = [_SKIP] * (right - left)
        if limit_start <= offsets[left][0] and offsets[right - 1][1] <= limit_end:
            reference = _reference(token.content, kind, left, right)
            if reference is not None:
                references.append(reference)
    for i, (first, last) in enumerate(offsets):
        if _masked(first, last, limits):
            chars[i] = _SKIP
    block = Block("cell", "".join(chars), offsets, tuple(references), inline.link_labels)
    return block, cursor


@dataclass(frozen=True)
class _Cell:
    block: Block | None
    content: str
    column: int


def _with_row_context(row: list[_Cell], header: list[str]) -> list[Block]:
    """Attach the other cells' text and the column heading to each mapped cell."""
    return [
        replace(
            cell.block,
            row_context=" ".join(c.content for c in row if c is not cell),
            column_label=(
                header[cell.column].strip().casefold() if cell.column < len(header) else ""
            ),
        )
        for cell in row
        if cell.block is not None
    ]


@final
class _TableReader:
    """Collect table cells as read-only blocks, one token at a time.

    Cells are advisory only: one that cannot be mapped is skipped without
    touching scope issues or coverage.
    """

    def __init__(
        self,
        parser: MarkdownIt,
        env: EnvType,
        raw: Source,
        contract: ScopeContract,
    ) -> None:
        self._parser = parser
        self._env = env
        self._raw = raw
        end = raw.offsets[-1][1] if raw.offsets else 0
        start, stop = contract.editable or (0, end)
        self._limits: Limits = (
            start,
            stop,
            [region.span for region in contract.regions],
        )
        self._in_table = False
        self._in_header = False
        self._header: list[str] = []
        self._row: list[_Cell] = []
        self._cursor = 0
        self.cells: list[Block] = []

    def feed(self, token: Token) -> None:
        kind = token.type
        if kind == "table_open":
            self._in_table, self._header = True, []
        elif kind == "table_close":
            self._in_table = False
        elif not self._in_table:
            return
        elif kind in {"thead_open", "thead_close"}:
            self._in_header = kind == "thead_open"
        elif kind == "tr_open":
            self._row, self._cursor = [], 0
        elif kind == "tr_close":
            self.cells.extend(_with_row_context(self._row, self._header))
        elif kind == "inline":
            self._cell(token)

    def _cell(self, token: Token) -> None:
        if self._in_header:
            self._header.append(token.content)
        block, self._cursor = _cell_block(
            self._parser, self._env, self._raw, token, self._cursor, self._limits
        )
        self._row.append(_Cell(block, token.content, len(self._row)))


def _should_map_block(span: Span, limits: Limits) -> bool:
    first, last = span
    limit_start, limit_end, fixed = limits
    return (
        limit_start < last
        and first < limit_end
        and not any(start <= first and last <= end for start, end in fixed)
    )


def _container_prefixes(
    raw: Source, content: str, token_map: list[int], positions: list[int]
) -> Iterator[Span]:
    starts = (position for i, position in enumerate(positions) if i == 0 or content[i - 1] == "\n")
    for line_index, start in zip(range(token_map[0], token_map[1]), starts, strict=True):
        line_start = raw.line_starts[line_index]
        if raw.text[line_start:start].strip().lstrip("\ufeff"):
            yield raw.bytes_for(line_start, start)


def _next_section(path: SectionPath, level: int, title: str) -> SectionPath:
    parents = tuple(heading for heading in path if heading[0] < level)
    return (*parents, (level, " ".join(title.split())))


def extract_scope(source: bytes, contract: ScopeContract) -> ProseScope:
    raw = Source.from_bytes(source)
    _validated(contract, source, raw.offsets)
    parser = markdown()
    doc, front_lines = markdown_source(raw)
    env: EnvType = {}
    tokens = parser.parse(doc, env)
    protected = [Region(f"authority:{r.key}", r.start, r.end) for r in contract.regions]
    fixed = [r.span for r in contract.regions]
    issues = list(contract.anchor_issues)
    counts: Counter[str] = Counter()
    blocks: list[Block] = []
    sections: list[SectionPath] = [()]
    limit_start, limit_end = contract.editable or (0, len(source))
    limits: Limits = (limit_start, limit_end, fixed)
    tables = _TableReader(parser, env, raw, contract)

    def protect(kind: str, span: Span, *, position: SectionPosition | None = None) -> None:
        if span[0] >= span[1]:
            return
        counts[kind] += 1
        protected.append(Region(f"markdown:{kind}:{counts[kind]}", *span, position))

    def mask_prose(
        content: str, offsets: tuple[Span, ...], inline: _Inline, block_span: Span, *, heading: bool
    ) -> Block:
        position = SectionPosition(len(sections) - 1, block_span)
        chars = list(content)
        references: list[InlineReference] = []
        for kind, start, end in inline.spans:
            first, last = offsets[start][0], offsets[end - 1][1]
            protect(kind, (first, last), position=position)
            chars[start:end] = [_SKIP] * (end - start)
            if not _masked(first, last, limits):
                reference = _reference(content, kind, start, end)
                if reference is not None:
                    references.append(reference)
        for i, (start, end) in enumerate(offsets):
            if _masked(start, end, limits):
                chars[i] = _SKIP
        return Block(
            "heading" if heading else "paragraph",
            "".join(chars),
            offsets,
            tuple(references),
            inline.link_labels,
        )

    def read_inline(token: Token, opener: Token, token_map: list[int]) -> None:
        heading = opener.type == "heading_open"
        block_span = raw.line_bytes(*token_map)
        if not _should_map_block(block_span, limits):
            return
        if heading and (token_map[0] + 1 in contract.anchor_lines or contract.anchor_issues):
            protect("linked-heading", raw.line_bytes(*(opener.map or token_map)))
            return
        positions = _mapping(raw, token, token_map, heading=heading)
        if positions is None or len(positions) != len(token.content):
            issues.append(f"Line {token_map[0] + 1}: Markdown text could not be mapped to source.")
            protect("unmapped-block", block_span)
            return
        inline = _inline_ranges(parser, env, token.content)
        if inline.unsupported:
            issues.append(f"Line {token_map[0] + 1}: entity or inline HTML needs manual review.")
            protect("unmapped-block", block_span)
            return
        offsets = tuple(raw.offsets[i] for i in positions)
        if not heading:
            for span in _container_prefixes(raw, token.content, token_map, positions):
                protect("container-prefix", span)
        block = mask_prose(token.content, offsets, inline, block_span, heading=heading)
        if heading:
            syntax_end = raw.line_bytes(*(opener.map or token_map))[1]
            protect("heading-prefix", (block_span[0], offsets[0][0]))
            suffix_start = offsets[-1][1]
            tail = source[suffix_start:syntax_end]
            if tail.strip():
                protect("heading-suffix", (suffix_start, syntax_end))
        blocks.append(block)

    if front_lines:
        protect("frontmatter", raw.line_bytes(0, front_lines))
    elif source.startswith(b"\xef\xbb\xbf"):
        protect("bom", (0, 3))
    if contract.editable is not None:
        protect("outside-before", (0, limit_start))
        protect("outside-after", (limit_end, len(source)))

    for index, token in enumerate(tokens):
        tables.feed(token)
        if token.type == "heading_open":
            level = int(token.tag[1:])
            sections.append(_next_section(sections[-1], level, tokens[index + 1].content))
        token_map = token.map
        if not token_map:
            continue
        if token.type in {
            "fence",
            "code_block",
            "html_block",
            "definition",
            "hr",
            "table_open",
        }:
            span = raw.line_bytes(*token_map)
            position = SectionPosition(len(sections) - 1, span) if token.type == "hr" else None
            protect(token.type, span, position=position)
            fixed.append(span)
            continue
        if token.type == "inline" and token.content:
            read_inline(token, tokens[index - 1], token_map)
    return ProseScope(
        source,
        tuple(blocks),
        tuple(protected),
        tuple(sections),
        tuple(dict.fromkeys(issues)),
        tuple(tables.cells),
    )
