from __future__ import annotations

import importlib
import sqlite3
from typing import TYPE_CHECKING, Protocol, TypeGuard, cast, override

from agent_practice_docs.core import search_budget

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from os import PathLike
    from types import ModuleType


def stdlib_can_load_extensions() -> bool:
    return hasattr(sqlite3.Connection, "load_extension")


def loadable_sqlite_module() -> ModuleType:
    if stdlib_can_load_extensions():
        return sqlite3
    return importlib.import_module("pysqlite3.dbapi2")


def loadable_connection_type() -> type[sqlite3.Connection]:
    module = loadable_sqlite_module()
    if module is sqlite3:
        return sqlite3.Connection
    value = getattr(module, "Connection", None)
    if isinstance(value, type) and callable(getattr(value, "load_extension", None)):
        return cast("type[sqlite3.Connection]", value)
    raise RuntimeError("pysqlite3.dbapi2 cannot load SQLite extensions")


def _sqlite_error(name: str) -> type[Exception]:
    value = getattr(loadable_sqlite_module(), name, None)
    if isinstance(value, type) and issubclass(value, Exception):
        return value
    raise RuntimeError(f"SQLite module does not provide {name}")


LOADABLE_SQLITE_ERROR = _sqlite_error("Error")
LOADABLE_DATABASE_ERROR = _sqlite_error("DatabaseError")
LOADABLE_OPERATIONAL_ERROR = _sqlite_error("OperationalError")
LOADABLE_INTEGRITY_ERROR = _sqlite_error("IntegrityError")


def is_sqlite_connection(connection: object) -> TypeGuard[sqlite3.Connection]:
    if isinstance(connection, sqlite3.Connection):
        return True
    try:
        module = importlib.import_module("pysqlite3.dbapi2")
    except ImportError:
        return False
    connection_type = getattr(module, "Connection", None)
    return isinstance(connection_type, type) and isinstance(connection, connection_type)


def connect_sqlite(
    database: str | PathLike[str],
    *,
    timeout: float = 5.0,
    check_same_thread: bool = True,
    uri: bool = False,
    factory: type[sqlite3.Connection] | None = None,
) -> sqlite3.Connection:
    module = loadable_sqlite_module()
    connect = getattr(module, "connect", None)
    if not callable(connect):
        raise RuntimeError("SQLite module does not provide connect()")
    kwargs: dict[str, object] = {
        "timeout": timeout,
        "check_same_thread": check_same_thread,
        "uri": uri,
    }
    if factory is not None:
        kwargs["factory"] = factory
    opened: object = connect(database, **kwargs)
    if is_sqlite_connection(opened):
        return opened
    raise TypeError("loadable SQLite connect did not return a connection")


class PositionalBindings(Protocol):
    def __len__(self) -> int: ...

    def __getitem__(self, index: int, /) -> object: ...


type Bindings = PositionalBindings | Mapping[str, object]


class BudgetedConnection(loadable_connection_type()):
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
        connection = connect_sqlite(
            database,
            timeout=search_budget.remaining_timeout(timeout),
            check_same_thread=check_same_thread,
            uri=uri,
            factory=cls,
        )
        if not isinstance(connection, cls):
            raise TypeError("SQLite connect factory did not return a BudgetedConnection")
        if search_budget.current_budget() is not None:
            connection._restore_timeout_ms = int(timeout * 1000)
        return connection

    def _prepare_timeout(self) -> None:
        budget = search_budget.current_budget()
        if budget is None:
            if self._restore_timeout_ms is not None:
                super().execute(f"PRAGMA busy_timeout={self._restore_timeout_ms}")
                self._restore_timeout_ms = None
            return
        if self._restore_timeout_ms is None:
            row = super().execute("PRAGMA busy_timeout").fetchone()
            value: object = row[0] if row is not None else None
            if not isinstance(value, int):
                raise RuntimeError("SQLite returned an invalid busy timeout")
            self._restore_timeout_ms = value
        timeout_ms = max(0, int(budget.remaining_timeout() * 1000))
        timeout_ms = min(timeout_ms, self._restore_timeout_ms)
        super().execute(f"PRAGMA busy_timeout={timeout_ms}")

    def _run[T](self, operation: Callable[[], T]) -> T:
        try:
            search_budget.check()
            self._prepare_timeout()
            result = operation()
            search_budget.check()
            return result
        except search_budget.SearchDeadlineExceeded:
            super().rollback()
            raise
        except LOADABLE_OPERATIONAL_ERROR as exc:
            code: object = getattr(exc, "sqlite_errorcode", None)
            contention = isinstance(code, int) and code & 0xFF in {
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            }
            if search_budget.current_budget() is not None and contention:
                super().rollback()
                raise search_budget.SearchDeadlineExceeded(
                    "MCP search exhausted its SQLite wait budget"
                ) from exc
            raise

    @override
    def execute(self, sql: str, parameters: Bindings = (), /) -> sqlite3.Cursor:
        return self._run(lambda: super(BudgetedConnection, self).execute(sql, parameters))

    @override
    def executemany(self, sql: str, seq_of_parameters: Iterable[Bindings], /) -> sqlite3.Cursor:
        return self._run(
            lambda: super(BudgetedConnection, self).executemany(sql, seq_of_parameters)
        )

    @override
    def commit(self) -> None:
        self._run(lambda: super(BudgetedConnection, self).commit())


connect = BudgetedConnection.connect
