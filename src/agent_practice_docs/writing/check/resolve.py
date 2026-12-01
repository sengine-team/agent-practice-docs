"""Resolve written paths against the document's repository and offer links to them."""

from __future__ import annotations

import os
import posixpath
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import quote, unquote

from agent_practice_docs.writing.check.inbound import heading_slugs
from agent_practice_docs.writing.scan.rules import location

if TYPE_CHECKING:
    from agent_practice_docs.writing.scan.scope import Block, ProseScope

# The one place the untracked-file policy lives. An untracked file may never be
# committed, so a link to it could break; flip this to offer those links too.
OFFER_LINKS_TO_UNTRACKED: Final = False

# A line number after a path still points at the same file.
_LINE_SUFFIX = re.compile(r":[0-9]+(?:[-:][0-9]+)*$")
_MARKDOWN_SUFFIXES: Final = (".md", ".markdown")


class RepoUnavailableError(ValueError):
    """Git could not list the repo's files, so written paths cannot be checked."""


@dataclass(frozen=True)
class Target:
    """What a written path names: a repo-relative path and an optional heading slug."""

    path: str
    heading: str | None
    tracked: bool

    def as_data(self) -> dict[str, object]:
        return asdict(self)


def _listed(root: Path, *args: str) -> set[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", *args],
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        stderr: object = exc.stderr
        detail = stderr.decode("utf-8", "replace").strip() if isinstance(stderr, bytes) else ""
        raise RepoUnavailableError(f"Could not list the repo's files with git: {detail}") from exc
    except OSError as exc:
        raise RepoUnavailableError(f"Could not list the repo's files: {exc}") from exc
    # Keep undecodable bytes; such a name simply never matches written text.
    return {
        item.decode("utf-8", errors="surrogateescape")
        for item in result.stdout.split(b"\0")
        if item
    }


def _walked(root: Path) -> set[str]:
    """List every file under ``root`` without Git, for a repo in filesystem mode."""
    errors: list[OSError] = []
    found: set[str] = set()
    for directory, subdirectories, names in os.walk(root, onerror=errors.append):
        subdirectories[:] = [name for name in subdirectories if name != ".git"]
        base = Path(directory).relative_to(root)
        found.update((base / name).as_posix() for name in names)
    if errors:
        raise RepoUnavailableError(f"Could not list the repo's files: {errors[0]}")
    return found


def _with_folders(names: set[str]) -> set[str]:
    entries: set[str] = set()
    for name in names:
        while name and name not in entries:
            entries.add(name)
            name = posixpath.dirname(name)
    return entries


class RepoPaths:
    """The tracked and untracked paths of a repo, seen from one document's folder."""

    def __init__(self, root: Path, folder: str, tracked: set[str], untracked: set[str]) -> None:
        self._root = root
        self._folder = folder
        self._tracked = _with_folders(tracked)
        # A folder that holds any tracked file counts as tracked.
        self._untracked = _with_folders(untracked) - self._tracked

    def _lookup(self, written: str) -> tuple[str, bool] | None:
        written = written.rstrip("/")
        if not written or "://" in written:
            return None
        bases = (".",) if written.startswith("/") else (self._folder, ".")
        for base in bases:
            candidate = posixpath.normpath(posixpath.join(base, written.lstrip("/")))
            if candidate == ".." or candidate.startswith("../"):
                continue
            if candidate in self._tracked:
                return candidate, True
            if candidate in self._untracked:
                return candidate, False
        return None

    def target(self, value: str) -> Target | None:
        """Name the file, folder or heading that ``value`` points at, or ``None``."""
        written, hash_mark, fragment = value.partition("#")
        if not hash_mark:
            found = self._lookup(_LINE_SUFFIX.sub("", written))
            return None if found is None else Target(found[0], None, found[1])
        found = self._lookup(written)
        slug = unquote(fragment)
        if found is None or not slug or not found[0].endswith(_MARKDOWN_SUFFIXES):
            return None
        try:
            slugs = heading_slugs((self._root / found[0]).read_bytes())
        except (OSError, ValueError):
            return None
        return Target(found[0], slug, found[1]) if slug in slugs else None

    def missing_heading(self, value: str) -> bool:
        """Say whether ``value`` is ``path#slug`` for a repo Markdown file lacking that heading."""
        written, hash_mark, fragment = value.partition("#")
        found = self._lookup(written) if hash_mark else None
        slug = unquote(fragment)
        if found is None or not slug or not found[0].endswith(_MARKDOWN_SUFFIXES):
            return False
        try:
            slugs = heading_slugs((self._root / found[0]).read_bytes())
        except (OSError, ValueError):
            return False
        return slug not in slugs

    def resolves(self, value: str) -> bool:
        """Say whether ``value`` names a file, folder or heading in the repo."""
        return self.target(value) is not None


def repo_paths(repo: Path, file: Path, mode: str = "git") -> RepoPaths:
    """List the repo's tracked and untracked, unignored paths as seen from ``file``.

    In ``"fs"`` mode there is no Git, so every file under the repo counts as tracked.
    """
    root = repo.resolve()
    folder = file.resolve().parent
    if not folder.is_relative_to(root):
        raise ValueError("The target document is outside the supplied repository.")
    if mode == "fs":
        tracked, untracked = _walked(root), set[str]()
    else:
        tracked = _listed(root, "--cached")
        untracked = _listed(root, "--others", "--exclude-standard")
    return RepoPaths(root, folder.relative_to(root).as_posix(), tracked, untracked)


def offer_link(file: Path, repo: Path, target: Target) -> str | None:
    """Return the link from ``file`` to ``target``, or ``None`` when none is offered."""
    if not target.tracked and not OFFER_LINKS_TO_UNTRACKED:
        return None
    folder = file.resolve().parent.relative_to(repo.resolve()).as_posix()
    relative = posixpath.relpath(target.path, start=folder)
    link = "/".join(quote(part, safe="") for part in relative.split("/"))
    return f"{link}#{target.heading}" if target.heading is not None else link


def _in_label(block: Block, start: int, end: int) -> bool:
    return any(left <= start and end <= right for left, right in block.link_labels)


def resolved_references(
    scope: ProseScope, paths: RepoPaths, file: Path, repo: Path
) -> list[dict[str, object]]:
    """List the written references that resolve, with where each sits and its offered link.

    A reference inside a link label is already a link, so it gets no offer.
    """
    found: dict[tuple[str, bool], tuple[Target, list[dict[str, int]]]] = {}
    for block in (*scope.blocks, *scope.cells):
        for reference in block.references:
            target = paths.target(reference.value)
            if target is None:
                continue
            bare = not _in_label(block, *reference.syntax_span)
            line, column = location(scope.source, block.span(*reference.value_span)[0])
            _, places = found.setdefault((reference.value, bare), (target, []))
            places.append({"line": line, "column": column})
    return [
        {
            "text": text,
            "occurrences": places,
            "target": target.as_data(),
            "offer_link": offer_link(file, repo, target) if bare else None,
        }
        for (text, bare), (target, places) in found.items()
    ]
