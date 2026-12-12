"""The loadable SQLite selector stays on stdlib until that build cannot load extensions."""

from __future__ import annotations

import sqlite3

import pytest

from agent_practice_docs.core import sqlite_budget
from agent_practice_docs.core.sqlite_budget import (
    connect,
    connect_sqlite,
    is_sqlite_connection,
    loadable_sqlite_module,
    stdlib_can_load_extensions,
)
from agent_practice_docs.index.store.vectors import load_sqlite_vec


def _assert_vec_and_fts(connection: sqlite3.Connection) -> None:
    load_sqlite_vec(connection)
    connection.execute("CREATE VIRTUAL TABLE sample USING fts5(body)")
    row = connection.execute("SELECT vec_version()").fetchone()
    assert row is not None
    assert isinstance(row[0], str)
    assert row[0].startswith("v")


def test_stdlib_connection_loads_sqlite_vec_when_the_interpreter_can() -> None:
    if not stdlib_can_load_extensions():
        pytest.skip("this interpreter's stdlib sqlite cannot load extensions")
    assert loadable_sqlite_module() is sqlite3
    connection = connect_sqlite(":memory:")
    try:
        assert isinstance(connection, sqlite3.Connection)
        _assert_vec_and_fts(connection)
    finally:
        connection.close()
    budgeted = connect(":memory:")
    try:
        assert isinstance(budgeted, sqlite3.Connection)
        _assert_vec_and_fts(budgeted)
    finally:
        budgeted.close()


def test_bundled_sqlite_loads_vec_when_stdlib_cannot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sqlite_budget, "stdlib_can_load_extensions", lambda: False)
    module = loadable_sqlite_module()
    assert module.__name__ == "pysqlite3.dbapi2"
    opened: object = connect_sqlite(":memory:")
    try:
        assert not isinstance(opened, sqlite3.Connection)
        assert is_sqlite_connection(opened)
        _assert_vec_and_fts(opened)
    finally:
        if is_sqlite_connection(opened):
            opened.close()
