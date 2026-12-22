"""Persisted raw-parse cache for P2 incremental ``agent-practice-docs check``.

Provides a read/write interface to a SQLite-backed cache that stores the
results of markdown parsing, git-mtime lookups, and reference-mention scans.
The cache sits in the same ``.db`` file as the FTS/vec tables from
``SqliteFtsBackend``; it uses only additive ``CREATE TABLE IF NOT EXISTS``
so it never disturbs the ``docs``, ``chunk_meta``, ``vec_meta``, or
``chunks_vec`` tables.
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from datetime import date
from typing import TYPE_CHECKING, NamedTuple, cast

from agent_practice_docs.core import version
from agent_practice_docs.core.parse import ParsedDoc, ParsedHeading, ParsedLink
from agent_practice_docs.core.references import ReferenceMention
from agent_practice_docs.index.store.backend import SQLITE_BUSY_TIMEOUT_MS

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

# Bump when ParsedDoc's shape changes (fields added, removed, or renamed).
# The whole-cache version key = {agent-practice-docs version}:{schema version} ONLY —
# NOT config, NOT git HEAD. Config changes are handled by re-derivation in
# Task 3 with the live config at build time; per-file HEAD invalidation uses
# the per-row HEAD key in git_mtime_cache. Keeping the key config-independent
# avoids spurious full-rebuilds when only a config value changes.
_PARSE_SCHEMA_VERSION: int = 2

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

            # Parse rows.
            parse: dict[str, tuple[float, str, ParsedDoc]] = {}
            for row in con.execute(
                "SELECT path, signal, content_hash, data FROM parse_cache"
            ).fetchall():
                p, sig, h, d = str(row[0]), float(row[1]), str(row[2]), str(row[3])
                parse[p] = (sig, h, _doc_from_json(d))

            # Git-mtime rows.
            git_mtime: dict[tuple[str, str], date] = {}
            for row in con.execute("SELECT path, head, mtime FROM git_mtime_cache").fetchall():
                p, head, miso = str(row[0]), str(row[1]), str(row[2])
                git_mtime[(p, head)] = date.fromisoformat(miso)

            # Reference-mention rows.
            mentions: dict[str, tuple[float, str, list[ReferenceMention]]] = {}
            for row in con.execute(
                "SELECT src, signal, content_hash, data FROM ref_mentions"
            ).fetchall():
                src, sig, h, d = str(row[0]), float(row[1]), str(row[2]), str(row[3])
                mentions[src] = (sig, h, _mentions_from_json(d))

            return CacheView(parse=parse, git_mtime=git_mtime, mentions=mentions)
        finally:
            con.close()
    except Exception:  # intentional: never raise — return None on any error
        return None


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
        with con:  # single atomic transaction for all DML
            con.execute("DELETE FROM cache_meta")
            con.execute("INSERT INTO cache_meta (version_key) VALUES (?)", (version_key,))
            con.executemany(
                "INSERT OR REPLACE INTO parse_cache "
                "(path, signal, content_hash, data) VALUES (?, ?, ?, ?)",
                [(r.path, r.signal, r.content_hash, _doc_to_json(r.doc)) for r in parse_rows],
            )
            con.executemany(
                "INSERT OR REPLACE INTO git_mtime_cache (path, head, mtime) VALUES (?, ?, ?)",
                [(r.path, r.head, r.mtime.isoformat()) for r in git_mtime_rows],
            )
            con.executemany(
                "INSERT OR REPLACE INTO ref_mentions "
                "(src, signal, content_hash, data) VALUES (?, ?, ?, ?)",
                [
                    (r.src, r.signal, r.content_hash, _mentions_to_json(r.mentions))
                    for r in mentions_rows
                ],
            )
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def _doc_to_json(doc: ParsedDoc) -> str:
    """Serialize *doc* to JSON via ``dataclasses.asdict``.

    ``dataclasses.asdict`` recursively converts ``ParsedLink`` and
    ``ParsedHeading`` sub-dataclasses to dicts; ``AgentAttrs`` dict fields
    pass through as-is.  All fields are JSON-primitive-or-collection, so
    ``json.dumps`` always succeeds.
    """
    return json.dumps(dataclasses.asdict(doc))


def _mentions_to_json(mentions: list[ReferenceMention]) -> str:
    """Serialize a ``ReferenceMention`` list to JSON."""
    return json.dumps([dataclasses.asdict(m) for m in mentions])


# ---------------------------------------------------------------------------
# Deserialization
# ---------------------------------------------------------------------------


def _doc_from_json(text: str) -> ParsedDoc:
    """Reconstruct a ``ParsedDoc`` from JSON produced by ``_doc_to_json``."""
    raw: object = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("parse_cache: expected JSON object for ParsedDoc")
    d = cast("dict[str, object]", raw)

    title_v = d.get("title")
    title = title_v if isinstance(title_v, str) else None

    links_v = d.get("links", [])
    if not isinstance(links_v, list):
        raise ValueError("parse_cache: 'links' must be a list")
    links: list[ParsedLink] = []
    for item in cast("list[object]", links_v):
        if not isinstance(item, dict):
            raise ValueError("parse_cache: each link must be a JSON object")
        links.append(_link_from_dict(cast("dict[str, object]", item)))

    slugs_v = d.get("heading_slugs", [])
    if not isinstance(slugs_v, list):
        raise ValueError("parse_cache: 'heading_slugs' must be a list")
    heading_slugs = [str(s) for s in cast("list[object]", slugs_v)]

    headings_v = d.get("headings", [])
    if not isinstance(headings_v, list):
        raise ValueError("parse_cache: 'headings' must be a list")
    headings: list[ParsedHeading] = []
    for item in cast("list[object]", headings_v):
        if not isinstance(item, dict):
            raise ValueError("parse_cache: each heading must be a JSON object")
        headings.append(_heading_from_dict(cast("dict[str, object]", item)))

    agent_index = _coerce_str_dict(d.get("agent_index"))
    metadata = _coerce_str_dict(d.get("metadata"))

    lc_v = d.get("line_count", 0)
    line_count = lc_v if isinstance(lc_v, int) and not isinstance(lc_v, bool) else 0

    wc_v = d.get("word_count", 0)
    word_count = wc_v if isinstance(wc_v, int) and not isinstance(wc_v, bool) else 0

    warn_v = d.get("warnings", [])
    if not isinstance(warn_v, list):
        raise ValueError("parse_cache: 'warnings' must be a list")
    warnings = [str(w) for w in cast("list[object]", warn_v)]

    return ParsedDoc(
        title=title,
        links=links,
        heading_slugs=heading_slugs,
        headings=headings,
        agent_index=agent_index,
        metadata=metadata,
        line_count=line_count,
        word_count=word_count,
        warnings=warnings,
    )


def _link_from_dict(d: dict[str, object]) -> ParsedLink:
    target_v = d.get("target", "")
    anchor_v = d.get("anchor")
    line_v = d.get("line")
    is_image_v = d.get("is_image", False)
    is_external_v = d.get("is_external", False)
    return ParsedLink(
        target=str(target_v) if target_v is not None else "",
        anchor=anchor_v if isinstance(anchor_v, str) else None,
        line=line_v if isinstance(line_v, int) and not isinstance(line_v, bool) else None,
        is_image=bool(is_image_v),
        is_external=bool(is_external_v),
    )


def _heading_from_dict(d: dict[str, object]) -> ParsedHeading:
    text_v = d.get("text", "")
    slug_v = d.get("slug", "")
    level_v = d.get("level", 1)
    line_v = d.get("line", 1)
    end_line_v = d.get("end_line", 1)
    return ParsedHeading(
        text=str(text_v),
        slug=str(slug_v),
        level=level_v if isinstance(level_v, int) and not isinstance(level_v, bool) else 1,
        line=line_v if isinstance(line_v, int) and not isinstance(line_v, bool) else 1,
        end_line=(
            end_line_v if isinstance(end_line_v, int) and not isinstance(end_line_v, bool) else 1
        ),
    )


def _mentions_from_json(text: str) -> list[ReferenceMention]:
    """Reconstruct ``ReferenceMention`` list from JSON produced by ``_mentions_to_json``."""
    raw: object = json.loads(text)
    if not isinstance(raw, list):
        raise ValueError("parse_cache: expected JSON array for ReferenceMention list")
    result: list[ReferenceMention] = []
    for item in cast("list[object]", raw):
        if not isinstance(item, dict):
            raise ValueError("parse_cache: each mention must be a JSON object")
        result.append(_mention_from_dict(cast("dict[str, object]", item)))
    return result


def _mention_from_dict(d: dict[str, object]) -> ReferenceMention:
    src_v = d.get("src", "")
    dst_v = d.get("dst", "")
    rt_v = d.get("raw_target", "")
    anchor_v = d.get("anchor")
    sl_v = d.get("source_line", 0)
    return ReferenceMention(
        src=str(src_v),
        dst=str(dst_v),
        raw_target=str(rt_v),
        anchor=anchor_v if isinstance(anchor_v, str) else None,
        source_line=sl_v if isinstance(sl_v, int) and not isinstance(sl_v, bool) else 0,
    )


def _coerce_str_dict(v: object) -> dict[str, str] | None:
    """Coerce a JSON object to ``dict[str, str]``, or return ``None``."""
    if not isinstance(v, dict):
        return None
    raw = cast("dict[object, object]", v)
    return {str(k): str(val) for k, val in raw.items()}
