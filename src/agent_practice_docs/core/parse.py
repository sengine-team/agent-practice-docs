from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import TYPE_CHECKING, override
from urllib.parse import unquote

from markdown_it import MarkdownIt
from mdit_py_plugins.front_matter import front_matter_plugin

from agent_practice_docs.core.slug import SlugCounter

if TYPE_CHECKING:
    from markdown_it.token import Token

    from agent_practice_docs.core.type_defs import AgentAttrs

# Scan link-shaped text in Agent Index values and non-Markdown source lines.
INLINE_LINK_TARGET_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.\-]*:|//)", re.IGNORECASE)
_WINDOWS_DRIVE = re.compile(r"^[a-z]:[\\/]", re.IGNORECASE)
_INDEX_ROW = re.compile(r"^[-*]\s*\*\*(?P<key>[^:*]+):\*\*\s*(?P<val>.+?)\s*$")
_AGENT_INDEX_HEADING = re.compile(r"^\s{0,3}##\s+Agent Index\s*#*\s*$", re.IGNORECASE)
_BLOCK_TERMINATOR = re.compile(r"^\s{0,3}#{2,6}\s+")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_KEY_NORMALIZE = re.compile(r"[^0-9a-z]+")
_YAML_ROW = re.compile(r"^(?P<key>[^:#\n][^:]*)\s*:\s*(?P<val>.*)$")
_BULLET_START = re.compile(r"^[-*]\s")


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


def parse_markdown(text: str) -> ParsedDoc:
    md = _AgentPracticeDocsMarkdownIt().use(front_matter_plugin)
    tokens = md.parse(text)
    title: str | None = None
    links: list[ParsedLink] = []
    heading_slugs: list[str] = []
    headings: list[ParsedHeading] = []
    slugger = SlugCounter()
    warnings: list[str] = []
    line_count = text.count("\n") + 1

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open" and i + 1 < len(tokens):
            inline = tokens[i + 1]
            heading_text = inline.content
            slug = slugger.heading_slug(inline)
            heading_slugs.append(slug)
            level = int(tok.tag[1]) if tok.tag.startswith("h") and tok.tag[1:].isdigit() else 1
            line = (tok.map[0] + 1) if tok.map else line_count + 1
            headings.append(
                ParsedHeading(
                    text=heading_text,
                    slug=slug,
                    level=level,
                    line=line,
                    end_line=line_count + 1,
                )
            )
            if tok.tag == "h1" and title is None:
                title = heading_text
        if tok.type == "inline":
            line = tok.map[0] + 1 if tok.map else None
            links.extend(_inline_links(tok, line))
        elif tok.type == "html_block" and tok.map:
            html = HtmlLinkParser()
            html.feed(tok.content)
            html.close()
            links.extend(
                _parsed_link(href.strip(), tok.map[0] + offset)
                for href, offset in html.links
                if href.strip()
            )
        i += 1

    # Section span: end_line is the start line of the next heading whose level is
    # <= this heading's level (its next same-or-higher-level sibling/ancestor), or
    # line_count + 1 (EOF, exclusive) if none. A section therefore includes its
    # nested subsections.
    for idx, heading in enumerate(headings):
        for later in headings[idx + 1 :]:
            if later.level <= heading.level:
                heading.end_line = later.line
                break

    agent_index = _parse_agent_index(text)
    metadata = _parse_metadata(text)
    word_count = len(text.split())
    return ParsedDoc(
        title=title,
        links=links,
        heading_slugs=heading_slugs,
        headings=headings,
        agent_index=agent_index,
        metadata=metadata,
        line_count=line_count,
        word_count=word_count,
        warnings=warnings,
    )


def _scan_agent_index(lines: list[str]) -> tuple[AgentAttrs, tuple[int, int]] | None:
    """Scan the Agent Index block once, returning both its parsed fields and span.

    Returns ``(attrs, (start_line, end_line))`` where the line numbers are 1-based
    inclusive: ``start_line`` is the ``## Agent Index`` heading and ``end_line`` is
    the last bullet (or continuation) line consumed as content, never the block
    terminator. Returns ``None`` when there is no (non-fenced) Agent Index heading.

    This is the single source of truth shared by :func:`_parse_agent_index` and
    :func:`agent_index_span` so their scanning logic can never desync.
    """
    out: AgentAttrs = {}
    in_block = False
    in_fence = False
    heading_idx = -1
    last_content_idx = -1
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE.match(line):
            in_fence = not in_fence
            i += 1
            continue
        if in_fence:
            i += 1
            continue
        if _AGENT_INDEX_HEADING.match(line):
            if in_block:
                # A second ``## Agent Index`` heading terminates the first block;
                # the first block is authoritative for both attrs and span so the
                # two can never describe different blocks.
                break
            in_block = True
            heading_idx = i
            i += 1
            continue
        if in_block:
            if _BLOCK_TERMINATOR.match(line):
                break
            m = _INDEX_ROW.match(line.strip())
            if m:
                key = _normalize_key(m.group("key"))
                value_parts = [m.group("val").strip()]
                last_content_idx = i
                i += 1
                while i < len(lines) and _is_continuation_line(lines[i]):
                    value_parts.append(lines[i].strip())
                    last_content_idx = i
                    i += 1
                if key:
                    out[key] = " ".join(value_parts)
                continue
        i += 1
    if heading_idx < 0:
        return None
    end_idx = last_content_idx if last_content_idx >= 0 else heading_idx
    return out, (heading_idx + 1, end_idx + 1)


def _parse_agent_index(text: str) -> AgentAttrs | None:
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
    ignored, exactly as :func:`_parse_agent_index` does.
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
    never closed. Shared by :func:`_parse_metadata` and :func:`metadata_span`.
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


def _parse_metadata(text: str) -> AgentAttrs | None:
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
