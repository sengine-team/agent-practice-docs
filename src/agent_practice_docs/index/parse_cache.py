"""Persisted raw-parse cache for P2 incremental ``agent-practice-docs check``.

Provides a read/write interface to a SQLite-backed cache that stores the
results of markdown parsing, git-mtime lookups, and reference-mention scans.
The cache sits in the same ``.db`` file as the FTS/vec tables from
``SqliteFtsBackend``; it uses only additive ``CREATE TABLE IF NOT EXISTS``
so it never disturbs the ``docs``, ``chunk_meta``, ``vec_meta``, or
``chunks_vec`` tables.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date
from typing import TYPE_CHECKING, NamedTuple

from agent_practice_docs.core import version
from agent_practice_docs.index.parse_codec import (
    doc_from_json,
    doc_to_json,
    mentions_from_json,
    mentions_to_json,
)
from agent_practice_docs.index.store.backend import SQLITE_BUSY_TIMEOUT_MS

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.core.parse import ParsedDoc
    from agent_practice_docs.core.references import ReferenceMention

logger = logging.getLogger(__name__)

# Bump when ParsedDoc's shape changes (fields added, removed, or renamed).
# The whole-cache version key = {agent-practice-docs version}:{schema version} ONLY —
# NOT config, NOT git HEAD. Config changes are handled by re-derivation in
# Task 3 with the live config at build time; per-file HEAD invalidation uses
# the per-row HEAD key in git_mtime_cache. Keeping the key config-independent
# avoids spurious full-rebuilds when only a config value changes.
_PARSE_SCHEMA_VERSION: int = 3

_DDL_CACHE_META = "CREATE TABLE IF NOT EXISTS cache_meta (version_key TEXT NOT NULL)"

_DDL_PARSE_CACHE = (
    "CREATE TABLE IF NOT EXISTS parse_cache "
    "(path TEXT NOT NULL PRIMARY KEY, signal REAL NOT NULL, "
    "content_hash TEXT NOT NULL, data TEXT NOT NULL)"
)

_DDL_GIT_MTIME = (
    "CREATE TABLE IF NOT EXISTS git_mtime_cache "
    "(path TEXT NOT NULL, head TEXT NOT NULL, mtime TEXT NOT NULL, "
    "PRIMARY KEY (path, head))"
)

_DDL_REF_MENTIONS = (
    "CREATE TABLE IF NOT EXISTS ref_mentions "
    "(src TEXT NOT NULL PRIMARY KEY, signal REAL NOT NULL, "
    "content_hash TEXT NOT NULL, data TEXT NOT NULL)"
)


def current_version_key() -> str:
    """Build the cache version key via live attribute access on the ``core.version`` module.

    Uses ``core.version.__version__`` (NOT ``from ...core.version import __version__``).
    A captured binding misses monkeypatches applied during tests (e.g.
    ``monkeypatch.setattr(core.version, "__version__", "99.0.0")``), which would
    break the equivalence gate's version-bump shape.
    """
    return f"{version.__version__}:{_PARSE_SCHEMA_VERSION}"


class ParseRow(NamedTuple):
    """One parse-cache entry to persist."""

    path: str
    signal: float  # st_mtime + st_size of the document file
    content_hash: str
    doc: ParsedDoc


class GitMtimeRow(NamedTuple):
    """One git-mtime entry to persist.

    Only non-``None`` dates are stored — if ``git log`` returned nothing for
    a file, skip the row; the caller will re-query git on the next warm build.
    """

    path: str
    head: str
    mtime: date


class MentionsRow(NamedTuple):
    """One reference-mention entry to persist."""

    src: str
    signal: float  # st_mtime + st_size of the source file
    content_hash: str
    mentions: list[ReferenceMention]


class CacheView:
    """Immutable in-memory snapshot of the cache database.

    All rows are loaded into memory at construction time so the database
    connection can be closed immediately. The ``parse_for``, ``git_mtime_for``,
    and ``mentions_for`` methods never raise — they return ``None`` on a miss.
    """

    def __init__(
        self,
        parse: dict[str, tuple[float, str, ParsedDoc]],
        git_mtime: dict[tuple[str, str], date],
        mentions: dict[str, tuple[float, str, list[ReferenceMention]]],
    ) -> None:
        self._parse = parse
        self._git_mtime = git_mtime
        self._mentions = mentions

    def parsed_paths(self) -> frozenset[str]:
        """Return the document paths currently stored in ``parse_cache``."""
        return frozenset(self._parse)

    def parse_for(self, path: str, signal: float, content_hash: str) -> ParsedDoc | None:
        """Return the cached ``ParsedDoc`` only when BOTH signal and hash match."""
        row = self._parse.get(path)
        if row is None:
            return None
        stored_signal, stored_hash, doc = row
        if stored_signal != signal or stored_hash != content_hash:
            return None
        return doc

    def git_mtime_for(self, path: str, head: str) -> date | None:
        """Return the cached git mtime only when the stored HEAD matches."""
        return self._git_mtime.get((path, head))

    def mentions_for(
        self, src: str, signal: float, content_hash: str
    ) -> list[ReferenceMention] | None:
        """Return cached mentions only when BOTH signal and hash match."""
        row = self._mentions.get(src)
        if row is None:
            return None
        stored_signal, stored_hash, mentions = row
        if stored_signal != signal or stored_hash != content_hash:
            return None
        return mentions


def _parse_entries(con: sqlite3.Connection) -> dict[str, tuple[float, str, ParsedDoc]]:
    rows = con.execute("SELECT path, signal, content_hash, data FROM parse_cache").fetchall()
    return {str(p): (float(sig), str(h), doc_from_json(str(d))) for p, sig, h, d in rows}


def _git_mtime_entries(con: sqlite3.Connection) -> dict[tuple[str, str], date]:
    rows = con.execute("SELECT path, head, mtime FROM git_mtime_cache").fetchall()
    return {(str(p), str(head)): date.fromisoformat(str(miso)) for p, head, miso in rows}


def _mention_entries(
    con: sqlite3.Connection,
) -> dict[str, tuple[float, str, list[ReferenceMention]]]:
    rows = con.execute("SELECT src, signal, content_hash, data FROM ref_mentions").fetchall()
    return {str(s): (float(sig), str(h), mentions_from_json(str(d))) for s, sig, h, d in rows}


def load_cache(db_path: Path, version_key: str) -> CacheView | None:
    """Load the cache from *db_path*, returning ``None`` on any error.

    Returns ``None`` when the file is missing, the database is corrupt, the
    version/schema key does not match, or any ``sqlite3`` operation fails.
    Never raises.
    """
    try:
        if not db_path.exists():
            return None
        con = sqlite3.connect(str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
        con.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        try:
            # Version check — mismatch means the cache is stale; force a full rebuild.
            meta_rows = con.execute("SELECT version_key FROM cache_meta LIMIT 1").fetchall()
            if not meta_rows:
                return None
            stored_key: object = meta_rows[0][0]
            if stored_key != version_key:
                return None

            return CacheView(
                parse=_parse_entries(con),
                git_mtime=_git_mtime_entries(con),
                mentions=_mention_entries(con),
            )
        finally:
            con.close()
    except Exception:
        # Whatever is wrong with a cached row, parsing the documents again fixes it.
        logger.debug("parse cache is unreadable; rebuilding it", exc_info=True)
        return None


def _write_cache_rows(
    con: sqlite3.Connection,
    parse_rows: Sequence[ParseRow],
    git_mtime_rows: Sequence[GitMtimeRow],
    mentions_rows: Sequence[MentionsRow],
) -> None:
    if parse_rows:
        con.executemany(
            "INSERT OR REPLACE INTO parse_cache "
            "(path, signal, content_hash, data) VALUES (?, ?, ?, ?)",
            [(r.path, r.signal, r.content_hash, doc_to_json(r.doc)) for r in parse_rows],
        )
    if git_mtime_rows:
        con.executemany(
            "INSERT OR REPLACE INTO git_mtime_cache (path, head, mtime) VALUES (?, ?, ?)",
            [(r.path, r.head, r.mtime.isoformat()) for r in git_mtime_rows],
        )
    if mentions_rows:
        con.executemany(
            "INSERT OR REPLACE INTO ref_mentions "
            "(src, signal, content_hash, data) VALUES (?, ?, ?, ?)",
            [
                (r.src, r.signal, r.content_hash, mentions_to_json(r.mentions))
                for r in mentions_rows
            ],
        )


def prune_parse_cache(db_path: Path, deleted_paths: Sequence[str]) -> None:
    """Remove deleted document paths from ``parse_cache``."""
    if not deleted_paths:
        return
    con = sqlite3.connect(str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
    con.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
    try:
        with con:
            con.executemany(
                "DELETE FROM parse_cache WHERE path = ?",
                [(path,) for path in deleted_paths],
            )
    finally:
        con.close()


def write_cache(
    db_path: Path,
    version_key: str,
    parse_rows: Sequence[ParseRow],
    git_mtime_rows: Sequence[GitMtimeRow],
    mentions_rows: Sequence[MentionsRow],
) -> None:
    """Write cache rows transactionally into *db_path*.

    Creates the four cache tables with ``CREATE TABLE IF NOT EXISTS``, which
    is safe to call on a ``db_path`` that already holds FTS5/vec tables —
    those tables are never touched. All DML (inserts) executes in a single
    transaction so the DB is never left in a half-written state.
    """
    con = sqlite3.connect(str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
    con.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
    try:
        # DDL is auto-committed by SQLite; safe to run outside the transaction.
        con.execute(_DDL_CACHE_META)
        con.execute(_DDL_PARSE_CACHE)
        con.execute(_DDL_GIT_MTIME)
        con.execute(_DDL_REF_MENTIONS)
        existing_meta = con.execute("SELECT version_key FROM cache_meta LIMIT 1").fetchall()
        meta_matches = bool(existing_meta) and existing_meta[0][0] == version_key
        if meta_matches and not (parse_rows or git_mtime_rows or mentions_rows):
            return
        with con:  # single atomic transaction for all DML
            if not meta_matches:
                for table in ("parse_cache", "git_mtime_cache", "ref_mentions", "cache_meta"):
                    con.execute(f"DELETE FROM {table}")
                con.execute("INSERT INTO cache_meta (version_key) VALUES (?)", (version_key,))
            _write_cache_rows(con, parse_rows, git_mtime_rows, mentions_rows)
    finally:
        con.close()
