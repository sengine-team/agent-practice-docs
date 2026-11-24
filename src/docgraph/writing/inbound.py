"""Find the headings of one document that links elsewhere in the repo name.

Three sources can link to a heading: the document itself, every ``.md`` and
``.markdown`` file in the repo, and the non-Markdown reference sources the
repo's config names. Markdown files are read with the checker's own link
reader, which also sees HTML ``<a href>`` links, self-links and
percent-encoded fragments. Reference sources are read with docgraph's
reference extractor. Fragments match headings by the checker's slug rule,
which slugs the heading's rendered text.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, override
from urllib.parse import unquote, urlsplit

from docgraph.references import discover_reference_sources, scan_reference_source
from docgraph.type_defs import is_object
from docgraph.writing.scope import Source, markdown, markdown_source

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from markdown_it.token import Token

    from docgraph.config import Config

_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
_SESSION_SCHEMA = 2


class InboundUnavailableError(ValueError):
    """The repo's files could not be listed or read, so the link set is incomplete."""


@dataclass(frozen=True)
class LinkedHeading:
    """A heading that at least one link names by fragment."""

    slug: str
    line: int
    linked_from: tuple[str, ...]


@dataclass(frozen=True)
class InboundLinks:
    """The linked headings of one document and the fragments that named nothing."""

    headings: tuple[LinkedHeading, ...]
    issues: tuple[str, ...]

    @property
    def lines(self) -> frozenset[int]:
        """The 1-based lines of the linked headings."""
        return frozenset(heading.line for heading in self.headings)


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


def _lenient_tokens(source: bytes) -> list[Token]:
    """Parse ``source`` like ``_tokens``, but accept what it refuses.

    Invalid UTF-8 decodes with surrogateescape, and a leading ``---`` that never
    closes is not frontmatter, as ``compute_frozen_regions`` reads it. A file
    ``_tokens`` accepts parses the same way here.
    """
    try:
        return _tokens(source)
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


def _fragment_links(tokens: list[Token], source: Path, repo: Path | None) -> list[tuple[Path, str]]:
    """List each link with a fragment as its resolved destination and decoded fragment."""
    links: list[tuple[Path, str]] = []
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
        links.append((destination.resolve(), unquote(parts.fragment)))
    return links


# A link's repo-relative destination and its decoded fragment.
type _Link = tuple[str, str]


@dataclass(frozen=True)
class _SourceLinks:
    """One link source: its label and links, or the issue that kept it from counting."""

    label: str
    links: tuple[_Link, ...] = ()
    issue: str | None = None


def _repo_links(tokens: list[Token], source: Path, root: Path) -> tuple[_Link, ...]:
    return tuple(
        (destination.relative_to(root).as_posix(), fragment)
        for destination, fragment in _fragment_links(tokens, source, root)
        if destination.is_relative_to(root)
    )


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


def _is_markdown(name: str) -> bool:
    return Path(name).suffix.lower() in _MARKDOWN_SUFFIXES


def _git_markdown(root: Path) -> list[Path]:
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ],
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        raise InboundUnavailableError(
            f"Could not list the repo's files with git: {_stderr(exc)}"
        ) from exc
    except OSError as exc:
        raise InboundUnavailableError(f"Could not list the repo's files: {exc}") from exc
    names = (os.fsdecode(item) for item in result.stdout.split(b"\0") if item)
    return [root / name for name in names if _is_markdown(name)]


def _stderr(exc: subprocess.CalledProcessError) -> str:
    stderr: object = exc.stderr
    if isinstance(stderr, bytes) and stderr.strip():
        return stderr.decode("utf-8", "replace").strip()
    return str(exc)


def _walked_markdown(root: Path) -> list[Path]:
    errors: list[OSError] = []
    found: list[Path] = []
    for directory, subdirectories, names in os.walk(root, onerror=errors.append):
        subdirectories[:] = [name for name in subdirectories if name != ".git"]
        found.extend(Path(directory) / name for name in names if _is_markdown(name))
    if errors:
        raise InboundUnavailableError(f"Could not list the repo's files: {errors[0]}")
    return found


# What ``prepare`` always writes: the manifest keys, and the files beside it.
_MANIFEST_KEYS = frozenset(
    {"schema", "docgraph_version", "source", "source_sha256", "mode", "repo", "offered_links"}
)
_SESSION_FILES = ("contract.json", "scan.json", "source.snapshot", "brief.md")
# What ``verify-edit`` writes beside them.
_VERIFY_FILES = (
    "final-scan.json",
    "verification.json",
    "candidate-contract.json",
    "candidate.unwrapped",
)


def _own_files(directory: Path) -> frozenset[str]:
    """Name every file that ``prepare`` and ``verify-edit`` write in a session folder, or none.

    A folder qualifies only when its manifest carries every key ``prepare``
    writes and the files beside it exist. A look-alike manifest hides nothing.
    """
    try:
        manifest: object = json.loads((directory / "manifest.json").read_bytes())
    except (OSError, ValueError):
        return frozenset()
    if not is_object(manifest) or manifest.get("schema") != _SESSION_SCHEMA:
        return frozenset()
    source = manifest.get("source")
    if not _MANIFEST_KEYS <= manifest.keys() or not isinstance(source, str):
        return frozenset()
    suffix = Path(source).suffix
    if not all((directory / name).is_file() for name in (*_SESSION_FILES, f"candidate{suffix}")):
        return frozenset()
    return frozenset({"manifest.json", *_SESSION_FILES, f"candidate{suffix}", *_VERIFY_FILES})


