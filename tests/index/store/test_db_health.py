from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.db_health import SemanticHealth, read_semantic_index_health
from agent_practice_docs.semantic.embedding import embed

if TYPE_CHECKING:
    from pathlib import Path


def _make_db(path: Path, *, model_id: str | None, chunk_rows: int) -> None:
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE IF NOT EXISTS vec_meta (model_id TEXT, revision TEXT, dim INTEGER)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS chunk_meta ("
        " chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_path TEXT NOT NULL,"
        " heading TEXT, body_hash TEXT NOT NULL)"
    )
    if model_id is not None:
        con.execute(
            "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
            (model_id, "rev123", 1024),
        )
    for i in range(chunk_rows):
        con.execute(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
            (f"d{i}.md", None, "h"),
        )
    con.commit()
    con.close()


def test_vectored_db_reports_available(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    _make_db(db, model_id=embed.MODEL_ID, chunk_rows=283)
    health = read_semantic_index_health(db)
    assert health == SemanticHealth(True, 283, embed.MODEL_ID, "rev123")


def test_lexical_only_db_reports_unavailable(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE docs(path TEXT)")  # no vec_meta / chunk_meta
    con.commit()
    con.close()
    assert read_semantic_index_health(db) == SemanticHealth(False, 0, None, None)


def test_stale_model_reports_unavailable(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    _make_db(db, model_id="some/old-model", chunk_rows=5)
    assert read_semantic_index_health(db).embeddings_available is False


def test_missing_or_corrupt_db_is_exception_safe(tmp_path: Path) -> None:
    assert read_semantic_index_health(tmp_path / "nope.db") == SemanticHealth(False, 0, None, None)
