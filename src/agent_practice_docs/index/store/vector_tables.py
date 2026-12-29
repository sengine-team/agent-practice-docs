"""Create, check and update the chunk and vector tables beside the FTS table."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.index.store.vectors import pack_vector
from agent_practice_docs.semantic.embedding import embed as _embed

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

_CHUNK_META_COLUMNS = (
    "  chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,"
    "  doc_path TEXT NOT NULL,"
    "  heading  TEXT,"
    "  body_hash TEXT NOT NULL"
)


def _chunks_vec_columns() -> str:
    return f"chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{_embed.DIM}] distance_metric=cosine"


def create_tables(con: sqlite3.Connection) -> None:
    con.execute(f"CREATE TABLE IF NOT EXISTS chunk_meta ({_CHUNK_META_COLUMNS})")
    con.execute("CREATE TABLE IF NOT EXISTS vec_meta (  model_id TEXT, revision TEXT, dim INTEGER)")
    con.execute(
        f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0({_chunks_vec_columns()})"
    )
    con.commit()


def drop_tables(con: sqlite3.Connection) -> None:
    """Empty the vector side: drop and recreate the chunk tables, clear ``vec_meta``."""
    con.execute("DROP TABLE IF EXISTS chunk_meta")
    con.execute("DROP TABLE IF EXISTS chunks_vec")
    con.execute("DELETE FROM vec_meta")
    con.execute(f"CREATE TABLE chunk_meta ({_CHUNK_META_COLUMNS})")
    con.execute(f"CREATE VIRTUAL TABLE chunks_vec USING vec0({_chunks_vec_columns()})")
    con.commit()


def purge_orphans(con: sqlite3.Connection, current_paths: set[str]) -> None:
    """Delete chunk_meta/chunks_vec rows for documents no longer in the index.

    Committed on its own: this must run regardless of any embed outcome in
    the vector group loop, since purging a deleted document's chunks needs
    no vectors.
    """
    placeholders = ",".join("?" for _ in current_paths)
    where = f" WHERE doc_path NOT IN ({placeholders})" if current_paths else ""
    paths = list(current_paths)
    orphan_rows = con.execute(f"SELECT chunk_id FROM chunk_meta{where}", paths).fetchall()
    for (cid,) in orphan_rows:
        con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
    con.execute(f"DELETE FROM chunk_meta{where}", paths)
    con.commit()


def replace_group(
    con: sqlite3.Connection,
    group_paths: Sequence[str],
    chunk_metas: Sequence[tuple[str, str | None, str]],
    vecs: Sequence[list[float]],
) -> None:
    """Delete then insert one embedding group's chunk rows.

    Caller holds the connection lock and commits — this must only ever be
    called after the group's embed vectors have already been validated,
    so a delete never runs without its replacement rows in hand.
    """
    for path in group_paths:
        ids = [
            row[0]
            for row in con.execute("SELECT chunk_id FROM chunk_meta WHERE doc_path=?", (path,))
        ]
        for cid in ids:
            con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
        con.execute("DELETE FROM chunk_meta WHERE doc_path=?", (path,))
    for (doc_path, heading, body_hash), vec in zip(chunk_metas, vecs, strict=True):
        cur = con.execute(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
            (doc_path, heading, body_hash),
        )
        con.execute(
            "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?,?)",
            (cur.lastrowid, pack_vector(vec)),
        )


def write_vec_meta(con: sqlite3.Connection) -> None:
    """Upsert the single vec_meta row naming the current model. Caller commits."""
    con.execute("DELETE FROM vec_meta")
    con.execute(
        "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
        (_embed.MODEL_ID, _embed.model_revision(), _embed.DIM),
    )


def needs_rebuild(con: sqlite3.Connection) -> bool:
    """Return True if vec tables need rebuilding (model/revision mismatch)."""
    if not _embed.is_available():
        return False
    current: tuple[str, str, int] | None = con.execute(
        "SELECT model_id, revision, dim FROM vec_meta LIMIT 1"
    ).fetchone()
    if not current:
        return True
    stored_model, stored_rev, stored_dim = current
    if (stored_model, stored_rev, stored_dim) != (
        _embed.MODEL_ID,
        _embed.model_revision(),
        _embed.DIM,
    ):
        logger.info(
            "embed: vec_meta mismatch (stored=%s/%s, current=%s/%s) — rebuilding",
            stored_model,
            stored_rev,
            _embed.MODEL_ID,
            _embed.model_revision(),
        )
        return True
    return False
