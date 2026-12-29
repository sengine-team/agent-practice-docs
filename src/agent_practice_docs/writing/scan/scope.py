"""Extract editable Markdown with a source map and exact protected regions."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, final

from agent_practice_docs.writing.scan.document import (
    SKIP,
    Block,
    ProseScope,
    Region,
    SectionPosition,
    Source,
    container_prefixes,
    inline_reference,
    markdown,
    markdown_source,
    next_section,
    validate_contract,
)
from agent_practice_docs.writing.scan.inline import (
    inline_ranges,
    source_positions,
)
from agent_practice_docs.writing.scan.tables import TableReader, masked

if TYPE_CHECKING:
    from markdown_it.token import Token
    from markdown_it.utils import EnvType

    from agent_practice_docs.writing.scan.document import (
        InlineReference,
        ScopeContract,
        SectionPath,
        Span,
    )
    from agent_practice_docs.writing.scan.inline import Inline
    from agent_practice_docs.writing.scan.tables import Limits


def _should_map_block(span: Span, limits: Limits) -> bool:
    first, last = span
    limit_start, limit_end, fixed = limits
    return (
        limit_start < last
        and first < limit_end
        and not any(start <= first and last <= end for start, end in fixed)
    )


_BLOCK_TOKENS = frozenset({"fence", "code_block", "html_block", "definition", "hr", "table_open"})


@final
class _ScopeBuilder:
    """Collect the blocks and protected regions of one document, token by token."""

    def __init__(self, raw: Source, contract: ScopeContract, source: bytes) -> None:
        self.raw = raw
        self.contract = contract
        self.source = source
        self.parser = markdown()
        self.env: EnvType = {}
        self.protected = [Region(f"authority:{r.key}", r.start, r.end) for r in contract.regions]
        self.fixed = [r.span for r in contract.regions]
        self.issues = list(contract.anchor_issues)
        self.counts: Counter[str] = Counter()
        self.blocks: list[Block] = []
        self.sections: list[SectionPath] = [()]
        start, end = contract.editable or (0, len(source))
        self.limits: Limits = (start, end, self.fixed)

    def protect(self, kind: str, span: Span, *, position: SectionPosition | None = None) -> None:
        if span[0] >= span[1]:
            return
        self.counts[kind] += 1
        self.protected.append(Region(f"markdown:{kind}:{self.counts[kind]}", *span, position))

    def protect_surroundings(self, front_lines: int) -> None:
        if front_lines:
            self.protect("frontmatter", self.raw.line_bytes(0, front_lines))
        elif self.source.startswith(b"\xef\xbb\xbf"):
            self.protect("bom", (0, 3))
        if self.contract.editable is not None:
            start, end = self.contract.editable
            self.protect("outside-before", (0, start))
            self.protect("outside-after", (end, len(self.source)))

    def read(self, tokens: list[Token], tables: TableReader) -> None:
        for index, token in enumerate(tokens):
            tables.feed(token)
            if token.type == "heading_open":
                level = int(token.tag[1:])
                title = tokens[index + 1].content
                self.sections.append(next_section(self.sections[-1], level, title))
            token_map = token.map
            if not token_map:
                continue
            if token.type in _BLOCK_TOKENS:
                self._read_whole_block(token.type, token_map)
            elif token.type == "inline" and token.content:
                self._read_inline(token, tokens[index - 1], token_map)

    def _read_whole_block(self, kind: str, token_map: list[int]) -> None:
        span = self.raw.line_bytes(*token_map)
        position = SectionPosition(len(self.sections) - 1, span) if kind == "hr" else None
        self.protect(kind, span, position=position)
        self.fixed.append(span)

    def _refuse(self, token_map: list[int], reason: str) -> None:
        self.issues.append(f"Line {token_map[0] + 1}: {reason}")
        self.protect("unmapped-block", self.raw.line_bytes(*token_map))

    def _read_inline(self, token: Token, opener: Token, token_map: list[int]) -> None:
        raw, contract = self.raw, self.contract
        heading = opener.type == "heading_open"
        if not _should_map_block(raw.line_bytes(*token_map), self.limits):
            return
        if heading and (token_map[0] + 1 in contract.anchor_lines or contract.anchor_issues):
            self.protect("linked-heading", raw.line_bytes(*(opener.map or token_map)))
            return
        positions = source_positions(raw, token, token_map, heading=heading)
        if positions is None or len(positions) != len(token.content):
            self._refuse(token_map, "Markdown text could not be mapped to source.")
            return
        inline = inline_ranges(self.parser, self.env, token.content)
        if inline.unsupported:
            self._refuse(token_map, "entity or inline HTML needs manual review.")
            return
        offsets = tuple(raw.offsets[i] for i in positions)
        if not heading:
            for span in container_prefixes(raw, token.content, token_map, positions):
                self.protect("container-prefix", span)
        block = self._mask_prose(token, offsets, inline, heading=heading)
        if heading:
            self._protect_heading(opener.map or token_map, token_map, offsets)
        self.blocks.append(block)

    def _protect_heading(
        self, opener_map: list[int], token_map: list[int], offsets: tuple[Span, ...]
    ) -> None:
        syntax_end = self.raw.line_bytes(*opener_map)[1]
        block_start = self.raw.line_bytes(*token_map)[0]
        self.protect("heading-prefix", (block_start, offsets[0][0]))
        suffix_start = offsets[-1][1]
        if self.source[suffix_start:syntax_end].strip():
            self.protect("heading-suffix", (suffix_start, syntax_end))

    def _mask_prose(
        self,
        token: Token,
        offsets: tuple[Span, ...],
        inline: Inline,
        *,
        heading: bool,
    ) -> Block:
        position = SectionPosition(
            len(self.sections) - 1, self.raw.line_bytes(*(token.map or [0, 0]))
        )
        content = token.content
        chars = list(content)
        references: list[InlineReference] = []
        for kind, start, end in inline.spans:
            first, last = offsets[start][0], offsets[end - 1][1]
            self.protect(kind, (first, last), position=position)
            chars[start:end] = [SKIP] * (end - start)
            if not masked(first, last, self.limits):
                reference = inline_reference(content, kind, start, end)
                if reference is not None:
                    references.append(reference)
        for i, (start, end) in enumerate(offsets):
            if masked(start, end, self.limits):
                chars[i] = SKIP
        return Block(
            "heading" if heading else "paragraph",
            "".join(chars),
            offsets,
            tuple(references),
            inline.link_labels,
        )


def extract_scope(source: bytes, contract: ScopeContract) -> ProseScope:
    raw = Source.from_bytes(source)
    validate_contract(contract, source, raw.offsets)
    builder = _ScopeBuilder(raw, contract, source)
    doc, front_lines = markdown_source(raw)
    tokens = builder.parser.parse(doc, builder.env)
    tables = TableReader(builder.parser, builder.env, raw, contract)
    builder.protect_surroundings(front_lines)
    builder.read(tokens, tables)
    return ProseScope(
        source,
        tuple(builder.blocks),
        tuple(builder.protected),
        tuple(builder.sections),
        tuple(dict.fromkeys(builder.issues)),
        tuple(tables.cells),
    )
