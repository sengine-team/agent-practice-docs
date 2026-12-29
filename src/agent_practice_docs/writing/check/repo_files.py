"""List a repo's files, and tell which of them are copies that a session folder holds."""

from __future__ import annotations

import os
import posixpath
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from agent_practice_docs.core.type_defs import parse_json_object

_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
_SESSION_SCHEMA = 2
# What ``prepare`` always writes: the manifest keys, and the files beside it.
_MANIFEST_KEYS = frozenset(
    {
        "schema",
        "agent_practice_docs_version",
        "source",
        "source_sha256",
        "mode",
        "repo",
        "offered_links",
    }
)
_SESSION_FILES = ("contract.json", "scan.json", "source.snapshot", "brief.md")
# What ``verify-edit`` writes beside them.
_VERIFY_FILES = (
    "final-scan.json",
    "verification.json",
    "candidate-contract.json",
    "candidate.unwrapped",
)


class InboundUnavailableError(ValueError):
    """The repo's files could not be listed or read, so the link set is incomplete."""


def git_files(root: Path, *args: str) -> list[bytes]:
    """Return the names ``git ls-files`` prints; raises CalledProcessError or OSError."""
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", *args], check=True, capture_output=True
    )
    return [item for item in result.stdout.split(b"\0") if item]


def walk_files(root: Path) -> list[Path]:
    """List every file under ``root`` without Git; raises the first OSError of the walk."""
    errors: list[OSError] = []
    found: list[Path] = []
    for directory, subdirectories, names in os.walk(root, onerror=errors.append):
        subdirectories[:] = [name for name in subdirectories if name != ".git"]
        found.extend(Path(directory) / name for name in names)
    if errors:
        raise errors[0]
    return found


def is_markdown(name: str) -> bool:
    return Path(name).suffix.lower() in _MARKDOWN_SUFFIXES


def stderr_text(exc: subprocess.CalledProcessError) -> str:
    stderr: object = exc.stderr
    if isinstance(stderr, bytes) and stderr.strip():
        return stderr.decode("utf-8", "replace").strip()
    return str(exc)


def listed_markdown(root: Path, mode: str) -> list[Path]:
    """List the repo's Markdown files with git, or by walking it in filesystem mode."""
    try:
        if mode != "git":
            return [path for path in walk_files(root) if is_markdown(path.name)]
        items = git_files(root, "--cached", "--others", "--exclude-standard")
    except subprocess.CalledProcessError as exc:
        raise InboundUnavailableError(
            f"Could not list the repo's files with git: {stderr_text(exc)}"
        ) from exc
    except OSError as exc:
        raise InboundUnavailableError(f"Could not list the repo's files: {exc}") from exc
    names = (os.fsdecode(item) for item in items)
    return [root / name for name in names if is_markdown(name)]


def with_folders(names: set[str]) -> set[str]:
    """Add every folder that holds one of ``names``."""
    entries: set[str] = set()
    for name in names:
        while name and name not in entries:
            entries.add(name)
            name = posixpath.dirname(name)
    return entries


def _own_files(directory: Path) -> frozenset[str]:
    """Name every file that ``prepare`` and ``verify-edit`` write in a session folder, or none.

    A folder qualifies only when its manifest carries every key ``prepare``
    writes and the files beside it exist. A look-alike manifest hides nothing.
    """
    try:
        data = (directory / "manifest.json").read_bytes()
        manifest = parse_json_object(data, context="manifest")
    except (OSError, TypeError, ValueError):
        return frozenset()
    if manifest.get("schema") != _SESSION_SCHEMA:
        return frozenset()
    source = manifest.get("source")
    if not manifest.keys() >= _MANIFEST_KEYS or not isinstance(source, str):
        return frozenset()
    candidate = f"candidate{Path(source).suffix}"
    if not all((directory / name).is_file() for name in (*_SESSION_FILES, candidate)):
        return frozenset()
    return frozenset({"manifest.json", *_SESSION_FILES, candidate, *_VERIFY_FILES})


@dataclass
class SessionFolders:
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
