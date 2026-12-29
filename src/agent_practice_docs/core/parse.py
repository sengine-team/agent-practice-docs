from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import TYPE_CHECKING, override
from urllib.parse import unquote

from markdown_it import MarkdownIt
from mdit_py_plugins.front_matter import front_matter_plugin

from agent_practice_docs.core.doc_blocks import parse_agent_index, parse_metadata
from agent_practice_docs.core.slug import SlugCounter

if TYPE_CHECKING:
    from collections.abc import Sequence

    from markdown_it.token import Token

    from agent_practice_docs.core.type_defs import AgentAttrs

# Scan link-shaped text in Agent Index values and non-Markdown source lines.
INLINE_LINK_TARGET_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.\-]*:|//)", re.IGNORECASE)
_WINDOWS_DRIVE = re.compile(r"^[a-z]:[\\/]", re.IGNORECASE)


class _AgentPracticeDocsMarkdownIt(MarkdownIt):
    @override
    def validateLink(self, url: str) -> bool:
        # This parser analyzes links; it never renders or opens them. Keep file
        # URIs visible as external references without allowing repo path reads.
        return url.lower().startswith("file://") or super().validateLink(url)


class HtmlLinkParser(HTMLParser):
    """Collect anchor hrefs and their 1-based lines in the supplied HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, int]] = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            line, _ = self.getpos()
            self.links.extend(
                (value, line) for key, value in attrs if key == "href" and value is not None
            )


@dataclass
class ParsedLink:
    target: str
    anchor: str | None
    line: int | None
    is_image: bool
    is_external: bool


@dataclass
class ParsedHeading:
    text: str
    slug: str
    level: int
    line: int
    end_line: int


@dataclass
class ParsedDoc:
    title: str | None
    links: list[ParsedLink]
    heading_slugs: list[str]
    headings: list[ParsedHeading]
    agent_index: AgentAttrs | None
    metadata: AgentAttrs | None
    line_count: int
    word_count: int
    warnings: list[str] = field(default_factory=list)


def _parsed_link(href: str, line: int | None, *, is_image: bool = False) -> ParsedLink:
    path, _, anchor = href.partition("#")
    decoded_path = unquote(path)
    is_external = bool(_EXTERNAL.match(path)) and not bool(_WINDOWS_DRIVE.match(decoded_path))
    return ParsedLink(path, unquote(anchor) if anchor else None, line, is_image, is_external)


def _inline_links(token: Token, line: int | None) -> list[ParsedLink]:
    links: list[ParsedLink] = []
    for child in token.children or ():
        if child.type == "html_inline":
            html = HtmlLinkParser()
            html.feed(child.content)
            html.close()
            links.extend(_parsed_link(href.strip(), line) for href, _ in html.links if href.strip())
        elif child.type in ("link_open", "image"):
            href = child.attrs.get("href") or child.attrs.get("src")
            if href:
                links.append(_parsed_link(str(href), line, is_image=child.type == "image"))
    return links


def _heading(tokens: Sequence[Token], i: int, slugger: SlugCounter, eof: int) -> ParsedHeading:
    tok = tokens[i]
    inline = tokens[i + 1]
    level = int(tok.tag[1]) if tok.tag.startswith("h") and tok.tag[1:].isdigit() else 1
    line = (tok.map[0] + 1) if tok.map else eof
    return ParsedHeading(inline.content, slugger.heading_slug(inline), level, line, end_line=eof)


def _token_links(token: Token) -> list[ParsedLink]:
    if token.type == "inline":
        return _inline_links(token, token.map[0] + 1 if token.map else None)
    if token.type != "html_block" or not token.map:
        return []
    html = HtmlLinkParser()
    html.feed(token.content)
    html.close()
    start = token.map[0]
    return [
        _parsed_link(href.strip(), start + offset) for href, offset in html.links if href.strip()
    ]


def _close_sections(headings: Sequence[ParsedHeading]) -> None:
    # Section span: end_line is the start line of the next heading whose level is
    # <= this heading's level (its next same-or-higher-level sibling/ancestor), or
    # line_count + 1 (EOF, exclusive) if none. A section therefore includes its
    # nested subsections.
    for idx, heading in enumerate(headings):
        for later in headings[idx + 1 :]:
            if later.level <= heading.level:
                heading.end_line = later.line
                break


def parse_markdown(text: str) -> ParsedDoc:
    md = _AgentPracticeDocsMarkdownIt().use(front_matter_plugin)
    tokens = md.parse(text)
    title: str | None = None
    links: list[ParsedLink] = []
    headings: list[ParsedHeading] = []
    slugger = SlugCounter()
    line_count = text.count("\n") + 1

    for i, tok in enumerate(tokens):
        if tok.type == "heading_open" and i + 1 < len(tokens):
            headings.append(_heading(tokens, i, slugger, line_count + 1))
            if tok.tag == "h1" and title is None:
                title = tokens[i + 1].content
        links.extend(_token_links(tok))
    _close_sections(headings)

    return ParsedDoc(
        title=title,
        links=links,
        heading_slugs=[heading.slug for heading in headings],
        headings=headings,
        agent_index=parse_agent_index(text),
        metadata=parse_metadata(text),
        line_count=line_count,
        word_count=len(text.split()),
    )
