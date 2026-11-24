"""Resolve Markdown backlinks from the current Git working tree."""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import TYPE_CHECKING, override
from urllib.parse import unquote, urlsplit

from docgraph.writing.scope import Source, markdown, markdown_source

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_it.token import Token


@dataclass(frozen=True)
class AnchorCoverage:
    lines: frozenset[int]
    issues: tuple[str, ...]


class _HtmlLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.links.extend(value for key, value in attrs if key == "href" and value is not None)


def _destinations(tokens: list[Token]) -> list[str]:
    links: list[str] = []
    html = _HtmlLinks()
    for token in tokens:
        if token.type == "html_block":
            html.feed(token.content)
        for child in token.children or ():
            if child.type == "html_inline":
                html.feed(child.content)
            href = child.attrGet("href")
            if isinstance(href, str):
                links.append(href)
    html.close()
    return [*links, *html.links]


def _tokens(source: bytes) -> list[Token]:
    doc, _ = markdown_source(Source.from_bytes(source))
    return markdown().parse(doc)


def _headings(tokens: list[Token]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    headings: dict[str, int] = {}
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or not token.map:
            continue
        inline = tokens[index + 1]
        label = "".join(
            t.content for t in inline.children or () if t.type in {"text", "code_inline"}
        )
        slug = re.sub(r"[^\w\s-]", "", label.lower()).replace(" ", "-")
        suffix = counts[slug]
        candidate = slug if not suffix else f"{slug}-{suffix}"
        while candidate in headings:
            suffix += 1
            candidate = f"{slug}-{suffix}"
        counts[slug] = suffix + 1
        headings[candidate] = token.map[0] + 1
    return headings


def _matching_fragments(
    tokens: list[Token], source: Path, target: Path, repo: Path | None
) -> set[str]:
    fragments: set[str] = set()
    for href in _destinations(tokens):
        if "#" not in href:
            continue
        parts = urlsplit(href)
        if parts.scheme or parts.netloc or not parts.fragment:
            continue
        if parts.path.startswith("/"):
            if repo is None:
                continue
            destination = repo / unquote(parts.path).lstrip("/")
        else:
            destination = source.parent / unquote(parts.path) if parts.path else source
        if destination.resolve() == target:
            fragments.add(unquote(parts.fragment))
    return fragments


def _coverage(fragments: set[str], headings: dict[str, int], label: str) -> AnchorCoverage:
    return AnchorCoverage(
        frozenset(headings[fragment] for fragment in fragments if fragment in headings),
        tuple(
            f"{label}: unresolved backlink fragment #{fragment}."
            for fragment in sorted(fragments - headings.keys())
        ),
    )


def resolve_document_anchors(file: Path, source: bytes) -> AnchorCoverage:
    """Resolve links within a standalone document."""
    target = file.resolve()
    tokens = _tokens(source)
    return _coverage(
        _matching_fragments(tokens, target, target, None),
        _headings(tokens),
        target.name,
    )


def resolve_anchors(
    repo: Path, file: Path, *, extra_sources: tuple[Path, ...] = ()
) -> AnchorCoverage:
    repo = repo.resolve()
    target = file.resolve()
    if not target.is_relative_to(repo):
        raise ValueError("The target document is outside the supplied repository.")
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            ":(icase,glob)**/*.md",
            ":(icase,glob)**/*.markdown",
        ],
        check=True,
        capture_output=True,
    )
    files = {repo / item.decode("utf-8") for item in result.stdout.split(b"\0") if item}
    files.update(extra_sources)
    files.add(target)
    target_tokens = _tokens(target.read_bytes())
    headings = _headings(target_tokens)
    linked: set[int] = set()
    issues: list[str] = []
    for path in sorted(files):
        label = str(path.relative_to(repo)) if path.is_relative_to(repo) else path.name
        if not path.resolve().is_relative_to(repo):
            issues.append(f"{label}: backlink source is outside the repository.")
            continue
        if path.suffix.lower() not in {".md", ".markdown"}:
            issues.append(f"{label}: unsupported backlink source type.")
            continue
        if not path.exists() and path not in extra_sources:
            continue
        try:
            tokens = target_tokens if path.resolve() == target else _tokens(path.read_bytes())
        except (OSError, ValueError) as exc:
            issues.append(f"{label}: could not inspect backlink source ({exc}).")
            continue
        coverage = _coverage(_matching_fragments(tokens, path, target, repo), headings, label)
        linked.update(coverage.lines)
        issues.extend(coverage.issues)
    return AnchorCoverage(frozenset(linked), tuple(dict.fromkeys(issues)))


def heading_slugs(source: bytes) -> dict[str, int]:
    """Map each heading slug to its 1-based line number."""
    return _headings(_tokens(source))


def destinations(source: bytes) -> list[str]:
    """List every link destination in a Markdown document."""
    return _destinations(_tokens(source))
