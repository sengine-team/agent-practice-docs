"""Tests for parse_cache — persisted raw-parse cache (Task 2, P2).

TDD: all tests written before the implementation; they start RED and go GREEN
once src/agent_practice_docs/index/parse_cache.py is implemented.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import date
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core import references
from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.core.parse import ParsedDoc, ParsedHeading, ParsedLink
from agent_practice_docs.core.references import ReferenceMention
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.index.parse_cache import (
    CacheView,
    GitMtimeRow,
    MentionsRow,
    ParseRow,
    current_version_key,
    load_cache,
    write_cache,
)
from agent_practice_docs.index.store.backend import SqliteFtsBackend
from tests.conftest import git_run, make_git_repo

if TYPE_CHECKING:
    from pathlib import Path

# Shared rich fixtures

# A full ParsedDoc with every non-trivial field populated.
_FULL_DOC = ParsedDoc(
    title="Alpha Doc",
    links=[
        ParsedLink(target="b.md", anchor="intro", line=5, is_image=False, is_external=False),
        ParsedLink(
            target="https://example.com/img.png",
            anchor=None,
            line=8,
            is_image=True,
            is_external=True,
        ),
        # line=None edge-case
        ParsedLink(target="c.md", anchor=None, line=None, is_image=False, is_external=False),
    ],
    heading_slugs=["alpha-doc", "introduction", "appendix"],
    headings=[
        ParsedHeading(text="Alpha Doc", slug="alpha-doc", level=1, line=1, end_line=100),
        ParsedHeading(text="Introduction", slug="introduction", level=2, line=3, end_line=50),
        ParsedHeading(text="Appendix", slug="appendix", level=2, line=50, end_line=100),
    ],
    agent_index={"kind": "spec", "status": "active", "level": "I1"},
    metadata={"status": "active", "last_verified": "2026-01-01"},
    line_count=100,
    word_count=500,
    warnings=["unknown field 'foo'", "duplicate heading 'intro'"],
)

_FULL_MENTIONS: list[ReferenceMention] = [
    ReferenceMention(
        src="src/x.py",
        dst="docs/a.md",
        raw_target="docs/a.md",
        anchor=None,
        source_line=3,
    ),
    ReferenceMention(
        src="src/x.py",
        dst="docs/b.md",
        raw_target="docs/b.md#sec",
        anchor="sec",
        source_line=7,
    ),
]

_PATH = "docs/a.md"
_SRC = "src/x.py"
_SIGNAL: float = 1234567.89
_HASH = "sha256:deadbeef"
_HEAD = "abc123deadbeef"
_MTIME = date(2026, 1, 15)


def _write_one(
    db_path: Path,
    *,
    signal: float = _SIGNAL,
    content_hash: str = _HASH,
) -> None:
    """Write a single-doc cache into db_path using the current version key."""
    write_cache(
        db_path,
        current_version_key(),
        parse_rows=[ParseRow(path=_PATH, signal=signal, content_hash=content_hash, doc=_FULL_DOC)],
        git_mtime_rows=[GitMtimeRow(path=_PATH, head=_HEAD, mtime=_MTIME)],
        mentions_rows=[
            MentionsRow(
                src=_SRC,
                signal=signal,
                content_hash=content_hash,
                mentions=_FULL_MENTIONS,
            )
        ],
    )


# parse_for round-trip and miss cases


def test_parse_for_round_trips_full_doc(tmp_path: Path) -> None:
    """A full ParsedDoc survives write_cache → load_cache → parse_for byte-exactly."""
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    result = view.parse_for(_PATH, _SIGNAL, _HASH)
    assert result == _FULL_DOC


def test_parse_for_none_on_signal_mismatch(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    assert view.parse_for(_PATH, _SIGNAL + 1.0, _HASH) is None


def test_parse_for_none_on_hash_mismatch(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    assert view.parse_for(_PATH, _SIGNAL, "wrong_hash") is None


def test_parse_for_none_on_absent_path(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    assert view.parse_for("docs/nonexistent.md", _SIGNAL, _HASH) is None


# git_mtime_for round-trip and miss cases


def test_git_mtime_for_round_trips_date(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    result = view.git_mtime_for(_PATH, _HEAD)
    assert result == _MTIME


def test_git_mtime_for_none_on_head_mismatch(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    assert view.git_mtime_for(_PATH, "different_head_sha") is None


# mentions_for round-trip and miss cases


def test_mentions_for_round_trips(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    result = view.mentions_for(_SRC, _SIGNAL, _HASH)
    assert result == _FULL_MENTIONS


def test_mentions_for_none_on_signal_mismatch(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    assert view.mentions_for(_SRC, _SIGNAL + 1.0, _HASH) is None


def test_mentions_for_none_on_hash_mismatch(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    view = load_cache(db_path, current_version_key())
    assert view is not None
    assert view.mentions_for(_SRC, _SIGNAL, "wrong_hash") is None


# load_cache failure modes


def test_version_key_mismatch_returns_none(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _write_one(db_path)
    assert load_cache(db_path, "bad-version-key-99.0.0:42") is None


def test_missing_db_returns_none(tmp_path: Path) -> None:
    db_path = tmp_path / "does_not_exist.db"
    assert load_cache(db_path, current_version_key()) is None


def test_corrupt_db_returns_none(tmp_path: Path) -> None:
    db_path = tmp_path / "corrupt.db"
    db_path.write_bytes(b"this is not a valid SQLite database\x00\xff\xfe garbage")
    assert load_cache(db_path, current_version_key()) is None


@pytest.mark.parametrize("data", ["[]", "[" * 100_000])
def test_a_row_with_unexpected_json_returns_none(tmp_path: Path, data: str) -> None:
    db_path = tmp_path / "index.db"
    write_cache(
        db_path, current_version_key(), [ParseRow("docs/a.md", 1.0, "h", _FULL_DOC)], [], []
    )
    with sqlite3.connect(db_path) as con:
        con.execute("UPDATE parse_cache SET data = ?", (data,))
    con.close()

    assert load_cache(db_path, current_version_key()) is None


# Additive coexistence: cache tables must not disturb existing FTS tables


def test_additive_coexistence(tmp_path: Path) -> None:
    """Cache tables added to an FTS DB must not corrupt FTS; both must co-exist."""
    db_path = tmp_path / "index.db"

    # 1. Populate FTS backend first.
    be = SqliteFtsBackend(db_path)
    nodes: list[Node] = [
        Node(path="docs/a.md", title="Alpha Doc", status=Status.active),
        Node(path="docs/b.md", title="Beta Doc", status=Status.draft),
    ]
    bodies = {
        "docs/a.md": "alpha content in the index",
        "docs/b.md": "beta content in the index",
    }
    be.index(nodes, bodies)

    # 2. Write cache tables into the SAME DB file.
    _write_one(db_path)

    # 3. FTS search still returns correct results.
    fts_hits = be.search("alpha", statuses=None, limit=5)
    assert any(p == "docs/a.md" for p, _ in fts_hits), (
        f"FTS search broken after cache write: {fts_hits}"
    )

    # 4. Cache round-trips correctly through the shared DB.
    view = load_cache(db_path, current_version_key())
    assert view is not None
    result = view.parse_for(_PATH, _SIGNAL, _HASH)
    assert result == _FULL_DOC


# Malformed JSON rows in a valid SQLite DB


@pytest.mark.parametrize(
    ("table", "pk_col", "pk_val", "bad_json", "label"),
    [
        # parse_cache: 'links' value is not a list
        ("parse_cache", "path", _PATH, '{"links": 42}', "links-not-a-list"),
        # parse_cache: 'links' element is not a dict
        ("parse_cache", "path", _PATH, '{"links": [42]}', "link-elem-not-dict"),
        # ref_mentions: outer JSON is not a list
        ("ref_mentions", "src", _SRC, '"not_a_list"', "mentions-not-a-list"),
        # ref_mentions: a mention element is not a dict
        ("ref_mentions", "src", _SRC, "[42]", "mention-elem-not-dict"),
    ],
)
def test_malformed_json_row_returns_none(
    tmp_path: Path,
    table: str,
    pk_col: str,
    pk_val: str,
    bad_json: str,
    label: str,
) -> None:
    """A structurally-malformed JSON row in a valid SQLite DB must return None, not raise."""
    db_path = tmp_path / "index.db"
    _write_one(db_path)

    con = sqlite3.connect(str(db_path))
    try:
        con.execute(
            "UPDATE " + table + " SET data = ? WHERE " + pk_col + " = ?",
            (bad_json, pk_val),
        )
        con.commit()
    finally:
        con.close()

    result = load_cache(db_path, current_version_key())
    assert result is None, f"Expected None for case '{label}' but got {result!r}"


# CacheView type is exported (import smoke)


def test_cache_view_is_exported() -> None:
    """CacheView must be importable from parse_cache (it's part of the public API)."""
    assert CacheView is not None


def test_warm_build_skips_unchanged_reference_sources_and_invalidates_same_size_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "docs/b.md": "# B\n",
            "src/x.py": "# Doc: docs/a.md\n",
            "src/y.py": "value = 1\n",
        },
    )
    cfg = Config(roots=["docs"], reference_include=["**/*.py"], reference_exclude=[])
    db_path = tmp_path / "idx.db"
    scanned: list[str] = []
    real_scan = references.scan_reference_source

    def counting_scan(root: Path, rel: str) -> list[ReferenceMention]:
        scanned.append(rel)
        return real_scan(root, rel)

    monkeypatch.setattr(references, "scan_reference_source", counting_scan)

    build_index(repo, cfg, db_path, BuildOptions(semantic=False, cache=True))
    assert sorted(scanned) == ["src/x.py", "src/y.py"]

    scanned.clear()
    warm = build_index(repo, cfg, db_path, BuildOptions(semantic=False, cache=True))
    assert scanned == []
    assert any(e.src == "src/x.py" and e.dst == "docs/a.md" for e in warm.graph.edges)

    src_x = repo / "src/x.py"
    orig_mtime = src_x.stat().st_mtime
    src_x.write_text("# Doc: docs/b.md\n", encoding="utf-8")
    os.utime(src_x, (orig_mtime, orig_mtime))

    scanned.clear()
    updated = build_index(repo, cfg, db_path, BuildOptions(semantic=False, cache=True))
    assert scanned == ["src/x.py"]
    assert any(e.src == "src/x.py" and e.dst == "docs/b.md" for e in updated.graph.edges)
    assert not any(e.src == "src/x.py" and e.dst == "docs/a.md" for e in updated.graph.edges)


