from __future__ import annotations

import sqlite3
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, override

from agent_practice_docs.core.sqlite_budget import (
    LOADABLE_OPERATIONAL_ERROR,
)
from agent_practice_docs.core.sqlite_budget import (
    connect as budgeted_sqlite_connect,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from agent_practice_docs.core.model import Node

SQLITE_BUSY_TIMEOUT_MS = 30_000


@dataclass(frozen=True)
class RetrievalReport:
    """Per-query retrieval provenance for the public search envelope.

    ``backend`` is ``"hybrid"`` only when the vector path actually contributed to the fused
    ranking; every other outcome — including a hybrid-configured backend that silently fell
    back to BM25 — reports ``"lexical"`` with ``degraded=True`` and a concrete
    ``degraded_reason``. An intentional lexical backend is healthy, so it reports
    ``degraded=False`` and no reason. This report is returned fresh from each backend's own
    search call, so it stays correct even when concurrent searches on other repositories run at
    the same time (contrast the process-global ``embed.last_serving_fallback()``, which is not
    safe to read that way).
    """

    backend: Literal["hybrid", "lexical"]
    degraded: bool
    degraded_reason: str | None = None

    def __post_init__(self) -> None:
        if self.degraded:
            if self.degraded_reason is None or not self.degraded_reason.strip():
                raise ValueError("degraded retrieval reports require a concrete degraded_reason")
        elif self.degraded_reason is not None:
            raise ValueError("healthy retrieval reports must not carry a degraded_reason")


def fts_query(raw: str) -> str:
    """Convert a raw user query into a safe FTS5 MATCH expression.

    Tokenizes on whitespace, double-quotes each term (escaping internal
    double-quotes as ""), and joins with " OR ".  This safely handles
    hyphenated terms like "multi-pass" which FTS5 would otherwise interpret
    as column references.
    """
    terms = [t for t in raw.split() if t]
    if not terms:
        return '""'
    quoted = ['"' + t.replace('"', '""') + '"' for t in terms]
    return " OR ".join(quoted)


FTS_DOCS_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS docs "
    "USING fts5(path UNINDEXED, status UNINDEXED, title, terms, body)"
)


def bm25_statement(query: str, statuses: list[str] | None, limit: int) -> tuple[str, list[object]]:
    """Return the BM25 SELECT over ``docs`` and its parameters for a raw user query."""
    sql = "SELECT path, bm25(docs, 0.0, 0.0, 10.0, 5.0, 1.0) AS rank FROM docs WHERE docs MATCH ?"
    params: list[object] = [fts_query(query)]
    if statuses:
        placeholders = ",".join("?" for _ in statuses)
        sql += f" AND status IN ({placeholders})"
        params.extend(statuses)
    sql += " ORDER BY rank LIMIT ?"
    params.append(limit)
    return sql, params


FTS_INSERT_SQL = "INSERT INTO docs(path, status, title, terms, body) VALUES (?,?,?,?,?)"


def fts_rows(
    nodes: Sequence[Node], bodies: Mapping[str, str]
) -> list[tuple[str, str, str, str, str]]:
    """Return the ``docs`` rows (path, status, title, terms, body) for ``nodes``."""
    return [
        (
            n.path,
            n.status.value if n.status else "",
            n.title or "",
            " ".join(n.search_terms),
            bodies.get(n.path, ""),
        )
        for n in nodes
    ]


def ensure_fts_table(con: sqlite3.Connection) -> None:
    """Create the ``docs`` FTS5 table only when it is missing from the database."""
    if (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'docs' LIMIT 1"
        ).fetchone()
        is None
    ):
        con.execute(FTS_DOCS_DDL)


def _fts_metadata_matches(con: sqlite3.Connection, nodes: Sequence[Node]) -> bool:
    expected = [
        (n.path, n.status.value if n.status else "", " ".join(n.search_terms)) for n in nodes
    ]
    existing = con.execute("SELECT path, status, terms FROM docs").fetchall()
    return existing == expected


def refresh_fts_docs(
    con: sqlite3.Connection,
    nodes: Sequence[Node],
    bodies: Mapping[str, str],
    *,
    docs_unchanged: bool = False,
) -> None:
    """Replace ``docs`` rows, skipping the rewrite when documents and metadata are unchanged."""
    if docs_unchanged and _fts_metadata_matches(con, nodes):
        return
    con.execute("DELETE FROM docs")
    con.executemany(FTS_INSERT_SQL, fts_rows(nodes, bodies))
    con.commit()


def fts5_available() -> bool:
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        con.close()


class IndexBackend(Protocol):
    def index(self, nodes: list[Node], bodies: dict[str, str]) -> None: ...
    def search(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> list[tuple[str, float]]: ...
    def search_with_report(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> tuple[list[tuple[str, float]], RetrievalReport]: ...


class ReportedSearch(ABC):
    """Shared search entry points: take the backend lock, then run ``_search_locked``."""

    _lock: threading.RLock

    @abstractmethod
    def _search_locked(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> tuple[list[tuple[str, float]], RetrievalReport]: ...

    def search(self, query: str, statuses: list[str] | None, limit: int) -> list[tuple[str, float]]:
        rows, _report = self.search_with_report(query, statuses, limit)
        return rows

    def search_with_report(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> tuple[list[tuple[str, float]], RetrievalReport]:
        with self._lock:
            return self._search_locked(query, statuses, limit)


class SqliteFtsBackend(ReportedSearch):
    def __init__(self, db_path: Path | str) -> None:
        self._lock = threading.RLock()
        self.con = budgeted_sqlite_connect(
            str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000, check_same_thread=False
        )
        try:
            ensure_fts_table(self.con)
        except BaseException:
            self.con.close()
            raise

    def close(self) -> None:
        with self._lock:
            self.con.close()

    def index(
        self, nodes: list[Node], bodies: dict[str, str], *, docs_unchanged: bool = False
    ) -> None:
        with self._lock:
            refresh_fts_docs(self.con, nodes, bodies, docs_unchanged=docs_unchanged)

    @override
    def _search_locked(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> tuple[list[tuple[str, float]], RetrievalReport]:
        sql, params = bm25_statement(query, statuses, limit)
        try:
            rows = [(row[0], -row[1]) for row in self.con.execute(sql, params)]
        except LOADABLE_OPERATIONAL_ERROR:
            rows = []
        return rows, RetrievalReport("lexical", degraded=False)
