from __future__ import annotations

import threading
import time
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core import search_budget
from agent_practice_docs.core.search_budget import (
    SearchBudget,
    SearchDeadlineExceeded,
    use_search_budget,
)
from agent_practice_docs.core.sqlite_budget import (
    LOADABLE_OPERATIONAL_ERROR,
    connect,
    connect_sqlite,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_search_budget_caps_ddl_on_a_locked_database(tmp_path: Path) -> None:
    path = tmp_path / "index.db"
    with closing(connect_sqlite(path)) as owner:
        owner.execute("CREATE TABLE original(value)")
        owner.execute("BEGIN EXCLUSIVE")
        connection = connect(str(path), timeout=2.0)
        try:
            started = time.monotonic()
            with (
                use_search_budget(SearchBudget(started + 0.03, threading.Event())),
                pytest.raises(SearchDeadlineExceeded),
            ):
                connection.execute("CREATE TABLE replacement(value)")
            assert time.monotonic() - started < 1.0
        finally:
            connection.close()
            owner.rollback()


def test_search_budget_caps_executemany_on_an_existing_connection(tmp_path: Path) -> None:
    path = tmp_path / "index.db"
    connection = connect(str(path), timeout=0.2)
    connection.execute("CREATE TABLE entries(value)")
    connection.commit()
    try:
        with closing(connect_sqlite(path)) as owner:
            owner.execute("BEGIN IMMEDIATE")
            try:
                with (
                    use_search_budget(SearchBudget(time.monotonic() + 0.03, threading.Event())),
                    pytest.raises(SearchDeadlineExceeded),
                ):
                    connection.executemany("INSERT INTO entries VALUES (?)", [(1,), (2,)])
            finally:
                owner.rollback()
        assert list(connection.execute("SELECT * FROM entries")) == []
    finally:
        connection.close()


def test_search_budget_rolls_back_an_expired_replacement_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = connect(str(tmp_path / "index.db"))
    connection.execute("CREATE TABLE entries(value)")
    connection.commit()
    now = 100.0
    monkeypatch.setattr(search_budget.time, "monotonic", lambda: now)
    try:
        with use_search_budget(SearchBudget(100.03, threading.Event())):
            connection.execute("INSERT INTO entries VALUES (1)")
            now = 100.04
            with pytest.raises(SearchDeadlineExceeded):
                connection.commit()
        assert not connection.in_transaction
        assert list(connection.execute("SELECT * FROM entries")) == []
    finally:
        connection.close()


@pytest.mark.parametrize("created_under_budget", [False, True])
def test_search_budget_restores_the_existing_unbudgeted_wait(
    tmp_path: Path, created_under_budget: bool
) -> None:
    path = tmp_path / "index.db"
    if created_under_budget:
        with use_search_budget(SearchBudget(time.monotonic() + 1.0, threading.Event())):
            connection = connect(str(path), timeout=0.2)
    else:
        connection = connect(str(path), timeout=0.2)
    connection.execute("CREATE TABLE entries(value)")
    connection.commit()
    try:
        with use_search_budget(SearchBudget(time.monotonic() + 0.03, threading.Event())):
            assert list(connection.execute("SELECT * FROM entries")) == []
        with closing(connect_sqlite(path, check_same_thread=False)) as owner:
            owner.execute("BEGIN EXCLUSIVE")
            timer = threading.Timer(0.08, owner.rollback)
            timer.start()
            try:
                assert list(connection.execute("SELECT * FROM entries")) == []
            finally:
                timer.cancel()
                timer.join()
                owner.rollback()
    finally:
        connection.close()


def test_search_budget_caps_commit_and_retains_the_previous_rows(tmp_path: Path) -> None:
    path = tmp_path / "index.db"
    connection = connect(str(path), timeout=0.2)
    connection.execute("CREATE TABLE entries(value)")
    connection.commit()
    try:
        with closing(connect_sqlite(path)) as owner:
            owner.execute("BEGIN")
            assert list(owner.execute("SELECT * FROM entries")) == []
            connection.execute("INSERT INTO entries VALUES (1)")
            try:
                with (
                    use_search_budget(SearchBudget(time.monotonic() + 0.03, threading.Event())),
                    pytest.raises(SearchDeadlineExceeded),
                ):
                    connection.commit()
            finally:
                owner.rollback()
        assert not connection.in_transaction
        assert list(connection.execute("SELECT * FROM entries")) == []
    finally:
        connection.close()


def test_search_budget_preserves_non_contention_sql_errors(tmp_path: Path) -> None:
    connection = connect(str(tmp_path / "index.db"))
    try:
        with (
            use_search_budget(SearchBudget(time.monotonic() + 1.0, threading.Event())),
            pytest.raises(LOADABLE_OPERATIONAL_ERROR, match="no such table"),
        ):
            connection.execute("SELECT * FROM absent_table")
    finally:
        connection.close()


def test_search_budget_caps_fts_constructor_ddl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.index.store import backend

    path = tmp_path / "index.db"
    monkeypatch.setattr(backend, "SQLITE_BUSY_TIMEOUT_MS", 150)
    with closing(connect_sqlite(path)) as owner:
        owner.execute("CREATE TABLE entries(value)")
        owner.execute("BEGIN EXCLUSIVE")
        try:
            with (
                use_search_budget(SearchBudget(time.monotonic() + 0.03, threading.Event())),
                pytest.raises(SearchDeadlineExceeded),
            ):
                backend.SqliteFtsBackend(path)
        finally:
            owner.rollback()


def test_search_budget_does_not_hide_a_timed_out_health_read_as_empty(tmp_path: Path) -> None:
    from agent_practice_docs.index.store.db_health import read_semantic_index_health

    path = tmp_path / "index.db"
    with closing(connect_sqlite(path)) as owner:
        owner.execute("CREATE TABLE entries(value)")
        owner.execute("BEGIN EXCLUSIVE")
        try:
            with (
                use_search_budget(SearchBudget(time.monotonic() + 0.03, threading.Event())),
                pytest.raises(SearchDeadlineExceeded),
            ):
                read_semantic_index_health(path)
        finally:
            owner.rollback()
