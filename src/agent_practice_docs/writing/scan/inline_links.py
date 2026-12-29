"""Locate the links in a Markdown document by their source bytes."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

from agent_practice_docs.writing.scan.document import Source, markdown, markdown_source
from agent_practice_docs.writing.scan.inline import inline_ranges, source_positions

if TYPE_CHECKING:
    from markdown_it import MarkdownIt
    from markdown_it.utils import EnvType

    from agent_practice_docs.writing.scan.document import Span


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
    *,
    heading_line: int | None,
) -> list[InlineLink]:
    inline = inline_ranges(parser, env, text)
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
        positions = source_positions(raw, token, token_map, heading=heading)
        if positions is None or len(positions) != len(token.content):
            continue
        offsets = tuple(raw.offsets[i] for i in positions)
        line = token_map[0] + 1 if heading else None
        links.extend(_block_links(parser, env, token.content, offsets, heading_line=line))
    return tuple(links)
