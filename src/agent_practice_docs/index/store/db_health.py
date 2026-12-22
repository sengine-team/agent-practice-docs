from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.sqlite_budget import (
    LOADABLE_SQLITE_ERROR,
)
from agent_practice_docs.core.sqlite_budget import (
    connect as budgeted_sqlite_connect,
)
from agent_practice_docs.semantic.embedding import embed

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path


@dataclass(frozen=True)
class SemanticHealth:
    embeddings_available: bool
    vector_count: int
    model_id: str | None
    revision: str | None


_UNAVAILABLE = SemanticHealth(False, 0, None, None)


def read_semantic_index_health(db_path: Path) -> SemanticHealth:
    """Read on-disk semantic-index state from the regular vec_meta/chunk_meta tables.

    No sqlite_vec extension and no torch import: vec_meta and chunk_meta are plain
    tables. Any error (missing file, missing tables, corruption) degrades to
    unavailable rather than raising into the status path.
    """
    if not db_path.exists():
        return _UNAVAILABLE
    con: sqlite3.Connection | None = None
    try:
        con = budgeted_sqlite_connect(f"{db_path.absolute().as_uri()}?mode=ro", uri=True)
        meta = con.execute("SELECT model_id, revision FROM vec_meta LIMIT 1").fetchone()
        count_row = con.execute("SELECT COUNT(*) FROM chunk_meta").fetchone()
        vector_count = int(count_row[0]) if count_row else 0
        if meta is None or vector_count == 0:
            return _UNAVAILABLE
        model_id, revision = meta[0], meta[1]
        available = model_id == embed.MODEL_ID
        return SemanticHealth(available, vector_count, model_id, revision)
    except LOADABLE_SQLITE_ERROR:
        return _UNAVAILABLE
    finally:
        if con is not None:
            con.close()
