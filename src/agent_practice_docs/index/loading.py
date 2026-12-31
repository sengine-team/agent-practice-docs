"""Read and parse the discovered documents, reusing cached parses when asked."""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_practice_docs.core import references
from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.core.search_budget import check as check_search_budget
from agent_practice_docs.index.infer import git_mtime

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date
    from pathlib import Path

    from agent_practice_docs.core.parse import ParsedDoc
    from agent_practice_docs.core.references import ReferenceMention
    from agent_practice_docs.index.parse_cache import CacheView, GitMtimeRow, MentionsRow, ParseRow


@dataclass
class LoadedDocs:
    """Parsed documents plus the cache rows to write once the FTS index has committed."""

    repo_root: Path
    caching: bool = False
    head: str = ""
    view: CacheView | None = None
    parsed: dict[str, ParsedDoc] = field(default_factory=dict[str, "ParsedDoc"])
    bodies: dict[str, str] = field(default_factory=dict[str, str])
    mtimes: dict[str, float] = field(default_factory=dict[str, float])
    parse_rows: list[ParseRow] = field(default_factory=list["ParseRow"])
    git_mtime_rows: list[GitMtimeRow] = field(default_factory=list["GitMtimeRow"])
    mentions_rows: list[MentionsRow] = field(default_factory=list["MentionsRow"])
    deleted_paths: tuple[str, ...] = ()
    docs_changed: bool = True

    def git_mtime(self, root: Path, rel: str) -> date | None:
        """The last commit date of *rel*, from the cache when this build keeps one."""
        if not self.caching:
            return git_mtime(root, rel)
        if self.view is not None and (hit := self.view.git_mtime_for(rel, self.head)) is not None:
            return hit
        result = git_mtime(root, rel)
        if result is not None:
            from agent_practice_docs.index.parse_cache import GitMtimeRow

            self.git_mtime_rows.append(GitMtimeRow(path=rel, head=self.head, mtime=result))
        return result

    def reference_mentions(self, scan_root: Path, ref_rel: str) -> list[ReferenceMention]:
        """Return ``.md`` mentions for *ref_rel*, reusing cached mentions when stat matches."""
        if not self.caching:
            return references.scan_reference_source(scan_root, ref_rel)
        try:
            st = (scan_root / ref_rel).stat()
        except OSError:
            return references.scan_reference_source(scan_root, ref_rel)
        cache_key = (
            ref_rel
            if scan_root == self.repo_root
            else f"{scan_root.resolve().as_posix()}::{ref_rel}"
        )
        signal = st.st_mtime + st.st_size
        stat_stamp = f"stat:{st.st_mtime_ns}:{st.st_size}:{st.st_ctime_ns}:{st.st_ino}"
        if (
            self.view is not None
            and (hit := self.view.mentions_for(cache_key, signal, stat_stamp)) is not None
        ):
            return hit
        mentions = references.scan_reference_source(scan_root, ref_rel)
        from agent_practice_docs.index.parse_cache import MentionsRow

        self.mentions_rows.append(
            MentionsRow(src=cache_key, signal=signal, content_hash=stat_stamp, mentions=mentions)
        )
        return mentions

    def write_cache(self, db_path: Path) -> None:
        if not self.caching:
            return
        has_rows = bool(self.parse_rows or self.git_mtime_rows or self.mentions_rows)
        if self.view is not None and not has_rows and not self.deleted_paths:
            return
        from agent_practice_docs.index.parse_cache import (
            current_version_key,
            prune_parse_cache,
            write_cache,
        )

        if self.view is None or has_rows:
            write_cache(
                db_path,
                current_version_key(),
                self.parse_rows,
                self.git_mtime_rows,
                self.mentions_rows,
            )
        if self.deleted_paths:
            prune_parse_cache(db_path, self.deleted_paths)


def _git_head(repo_root: Path) -> str:
    """Return the current git HEAD commit hash, or '' on any failure."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
    except (OSError, UnicodeDecodeError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def load_cached_documents(repo_root: Path, rels: Sequence[str], db_path: Path) -> LoadedDocs:
    """Incremental build: reuse a cached parse when a file's signal and content hash match.

    Every file is still read, so same-size, same-second edits cannot collide. A cold or
    corrupt cache parses everything.
    """
    from agent_practice_docs.index.parse_cache import ParseRow, current_version_key, load_cache

    view = load_cache(db_path, current_version_key())
    loaded = LoadedDocs(repo_root, caching=True, head=_git_head(repo_root), view=view)
    for rel in rels:
        check_search_budget()
        fpath = repo_root / rel
        st = fpath.stat()
        signal = st.st_mtime + st.st_size
        text = fpath.read_text(encoding="utf-8", errors="replace")
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        cached = view.parse_for(rel, signal, content_hash) if view is not None else None
        parsed = cached if cached is not None else parse_markdown(text)
        loaded.parsed[rel] = parsed
        loaded.bodies[rel] = text
        loaded.mtimes[rel] = signal
        if cached is None:
            loaded.parse_rows.append(
                ParseRow(path=rel, signal=signal, content_hash=content_hash, doc=parsed)
            )
    if view is not None:
        loaded.deleted_paths = tuple(sorted(view.parsed_paths() - set(rels)))
        loaded.docs_changed = bool(loaded.parse_rows or loaded.deleted_paths)
    return loaded


def load_documents(repo_root: Path, rels: Sequence[str]) -> LoadedDocs:
    """Full build: parse every file, with no cache reads or writes."""
    loaded = LoadedDocs(repo_root)
    for rel in rels:
        check_search_budget()
        fpath = repo_root / rel
        text = fpath.read_text(encoding="utf-8", errors="replace")
        loaded.parsed[rel] = parse_markdown(text)
        loaded.bodies[rel] = text
        st = fpath.stat()
        loaded.mtimes[rel] = st.st_mtime + st.st_size
    return loaded
