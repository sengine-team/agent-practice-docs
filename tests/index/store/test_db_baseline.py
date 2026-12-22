from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any

import pytest

from agent_practice_docs.index.store.db_baseline import read_db_baseline

if TYPE_CHECKING:
    from pathlib import Path


def _docs_db(path: Path, rows: list[str]) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE docs(path TEXT, status TEXT, title TEXT, terms TEXT, body TEXT)")
        con.executemany(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?, '', '', '', '')",
            [(row,) for row in rows],
        )
        con.commit()
    finally:
        con.close()


def test_read_db_baseline_uses_read_only_uri_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/b.md", "docs/a.md"])
    calls: list[tuple[str, dict[str, Any]]] = []
    real_connect = sqlite3.connect

    def recording_connect(database: str, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        calls.append((database, dict(kwargs)))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(
        "agent_practice_docs.index.store.db_baseline.sqlite3.connect", recording_connect
    )

    baseline = read_db_baseline(db_path)

    assert baseline.available is True
    assert baseline.doc_paths == ("docs/a.md", "docs/b.md")
    assert baseline.db_identity is not None
    assert calls
    database, kwargs = calls[0]
    assert database.startswith("file:")
    assert "mode=ro" in database
    assert kwargs["uri"] is True


def test_read_db_baseline_does_not_instantiate_backends_or_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/a.md"])

    def forbidden_call(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("read_db_baseline must not build or mutate the index")

    monkeypatch.setattr("agent_practice_docs.index.store.backend.SqliteFtsBackend", forbidden_call)
    monkeypatch.setattr("agent_practice_docs.index.indexer.build_index", forbidden_call)

    baseline = read_db_baseline(db_path)

    assert baseline.available is True
    assert baseline.doc_paths == ("docs/a.md",)


@pytest.mark.parametrize("setup", ["missing_db", "missing_docs_table", "empty_docs_table"])
def test_read_db_baseline_reports_unavailable_for_missing_or_empty_inputs(
    tmp_path: Path, setup: str
) -> None:
    db_path = tmp_path / "index.db"
    if setup == "missing_docs_table":
        con = sqlite3.connect(db_path)
        con.execute("CREATE TABLE other(path TEXT)")
        con.commit()
        con.close()
    elif setup == "empty_docs_table":
        _docs_db(db_path, [])

    baseline = read_db_baseline(db_path)

    assert baseline.available is False
    assert baseline.doc_paths == ()
    assert baseline.db_identity is None
    assert baseline.reason is not None


def test_read_db_baseline_reports_unavailable_for_corrupt_db(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    db_path.write_bytes(b"not sqlite")

    baseline = read_db_baseline(db_path)

    assert baseline.available is False
    assert baseline.doc_paths == ()
    assert baseline.reason == "corrupt_db"


def test_read_db_baseline_missing_db_does_not_create_file(tmp_path: Path) -> None:
    db_path = tmp_path / "missing.db"

    baseline = read_db_baseline(db_path)

    assert baseline.available is False
    assert baseline.reason == "missing_db"
    assert not db_path.exists()


def test_read_db_baseline_identity_is_stable_and_changes_with_db_content(tmp_path: Path) -> None:
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/a.md"])

    first = read_db_baseline(db_path)
    second = read_db_baseline(db_path)
    assert first.db_identity == second.db_identity

    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?, '', '', '', '')",
            ("docs/b.md",),
        )
        con.commit()
    finally:
        con.close()

    changed = read_db_baseline(db_path)
    assert changed.db_identity != first.db_identity
    assert changed.doc_paths == ("docs/a.md", "docs/b.md")


def test_read_db_baseline_identity_changes_when_visible_row_content_changes_in_wal(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index.db"
    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE docs(path TEXT, status TEXT, title TEXT, terms TEXT, body TEXT)")
        con.execute(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?, ?, ?, ?, ?)",
            ("docs/a.md", "active", "A", "alpha", "# A\n"),
        )
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()

    first = read_db_baseline(db_path)
    main_db_before = db_path.read_bytes()
    writer = sqlite3.connect(db_path)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute(
            "UPDATE docs SET status=?, title=?, terms=?, body=? WHERE path=?",
            ("retired", "A retired", "omega", "# Changed\n", "docs/a.md"),
        )
        writer.commit()
        assert db_path.read_bytes() == main_db_before

        changed = read_db_baseline(db_path)
    finally:
        writer.close()

    assert changed.doc_paths == ("docs/a.md",)
    assert changed.db_identity != first.db_identity
