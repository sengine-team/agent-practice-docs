"""Non-md reference scanning for repo-wide doc discovery.

Scans non-markdown source/config files for repo-relative ``.md`` mentions so the
indexer can emit reverse-referral (``referred_by``) edges from code to docs. The
non-md source path becomes an edge endpoint but never a graph node, so it is not
searchable via ``find_docs``.

This module must NOT import ``embed``/torch/sentence_transformers: it is imported
in-process by the indexer during ``check``, which must stay lightweight.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import (
    _excluded,  # type: ignore[reportPrivateUsage]
    _git_listed,  # type: ignore[reportPrivateUsage]
    _has_glob_magic,  # type: ignore[reportPrivateUsage]
    matches_any,
    normalize_patterns,
)
from agent_practice_docs.core.parse import INLINE_LINK_TARGET_RE

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

logger = logging.getLogger(__name__)

# Defensive bounds so scanning a repo-wide file set stays cheap and robust.
_MAX_LINE_LEN = 1000
_MAX_FILE_BYTES = 1_000_000

# Labeled convention: ``# Doc:`` / ``# Spec:`` (any comment leader, any language).
_LABELED_RE = re.compile(r"\b(?:Doc|Spec)\s*:\s*(\S+)")
# Bare repo-relative ``.md`` token with optional ``#anchor``. The character class
# intentionally excludes glob magic (``*?[]``) so patterns are not captured.
_BARE_MD_RE = re.compile(r"[\w./\-]+\.md(?:#[\w./%\-]+)?")
_URL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.IGNORECASE)


@dataclass(frozen=True)
class ReferenceMention:
    """A repo-relative ``.md`` reference found in a non-md source file."""

    src: str
    dst: str
    raw_target: str
    anchor: str | None
    source_line: int


def discover_reference_sources(
    repo_root: Path,
    mode: str,
    reference_include: list[str],
    reference_exclude: list[str],
    include_untracked: bool = False,
) -> list[Path]:
    """Repo-relative non-md source files to scan for doc references.

    Reuses discover's git listing and its DEFAULT_EXCLUDES/dot-dir hard-excludes,
    so heavy/generated dirs (``.git``, ``.venv``, ``node_modules``,
    ``.worktrees``, any dot-dir) are always skipped regardless of
    ``reference_exclude``. When ``include_untracked`` is set, working-tree source
    files not yet committed (but not gitignored) are scanned too, so a new
    untracked source's doc references are indexed without a ``git add`` first.
    """
    include_patterns = normalize_patterns(reference_include, "reference_include")
    if not include_patterns:
        return []
    extra = set(normalize_patterns(reference_exclude, "reference_exclude"))
    if mode == "git":
        candidates = _git_listed(repo_root, include_untracked=include_untracked)
    else:
        candidates = [p.relative_to(repo_root) for p in repo_root.rglob("*") if p.is_file()]
    out = [
        rel
        for rel in candidates
        if matches_any(rel.as_posix(), include_patterns) and not _excluded(rel, extra)
    ]
    return sorted(out)


def scan_reference_source(repo_root: Path, rel: str) -> list[ReferenceMention]:
    """Read one reference source (errors=replace, oversize-guarded) and scan it.

    Unreadable files are skipped with a warning (spec §Error Handling).
    """
    fpath = repo_root / rel
    try:
        if fpath.stat().st_size > _MAX_FILE_BYTES:
            return []
        text = fpath.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.warning("reference source unreadable (%s); skipping %s", exc, rel)
        return []
    return scan_file(rel, text)


def scan_file(rel: str, text: str) -> list[ReferenceMention]:
    """Extract repo-relative ``.md`` mentions from *text* (one source file)."""
    if len(text) > _MAX_FILE_BYTES:
        return []
    if "\x00" in text:  # binary content
        return []
    mentions: list[ReferenceMention] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if len(line) > _MAX_LINE_LEN:
            continue
        for raw in _line_candidates(line):
            mention = _to_mention(rel, raw, lineno)
            if mention is not None:
                mentions.append(mention)
    return mentions


def _line_candidates(line: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for token in _iter_raw_tokens(line):
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out


def _iter_raw_tokens(line: str) -> Iterator[str]:
    for labeled in _LABELED_RE.finditer(line):
        yield labeled.group(1)
    for href in INLINE_LINK_TARGET_RE.findall(line):
        yield str(href)
    for bare in _BARE_MD_RE.finditer(line):
        yield bare.group(0)


def _to_mention(src: str, raw: str, lineno: int) -> ReferenceMention | None:
    token = raw.strip()
    if not token:
        return None
    # Reject URLs, including protocol-relative or scheme-stripped forms that the
    # bare-token regex can surface (e.g. ``//example.com/page.md``).
    if _URL_RE.match(token) or "://" in token or token.startswith("//"):
        return None
    if _has_glob_magic(token):  # e.g. agent-practice-docs.toml's "*.md"
        return None
    path_part, sep, anchor_part = token.partition("#")
    anchor = (anchor_part or None) if sep else None
    if path_part.startswith("./"):
        path_part = path_part[2:]
    elif path_part.startswith("/"):
        # A leading-/ mention is repo-root-relative; strip the / so the dst can
        # resolve against the indexed docs (protocol-relative "//" is already
        # rejected above as a URL).
        path_part = path_part.lstrip("/")
    if not path_part.endswith(".md"):
        return None
    return ReferenceMention(
        src=src,
        dst=path_part,
        raw_target=token,
        anchor=anchor,
        source_line=lineno,
    )
