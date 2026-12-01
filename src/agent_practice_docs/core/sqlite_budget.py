from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Protocol, override

from agent_practice_docs.core import search_budget

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping


class PositionalBindings(Protocol):
    def __len__(self) -> int: ...

    def __getitem__(self, index: int, /) -> object: ...


type Bindings = PositionalBindings | Mapping[str, object]


class BudgetedConnection(sqlite3.Connection):
    """Respect the active MCP budget without changing later unbudgeted calls."""

    _restore_timeout_ms: int | None = None

    @classmethod
    def connect(
        cls,
        database: str,
        *,
        timeout: float = 5.0,
        check_same_thread: bool = True,
        uri: bool = False,
    ) -> BudgetedConnection:
        """Open a search-index connection under the current request's budget."""
        connection = sqlite3.connect(
            database,
            timeout=search_budget.remaining_timeout(timeout),
            check_same_thread=check_same_thread,
            uri=uri,
            factory=cls,
        )
        if search_budget.current_budget() is not None:
            connection._restore_timeout_ms = int(timeout * 1000)
        return connection

    def _prepare_timeout(self) -> None:
        budget = search_budget.current_budget()
        if budget is None:
            if self._restore_timeout_ms is not None:
                sqlite3.Connection.execute(self, f"PRAGMA busy_timeout={self._restore_timeout_ms}")
                self._restore_timeout_ms = None
            return
        if self._restore_timeout_ms is None:
            row = sqlite3.Connection.execute(self, "PRAGMA busy_timeout").fetchone()
            value: object = row[0] if row is not None else None
            if not isinstance(value, int):
                raise RuntimeError("SQLite returned an invalid busy timeout")
            self._restore_timeout_ms = value
        timeout_ms = max(0, int(budget.remaining_timeout() * 1000))
        timeout_ms = min(timeout_ms, self._restore_timeout_ms)
        sqlite3.Connection.execute(self, f"PRAGMA busy_timeout={timeout_ms}")

    def _run[T](self, operation: Callable[[], T]) -> T:
        try:
            search_budget.check()
            self._prepare_timeout()
            result = operation()
            search_budget.check()
            return result
        except search_budget.SearchDeadlineExceeded:
            sqlite3.Connection.rollback(self)
            raise
        except sqlite3.OperationalError as exc:
            code: object = getattr(exc, "sqlite_errorcode", None)
            contention = isinstance(code, int) and code & 0xFF in {
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            }
            if search_budget.current_budget() is not None and contention:
                sqlite3.Connection.rollback(self)
                raise search_budget.SearchDeadlineExceeded(
                    "MCP search exhausted its SQLite wait budget"
                ) from exc
            raise

    @override
    def execute(self, sql: str, parameters: Bindings = (), /) -> sqlite3.Cursor:
        return self._run(lambda: sqlite3.Connection.execute(self, sql, parameters))

    @override
    def executemany(self, sql: str, seq_of_parameters: Iterable[Bindings], /) -> sqlite3.Cursor:
        return self._run(lambda: sqlite3.Connection.executemany(self, sql, seq_of_parameters))

    @override
    def commit(self) -> None:
        self._run(lambda: sqlite3.Connection.commit(self))


connect = BudgetedConnection.connect
