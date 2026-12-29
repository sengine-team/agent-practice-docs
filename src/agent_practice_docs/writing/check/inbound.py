"""Find the headings of one document that links elsewhere in the repo name.

Three sources can link to a heading: the document itself, every ``.md`` and
``.markdown`` file in the repo, and the non-Markdown reference sources the
repo's config names. Markdown files are read with the checker's own link
reader, which also sees HTML ``<a href>`` links, self-links and
percent-encoded fragments. Reference sources are read with agent-practice-docs's
reference extractor. Fragments match headings by the checker's slug rule,
which slugs the heading's rendered text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_practice_docs.writing.check.inbound_sources import (
    fragment_links,
    heading_lines,
    lenient_tokens,
    link_sources_of,
    token_destinations,
    tokens_of,
)
from agent_practice_docs.writing.check.repo_files import InboundUnavailableError, is_markdown
from agent_practice_docs.writing.standard import LinkedHeading

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

    from markdown_it.token import Token

    from agent_practice_docs.core.config import Config

__all__ = [
    "InboundLinks",
    "InboundUnavailableError",
    "destinations",
    "heading_slugs",
    "inbound_fragment_map",
    "inbound_fragments",
    "lenient_linked_headings",
    "link_source_paths",
    "linked_headings",
]


@dataclass(frozen=True)
class InboundLinks:
    """The linked headings of one document and the fragments that named nothing."""

    headings: tuple[LinkedHeading, ...]
    issues: tuple[str, ...]

    @property
    def lines(self) -> frozenset[int]:
        """The 1-based lines of the linked headings."""
        return frozenset(heading.line for heading in self.headings)


@dataclass
class _Collector:
    """Gather fragments per source, in source order, against the target's headings."""

    headings: dict[str, int]
    sources: dict[str, list[str]] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    fragments: set[str] = field(default_factory=set)

    def add(self, label: str, fragments: Iterable[str]) -> None:
        for fragment in sorted(set(fragments)):
            self.fragments.add(fragment)
            if fragment in self.headings:
                self.sources.setdefault(fragment, []).append(label)
            else:
                self.issues.append(f"{label}: unresolved backlink fragment #{fragment}.")

    def result(self) -> InboundLinks:
        linked = sorted(
            (
                LinkedHeading(slug, self.headings[slug], tuple(dict.fromkeys(labels)))
                for slug, labels in self.sources.items()
            ),
            key=lambda heading: heading.line,
        )
        return InboundLinks(tuple(linked), tuple(dict.fromkeys(self.issues)))


def _collect(
    file: Path,
    tokens: list[Token],
    repo: Path | None,
    cfg: Config,
    link_sources: Sequence[Path],
) -> _Collector:
    target = file.resolve()
    collector = _Collector(heading_lines(tokens))
    if repo is None:
        if link_sources:
            raise ValueError("Link sources need a repo.")
        self_links = fragment_links(tokens, target, None)
        collector.add(target.name, (fragment for path, fragment in self_links if path == target))
        return collector
    root = repo.resolve()
    if not target.is_relative_to(root):
        raise ValueError("The target document is outside the supplied repository.")
    key = target.relative_to(root).as_posix()
    for found in link_sources_of(root, cfg, frozenset(link_sources), (target, tokens)):
        if found.issue is not None:
            collector.issues.append(found.issue)
        else:
            collector.add(found.label, (frag for dest, frag in found.links if dest == key))
    return collector


def linked_headings(
    file: Path,
    source: bytes,
    repo: Path | None,
    cfg: Config,
    *,
    link_sources: Sequence[Path] = (),
) -> InboundLinks:
    """Return the headings of ``file`` that any link source names by fragment.

    ``source`` holds the document's bytes; the document is never read from disk.
    With no repo only the document's own links count, since no other source can
    be found. Raises InboundUnavailableError when the repo's files cannot be
    listed or read. ``link_sources`` names more Markdown files to read, as absolute
    paths inside the repo, even when Git ignores them; ``link_source_paths`` checks them.
    """
    return _collect(file, tokens_of(source), repo, cfg, link_sources).result()


def lenient_linked_headings(
    file: Path,
    source: bytes,
    repo: Path | None,
    cfg: Config,
    *,
    link_sources: Sequence[Path] = (),
) -> InboundLinks:
    """Like ``linked_headings``, but read a document that it refuses.

    A document that is not valid UTF-8 or has an unclosed leading ``---`` is
    read instead of raising ValueError.
    """
    return _collect(file, lenient_tokens(source), repo, cfg, link_sources).result()


def inbound_fragments(
    file: Path,
    source: bytes,
    repo: Path | None,
    cfg: Config,
    *,
    link_sources: Sequence[Path] = (),
) -> frozenset[str]:
    """Return every fragment a link source names in ``file``, matched or not.

    It comes from the same pass as ``linked_headings``, so a fragment that names
    no heading of ``source`` is included. Raises as ``linked_headings`` does.
    """
    return frozenset(_collect(file, tokens_of(source), repo, cfg, link_sources).fragments)


def inbound_fragment_map(
    repo: Path, cfg: Config, *, link_sources: Sequence[Path] = ()
) -> dict[str, frozenset[str]]:
    """Map each repo-relative document path to every fragment a link source names in it.

    It reads every link source once, from the working tree, in the same pass
    ``linked_headings`` uses, so looking a document up here gives what
    ``inbound_fragments`` gives for its bytes on disk. Raises
    InboundUnavailableError when the repo's files cannot be listed or read.
    """
    found: dict[str, set[str]] = {}
    for source in link_sources_of(repo.resolve(), cfg, frozenset(link_sources)):
        for destination, fragment in source.links:
            found.setdefault(destination, set()).add(fragment)
    return {destination: frozenset(fragments) for destination, fragments in found.items()}


def link_source_paths(repo: Path | None, values: Sequence[Path]) -> tuple[Path, ...]:
    """Check each ``--link-source`` value and return it as an absolute path.

    A value is relative to the repo. It must name an existing ``.md`` or
    ``.markdown`` file inside the repo; Git may ignore it. Raises ValueError
    with one sentence naming the value otherwise.
    """
    if not values:
        return ()
    if repo is None:
        raise ValueError("--link-source needs a repo.")
    root = repo.resolve()
    paths: list[Path] = []
    for value in values:
        path = (root / value).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"--link-source {value} is outside the repository.")
        if not is_markdown(path.name):
            raise ValueError(f"--link-source {value} is not a Markdown file.")
        if not path.is_file():
            raise ValueError(f"--link-source {value} is not a file.")
        paths.append(path)
    return tuple(dict.fromkeys(paths))


def heading_slugs(source: bytes) -> dict[str, int]:
    """Map each heading slug to its 1-based line number, by the checker's rule."""
    return heading_lines(tokens_of(source))


def destinations(source: bytes) -> list[str]:
    """List every link destination in a Markdown document."""
    return token_destinations(tokens_of(source))