@dataclass
class _SessionFolders:
    """Tell which files of one repo are copies that a session folder holds."""

    root: Path
    known: dict[Path, frozenset[str]] = field(default_factory=dict)

    def owns(self, path: Path) -> bool:
        """Tell whether ``path`` is a file a session folder inside the repo wrote.

        Its copies quote the document's links, and its JSON records quote the
        document's references, so none of them is a link source. Only the
        session's own files count, not the rest of its folder, and the repo
        root is never a session folder.
        """
        directory = path.parent
        if directory == self.root or not directory.is_relative_to(self.root):
            return False
        if directory not in self.known:
            self.known[directory] = _own_files(directory)
        return path.name in self.known[directory]


def _label(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name


def _markdown_sources(
    root: Path,
    mode: str,
    declared: frozenset[Path],
    own: tuple[Path, list[Token]] | None,
) -> list[_SourceLinks]:
    """Read every Markdown link source; ``own`` gives a target's bytes as tokens."""
    files = set(_git_markdown(root) if mode == "git" else _walked_markdown(root))
    files.update(declared)
    if own is not None:
        files.add(own[0])
    sessions = _SessionFolders(root)
    found: list[_SourceLinks] = []
    for path in sorted(files):
        label = _label(path, root)
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            found.append(
                _SourceLinks(label, issue=f"{label}: backlink source is outside the repository.")
            )
            continue
        if own is not None and resolved == own[0]:
            found.append(_SourceLinks(label, _repo_links(own[1], path, root)))
            continue
        if path not in declared and sessions.owns(resolved):
            # A session's candidate and brief copy the document's links.
            continue
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            if path in declared:
                # A declared source that is gone changes what was checked.
                found.append(
                    _SourceLinks(label, issue=f"{label}: declared link source is missing.")
                )
            # Git still lists a tracked file deleted from the working tree.
            continue
        except OSError as exc:
            raise InboundUnavailableError(f"Could not read {label}: {exc}") from exc
        try:
            source_tokens = _tokens(data)
        except ValueError as exc:
            issue = f"{label}: could not inspect backlink source ({exc})."
            found.append(_SourceLinks(label, issue=issue))
            continue
        found.append(_SourceLinks(label, _repo_links(source_tokens, path, root)))
    return found


def _reference_sources(root: Path, cfg: Config) -> list[_SourceLinks]:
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
            f"Could not list the repo's reference sources with git: {_stderr(exc)}"
        ) from exc
    except OSError as exc:
        raise InboundUnavailableError(
            f"Could not list the repo's reference sources: {exc}"
        ) from exc
    sessions = _SessionFolders(root)
    found: list[_SourceLinks] = []
    for relative in sources:
        if _is_markdown(relative.name):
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
        found.append(_SourceLinks(label, links))
    return found


def _link_sources(
    root: Path,
    cfg: Config,
    declared: frozenset[Path],
    own: tuple[Path, list[Token]] | None = None,
) -> list[_SourceLinks]:
    """Read every link source of the repo once, in a fixed order.

    ``linked_headings`` and ``inbound_fragment_map`` both build on this one
    pass, so they cannot disagree about which links exist.
    """
    return [
        *_markdown_sources(root, cfg.mode, declared, own),
        *_reference_sources(root, cfg),
    ]


def _collect(
    file: Path,
    source: bytes,
    repo: Path | None,
    cfg: Config,
    *,
    lenient: bool = False,
    link_sources: Sequence[Path] = (),
) -> _Collector:
    target = file.resolve()
    tokens = _lenient_tokens(source) if lenient else _tokens(source)
    collector = _Collector(_headings(tokens))
    if repo is None:
        if link_sources:
            raise ValueError("Link sources need a repo.")
        self_links = _fragment_links(tokens, target, None)
        collector.add(target.name, (fragment for path, fragment in self_links if path == target))
        return collector
    root = repo.resolve()
    if not target.is_relative_to(root):
        raise ValueError("The target document is outside the supplied repository.")
    key = target.relative_to(root).as_posix()
    for found in _link_sources(root, cfg, frozenset(link_sources), (target, tokens)):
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
    lenient: bool = False,
    link_sources: Sequence[Path] = (),
) -> InboundLinks:
    """Return the headings of ``file`` that any link source names by fragment.

    ``source`` holds the document's bytes; the document is never read from disk.
    With no repo only the document's own links count, since no other source can
    be found. Raises InboundUnavailableError when the repo's files cannot be
    listed or read. ``lenient`` reads a document that is not valid UTF-8 or has
    an unclosed leading ``---`` instead of raising ValueError for it.
    ``link_sources`` names more Markdown files to read, as absolute paths inside
    the repo, even when Git ignores them; ``link_source_paths`` checks them.
    """
    return _collect(file, source, repo, cfg, lenient=lenient, link_sources=link_sources).result()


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
    return frozenset(_collect(file, source, repo, cfg, link_sources=link_sources).fragments)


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
    for source in _link_sources(repo.resolve(), cfg, frozenset(link_sources)):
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
        if not _is_markdown(path.name):
            raise ValueError(f"--link-source {value} is not a Markdown file.")
        if not path.is_file():
            raise ValueError(f"--link-source {value} is not a file.")
        paths.append(path)
    return tuple(dict.fromkeys(paths))


def heading_slugs(source: bytes) -> dict[str, int]:
    """Map each heading slug to its 1-based line number, by the checker's rule."""
    return _headings(_tokens(source))


def destinations(source: bytes) -> list[str]:
    """List every link destination in a Markdown document."""
    return _destinations(_tokens(source))
