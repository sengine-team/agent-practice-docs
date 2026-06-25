from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from docgraph.type_defs import JsonObject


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

        rows = connection.execute("SELECT path FROM docs").fetchall()
        doc_paths = tuple(sorted({row[0] for row in rows if isinstance(row[0], str) and row[0]}))
        if not doc_paths:
            return _unavailable(db_path, "empty_docs_table")

        return DbBaseline(
            available=True,
            db_path=str(db_path),
            db_identity=_file_identity(db_path),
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


def _file_identity(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"