def test_warm_unchanged_build_performs_zero_sqlite_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs = {"docs/a.md": "# A\n\n## Agent Index\n- **Status:** active\n", "docs/b.md": "# B\n"}
    repo, db = make_git_repo(tmp_path, docs), tmp_path / "idx.db"
    cfg = Config(roots=["docs"], reference_include=[], reference_exclude=[])
    opts, real_connect = BuildOptions(semantic=False, cache=True), sqlite3.connect
    writes: list[str] = []
    dml = ("INSERT", "UPDATE", "DELETE", "CREATE", "DROP")

    def tracing_connect(
        database: str | Path,
        timeout: float = 5.0,
        *,
        check_same_thread: bool = True,
        uri: bool = False,
        factory: type[sqlite3.Connection] = sqlite3.Connection,
    ) -> sqlite3.Connection:
        con = real_connect(
            database, timeout=timeout, check_same_thread=check_same_thread, uri=uri, factory=factory
        )
        con.set_trace_callback(
            lambda sql: writes.append(sql) if sql.lstrip().upper().startswith(dml) else None
        )
        return con

    monkeypatch.setattr(sqlite3, "connect", tracing_connect)
    build_index(repo, cfg, db, opts).close()
    assert writes
    writes.clear()
    warm = build_index(repo, cfg, db, opts)
    assert writes == []
    assert [p for p, _ in warm.backend.search("A", ["active"], 5)] == ["docs/a.md"]
    warm.close()
    no_conv = Config(roots=["docs"], convention="none", reference_include=[], reference_exclude=[])
    flipped = build_index(repo, no_conv, db, opts)
    assert any("DELETE FROM docs" in s for s in writes)
    assert not flipped.backend.search("A", ["active"], 5)
    flipped.close()
    git_run(repo, "rm", "docs/b.md")
    writes.clear()
    after_del = build_index(repo, cfg, db, opts)
    assert any("DELETE FROM docs" in s for s in writes)
    assert not after_del.backend.search("B", None, 5)
    after_del.close()
    writes.clear()
    build_index(repo, cfg, db, opts).close()
    assert writes == []
