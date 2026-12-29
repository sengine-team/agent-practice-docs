"""Read the links of every link source in a repo, and of single documents."""

from __future__ import annotations

import posixpath
import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import unquote

from agent_practice_docs.core.parse import HtmlLinkParser
from agent_practice_docs.core.references import discover_reference_sources, scan_reference_source
from agent_practice_docs.core.slug import SlugCounter
from agent_practice_docs.writing.check.repo_files import (
    InboundUnavailableError,
    SessionFolders,
    is_markdown,
    listed_markdown,
    stderr_text,
)
from agent_practice_docs.writing.scan.document import Source, markdown, markdown_source
from agent_practice_docs.writing.scan.link_targets import fragment_target, markdown_hrefs

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_it.token import Token

    from agent_practice_docs.core.config import Config


def token_destinations(tokens: list[Token]) -> list[str]:
    html = HtmlLinkParser()
    links = markdown_hrefs(tokens, html)
    return [*links, *(href for href, _ in html.links)]


def tokens_of(source: bytes) -> list[Token]:
    doc, _ = markdown_source(Source.from_bytes(source))
    return markdown().parse(doc)


def lenient_tokens(source: bytes) -> list[Token]:
    """Parse ``source`` like ``tokens_of``, but accept what it refuses.

    Invalid UTF-8 decodes with surrogateescape, and a leading ``---`` that never
    closes is not frontmatter, as ``compute_frozen_regions`` reads it. A file
    ``tokens_of`` accepts parses the same way here.
    """
    try:
        return tokens_of(source)
    except ValueError:
        pass
    text = re.sub(r"\r\n|\r", "\n", source.decode("utf-8", "surrogateescape"))
    lines = text.split("\n")
    doc = text.removeprefix("\ufeff")
    if lines[0].lstrip("\ufeff") == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line in ("---", "...")), None)
        if end is not None:
            doc = "\n" * (end + 1) + "\n".join(lines[end + 1 :])
    return markdown().parse(doc)


def heading_lines(tokens: list[Token]) -> dict[str, int]:
    slugger = SlugCounter()
    headings: dict[str, int] = {}
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or not token.map:
            continue
        headings[slugger.heading_slug(tokens[index + 1])] = token.map[0] + 1
    return headings


def fragment_links(tokens: list[Token], source: Path, repo: Path | None) -> list[tuple[Path, str]]:
    """List each link with a fragment as its resolved destination and decoded fragment."""
    targets = (fragment_target(href, source, repo) for href in token_destinations(tokens))
    return [target for target in targets if target is not None]


# A link's repo-relative destination and its decoded fragment.
type _Link = tuple[str, str]


@dataclass(frozen=True)
class SourceLinks:
    """One link source: its label and links, or the issue that kept it from counting."""

    label: str
    links: tuple[_Link, ...] = ()
    issue: str | None = None


def _repo_links(tokens: list[Token], source: Path, root: Path) -> tuple[_Link, ...]:
    return tuple(
        (destination.relative_to(root).as_posix(), fragment)
        for destination, fragment in fragment_links(tokens, source, root)
        if destination.is_relative_to(root)
    )


def _label(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name


@dataclass(frozen=True)
class _Reading:
    """What one pass over the Markdown link sources reads against."""

    root: Path
    declared: frozenset[Path]
    own: tuple[Path, list[Token]] | None
    sessions: SessionFolders


def _markdown_links(path: Path, reading: _Reading) -> SourceLinks | None:
    """Read one Markdown link source; None when it is not one after all."""
    root = reading.root
    label = _label(path, root)
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        return SourceLinks(label, issue=f"{label}: backlink source is outside the repository.")
    if reading.own is not None and resolved == reading.own[0]:
        return SourceLinks(label, _repo_links(reading.own[1], path, root))
    if path not in reading.declared and reading.sessions.owns(resolved):
        # A session's candidate and brief copy the document's links.
        return None
    return _file_links(path, label, reading)


def _file_links(path: Path, label: str, reading: _Reading) -> SourceLinks | None:
    """Read the links of one Markdown file from disk."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        if path in reading.declared:
            # A declared source that is gone changes what was checked.
            return SourceLinks(label, issue=f"{label}: declared link source is missing.")
        # Git still lists a tracked file deleted from the working tree.
        return None
    except OSError as exc:
        raise InboundUnavailableError(f"Could not read {label}: {exc}") from exc
    try:
        tokens = tokens_of(data)
    except ValueError as exc:
        return SourceLinks(label, issue=f"{label}: could not inspect backlink source ({exc}).")
    return SourceLinks(label, _repo_links(tokens, path, reading.root))


def _markdown_sources(
    root: Path,
    mode: str,
    declared: frozenset[Path],
    own: tuple[Path, list[Token]] | None,
) -> list[SourceLinks]:
    """Read every Markdown link source; ``own`` gives a target's bytes as tokens."""
    files = {*listed_markdown(root, mode), *declared}
    if own is not None:
        files.add(own[0])
    reading = _Reading(root, declared, own, SessionFolders(root))
    read = (_markdown_links(path, reading) for path in sorted(files))
    return [found for found in read if found is not None]


def _reference_sources(root: Path, cfg: Config) -> list[SourceLinks]:
    """Read every non-Markdown reference source the config selects."""
    try:
        sources = discover_reference_sources(
            root,
            cfg.mode,
            cfg.reference_include,
            cfg.reference_exclude,
            include_untracked=True,
        )
    except subprocess.CalledProcessError as exc:
        raise InboundUnavailableError(
            f"Could not list the repo's reference sources with git: {stderr_text(exc)}"
        ) from exc
    except OSError as exc:
        raise InboundUnavailableError(
            f"Could not list the repo's reference sources: {exc}"
        ) from exc
    sessions = SessionFolders(root)
    found: list[SourceLinks] = []
    for relative in sources:
        if is_markdown(relative.name):
            continue  # The Markdown reader already read it.
        if sessions.owns((root / relative).resolve()):
            continue
        label = relative.as_posix()
        # The extractor skips a file it cannot read; open it first so that a
        # read failure stops the caller instead of hiding a link.
        try:
            with (root / relative).open("rb"):
                pass
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise InboundUnavailableError(f"Could not read {label}: {exc}") from exc
        links = tuple(
            (posixpath.normpath(unquote(mention.dst)), unquote(mention.anchor))
            for mention in scan_reference_source(root, label)
            if mention.anchor
        )
        found.append(SourceLinks(label, links))
    return found


def link_sources_of(
    root: Path,
    cfg: Config,
    declared: frozenset[Path],
    own: tuple[Path, list[Token]] | None = None,
) -> list[SourceLinks]:
    """Read every link source of the repo once, in a fixed order.

    ``inbound.linked_headings`` and ``inbound_fragment_map`` both build on this one
    pass, so they cannot disagree about which links exist.
    """
    return [
        *_markdown_sources(root, cfg.mode, declared, own),
        *_reference_sources(root, cfg),
    ]
