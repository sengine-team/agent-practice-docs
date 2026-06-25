from __future__ import annotations

import re
from dataclasses import dataclass, field

from markdown_it import MarkdownIt

from docgraph.slug import SlugCounter
from docgraph.type_defs import AgentAttrs

_EXTERNAL = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.IGNORECASE)
_INDEX_ROW = re.compile(r"^[-*]\s*\*\*(?P<key>[^:*]+):\*\*\s*(?P<val>.+?)\s*$")
_AGENT_INDEX_HEADING = re.compile(r"^\s{0,3}##\s+Agent Index\s*#*\s*$", re.IGNORECASE)
_BLOCK_TERMINATOR = re.compile(r"^\s{0,3}#{2,6}\s+")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_KEY_NORMALIZE = re.compile(r"[^0-9a-z]+")
_YAML_ROW = re.compile(r"^(?P<key>[^:#\n][^:]*)\s*:\s*(?P<val>.*)$")


@dataclass
class ParsedLink:
    target: str
    anchor: str | None
    line: int | None
    is_image: bool
    is_external: bool


@dataclass
class ParsedDoc:
    title: str | None
    links: list[ParsedLink]
    heading_slugs: list[str]
    agent_index: AgentAttrs | None
    metadata: AgentAttrs | None
    line_count: int
    word_count: int
    warnings: list[str] = field(default_factory=list)


def _split_target(href: str) -> tuple[str, str | None]:
    if "#" in href:
        path, _, anchor = href.partition("#")
        return path, (anchor or None)
    return href, None


def parse_markdown(text: str) -> ParsedDoc:
    md = MarkdownIt()
    tokens = md.parse(text)
    title: str | None = None
    links: list[ParsedLink] = []
    heading_slugs: list[str] = []
    slugger = SlugCounter()
    warnings: list[str] = []

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open" and i + 1 < len(tokens):
            inline = tokens[i + 1]
            heading_text = inline.content
            heading_slugs.append(slugger.slug(heading_text))
            if tok.tag == "h1" and title is None:
                title = heading_text
        if tok.type == "inline" and tok.children:
            line = tok.map[0] + 1 if tok.map else None
            for child in tok.children:
                if child.type in ("link_open", "image"):
                    href = child.attrs.get("href") or child.attrs.get("src") or ""
                    if not href:
                        continue
                    path, anchor = _split_target(str(href))
                    links.append(
                        ParsedLink(
                            target=path,
                            anchor=anchor,
                            line=line,
                            is_image=(child.type == "image"),
                            is_external=bool(_EXTERNAL.match(path)),
                        )
                    )
        i += 1

    agent_index = _parse_agent_index(text)
    metadata = _parse_metadata(text)
    line_count = text.count("\n") + 1
    word_count = len(text.split())
    return ParsedDoc(
        title=title,
        links=links,
        heading_slugs=heading_slugs,
        agent_index=agent_index,
        metadata=metadata,
        line_count=line_count,
        word_count=word_count,
        warnings=warnings,
    )


def _parse_agent_index(text: str) -> AgentAttrs | None:
    lines = text.splitlines()
    out: AgentAttrs = {}
    in_block = False
    in_fence = False
    for line in lines:
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if _AGENT_INDEX_HEADING.match(line):
            in_block = True
            continue
        if in_block:
            if _BLOCK_TERMINATOR.match(line):
                break
            m = _INDEX_ROW.match(line.strip())
            if m:
                key = _normalize_key(m.group("key"))
                if key:
                    out[key] = m.group("val").strip()
    return out or None


def _normalize_key(key: str) -> str:
    return _KEY_NORMALIZE.sub("_", key.strip().lower()).strip("_")


def _parse_metadata(text: str) -> AgentAttrs | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    out: AgentAttrs = {}
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        m = _YAML_ROW.match(line)
        if not m:
            continue
        key = _normalize_key(m.group("key"))
        if key:
            out[key] = m.group("val").strip()
    if not closed:
        return None
    return out or None
