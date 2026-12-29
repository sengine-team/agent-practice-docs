"""Map table cells to read-only blocks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, final

from agent_practice_docs.writing.scan.document import SKIP, Block, inline_reference
from agent_practice_docs.writing.scan.inline import inline_ranges

if TYPE_CHECKING:
    from markdown_it import MarkdownIt
    from markdown_it.token import Token
    from markdown_it.utils import EnvType

    from agent_practice_docs.writing.scan.document import (
        InlineReference,
        ScopeContract,
        Source,
        Span,
    )


type Limits = tuple[int, int, list[Span]]


def masked(first: int, last: int, limits: Limits) -> bool:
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
    inline = inline_ranges(parser, env, token.content)
    if inline.unsupported:
        return None, cursor
    chars = list(token.content)
    references: list[InlineReference] = []
    limit_start, limit_end, _ = limits
    for kind, left, right in inline.spans:
        chars[left:right] = [SKIP] * (right - left)
        if limit_start <= offsets[left][0] and offsets[right - 1][1] <= limit_end:
            reference = inline_reference(token.content, kind, left, right)
            if reference is not None:
                references.append(reference)
    for i, (first, last) in enumerate(offsets):
        if masked(first, last, limits):
            chars[i] = SKIP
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
class TableReader:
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
