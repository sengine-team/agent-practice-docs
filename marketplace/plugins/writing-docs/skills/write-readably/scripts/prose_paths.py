"""Tell which written paths lead to files tracked in the document's repository."""

from __future__ import annotations

import posixpath
import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# A line number or heading fragment after a path still points at the same file.
_LOCATION_SUFFIX = re.compile(r"(?:#[^/]*|:[0-9]+(?:[-:][0-9]+)*)$")


@dataclass(frozen=True)
class TrackedPaths:
    """Tracked files and the folders that hold them, relative to the repository."""

    entries: frozenset[str]
    folder: str

    def resolves(self, value: str) -> bool:
        """Say whether ``value`` names a tracked file or folder.

        A path is read relative to the document's folder first, then to the
        repository root. A path that leaves the repository never resolves.
        """
        written = _LOCATION_SUFFIX.sub("", value).rstrip("/")
        if not written or "://" in written:
            return False
        bases = (".",) if written.startswith("/") else (self.folder, ".")
        for base in bases:
            candidate = posixpath.normpath(posixpath.join(base, written.lstrip("/")))
            if candidate.split("/", 1)[0] != ".." and candidate in self.entries:
                return True
        return False

    def missing_heading(self, value: str) -> bool:
        """Say whether ``value`` names a heading its file lacks; the fallback reads no headings."""
        del value
        return False


def tracked_paths(repo: Path, file: Path) -> TrackedPaths:
    """List the files Git tracks in ``repo``, as seen from ``file``'s folder."""
    root = repo.resolve()
    folder = file.resolve().parent
    if not folder.is_relative_to(root):
        raise ValueError("The target document is outside the supplied repository.")
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached"],
        check=True,
        capture_output=True,
    )
    entries: set[str] = set()
    for item in result.stdout.split(b"\0"):
        # Keep undecodable bytes; such a name simply never matches written text.
        name = item.decode("utf-8", errors="surrogateescape")
        while name and name not in entries:
            entries.add(name)
            name = posixpath.dirname(name)
    return TrackedPaths(frozenset(entries), folder.relative_to(root).as_posix())
