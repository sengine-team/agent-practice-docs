from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject


@dataclass(frozen=True)
class DbBaseline:
    available: bool
    db_path: str
    db_identity: str | None
    doc_paths: tuple[str, ...]
    reason: str | None = None

    def identity_payload(self) -> JsonObject:
        return {
            "available": self.available,
            "db_identity": self.db_identity,
            "doc_paths": list(self.doc_paths),
            "reason": self.reason,
        }


def read_db_baseline(db_path: Path) -> DbBaseline:
    """Read the persisted docs table without creating or rebuilding an index."""
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(_read_only_uri(db_path), uri=True)
        docs_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='docs' LIMIT 1"
        ).fetchone()
        if docs_table is None:
            return _unavailable(db_path, "missing_docs_table")

        rows = connection.execute(
            "SELECT path, status, title, terms, body FROM docs "
            "ORDER BY path, status, title, terms, body"
        ).fetchall()
        doc_paths = tuple(sorted({row[0] for row in rows if isinstance(row[0], str) and row[0]}))
        if not doc_paths:
            return _unavailable(db_path, "empty_docs_table")

        return DbBaseline(
            available=True,
            db_path=str(db_path),
            db_identity=_rows_identity(rows),
            doc_paths=doc_paths,
            reason=None,
        )
    except sqlite3.OperationalError as exc:
        if "unable to open" in str(exc).lower():
            return _unavailable(db_path, "missing_db")
        return _unavailable(db_path, "corrupt_db")
    except sqlite3.DatabaseError:
        return _unavailable(db_path, "corrupt_db")
    finally:
        if connection is not None:
            connection.close()


def _unavailable(db_path: Path, reason: str) -> DbBaseline:
    return DbBaseline(
        available=False,
        db_path=str(db_path),
        db_identity=None,
        doc_paths=(),
        reason=reason,
    )


def _read_only_uri(db_path: Path) -> str:
    return f"{db_path.resolve().as_uri()}?mode=ro"


def _rows_identity(rows: list[sqlite3.Row] | list[tuple[object, ...]]) -> str:
    digest = hashlib.sha256()
    normalized_rows = [[_stable_cell(cell) for cell in row] for row in rows]
    digest.update(
        json.dumps(
            normalized_rows,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
    )
    return f"sha256:{digest.hexdigest()}"


def _stable_cell(value: object) -> object:
    if isinstance(value, bytes):
        return {"bytes": value.hex()}
    if value is None or isinstance(value, str | int | float):
        return value
    return str(value)
