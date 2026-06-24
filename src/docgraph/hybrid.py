"""HybridBackend: BM25 (FTS5) + dense vector (bge-m3) with normalized-weighted fusion.

Falls back to pure BM25 when semantic embeddings are unavailable.

Schema (all in same SQLite file as FTS5):
  docs            — FTS5 virtual table (path, status, title, terms, body)
  chunk_meta      — (chunk_id INTEGER PK AUTOINCREMENT, doc_path TEXT, heading TEXT, body_hash TEXT)
  chunks_vec      — vec0 virtual table (chunk_id INTEGER PK, embedding FLOAT[1024] distance_metric=cosine)
  vec_meta        — (model_id TEXT, revision TEXT, dim INTEGER) — single row
"""

from __future__ import annotations

import hashlib
import importlib
import logging
import sqlite3
import struct
import threading
from pathlib import Path
from typing import Protocol, cast

from docgraph import embed as _embed
from docgraph.backend import SQLITE_BUSY_TIMEOUT_MS, fts_query
from docgraph.chunk import chunk_doc
from docgraph.model import Node

logger = logging.getLogger(__name__)

_ALPHA = 0.5  # BM25 weight in fusion (1-α = vec weight)
_EPS = 1e-9


class _MissingSemanticDaemonError(Exception):
    pass


class _SqliteVecModule(Protocol):
    def load(self, connection: sqlite3.Connection) -> None: ...


def _load_sqlite_vec() -> _SqliteVecModule:
    module = importlib.import_module("sqlite_vec")
    load = getattr(module, "load", None)
    if not callable(load):
        raise TypeError("sqlite_vec module does not expose load(connection)")
    return cast(_SqliteVecModule, module)


def _body_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _pack(v: list[float]) -> bytes:
    return struct.pack(f"{len(v)}f", *v)


def _semantic_daemon_error_type() -> type[Exception]:
    error_type = getattr(_embed, "SemanticDaemonError", _MissingSemanticDaemonError)
    if isinstance(error_type, type) and issubclass(error_type, Exception):
        return error_type
    return _MissingSemanticDaemonError


def _daemon_mode_forced() -> bool:
    forced = getattr(_embed, "daemon_mode_forced", None)
    if callable(forced):
        return bool(forced())
    return False


def _embedding_validation_error(
    vecs: list[list[float]] | None, expected_count: int
) -> str | None:
    if vecs is None:
        return f"expected {expected_count} embedding vectors, got none"
    if len(vecs) != expected_count:
        return f"expected {expected_count} embedding vectors, got {len(vecs)}"
    for index, vec in enumerate(vecs):
        if len(vec) != _embed.DIM:
            return f"embedding vector {index} has dimension {len(vec)}, expected {_embed.DIM}"
    return None


class HybridBackend:
    """IndexBackend that combines FTS5 BM25 with sqlite-vec KNN retrieval."""

    def __init__(self, db_path: Path | str, alpha: float = _ALPHA) -> None:
        self.alpha = alpha
        self._lock = threading.RLock()
        self.con = sqlite3.connect(
            str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000, check_same_thread=False
        )
        self.con.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        # Enable sqlite_vec extension
        self.con.enable_load_extension(True)
        _load_sqlite_vec().load(self.con)
        self.con.enable_load_extension(False)

        # FTS5 table (same as SqliteFtsBackend)
        self.con.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS docs "
            "USING fts5(path UNINDEXED, status UNINDEXED, title, terms, body)"
        )
        # Chunk metadata + vec tables
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS chunk_meta ("
            "  chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  doc_path TEXT NOT NULL,"
            "  heading  TEXT,"
            "  body_hash TEXT NOT NULL"
            ")"
        )
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS vec_meta (  model_id TEXT, revision TEXT, dim INTEGER)"
        )
        self.con.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec "
            f"USING vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{_embed.DIM}] distance_metric=cosine)"
        )
        self.con.commit()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _current_vec_meta(self) -> tuple[str, str, int] | None:
        row = self.con.execute("SELECT model_id, revision, dim FROM vec_meta LIMIT 1").fetchone()
        return row if row else None

    def _drop_vec_tables(self) -> None:
        self.con.execute("DROP TABLE IF EXISTS chunk_meta")
        self.con.execute("DROP TABLE IF EXISTS chunks_vec")
        self.con.execute("DELETE FROM vec_meta")
        # Recreate
        self.con.execute(
            "CREATE TABLE chunk_meta ("
            "  chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  doc_path TEXT NOT NULL,"
            "  heading  TEXT,"
            "  body_hash TEXT NOT NULL"
            ")"
        )
        self.con.execute(
            f"CREATE VIRTUAL TABLE chunks_vec "
            f"USING vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{_embed.DIM}] distance_metric=cosine)"
        )
        self.con.commit()

    def _needs_rebuild_vec(self) -> bool:
        """Return True if vec tables need rebuilding (model/revision mismatch)."""
        if not _embed.is_available():
            return False
        current = self._current_vec_meta()
        if current is None:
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

    # ------------------------------------------------------------------
    # IndexBackend implementation
    # ------------------------------------------------------------------

    def index(self, nodes: list[Node], bodies: dict[str, str]) -> None:
        with self._lock:
            self._index_locked(nodes, bodies)

    def _index_locked(self, nodes: list[Node], bodies: dict[str, str]) -> None:
        fts_rows = [
            (
                n.path,
                n.status.value if n.status else "",
                n.title or "",
                " ".join(n.search_terms),
                bodies.get(n.path, ""),
            )
            for n in nodes
        ]

        rebuild_all = False
        changed_docs: set[str] = set()
        current_paths = {n.path for n in nodes}
        texts_to_embed: list[str] = []
        chunk_metas: list[tuple[str, str | None, str]] = []

        vector_available = _embed.is_available()

        # Gather changed chunks using read-only queries, then embed before opening
        # write transactions. This keeps cross-process SQLite locks short.
        if vector_available:
            rebuild_all = self._needs_rebuild_vec()
            if rebuild_all:
                for n in nodes:
                    body = bodies.get(n.path, "")
                    for heading, text in chunk_doc(body):
                        texts_to_embed.append(text)
                        chunk_metas.append((n.path, heading, _body_hash(text)))
            else:
                all_doc_sections: dict[str, list[tuple[str | None, str]]] = {}
                for n in nodes:
                    body = bodies.get(n.path, "")
                    sections = chunk_doc(body)
                    all_doc_sections[n.path] = sections

                    stored_count: int = self.con.execute(
                        "SELECT COUNT(*) FROM chunk_meta WHERE doc_path=?", (n.path,)
                    ).fetchone()[0]
                    if stored_count != len(sections):
                        changed_docs.add(n.path)
                        continue

                    for heading, text in sections:
                        existing = self.con.execute(
                            "SELECT chunk_id FROM chunk_meta "
                            "WHERE doc_path=? AND heading IS ? AND body_hash=?",
                            (n.path, heading, _body_hash(text)),
                        ).fetchone()
                        if existing is None:
                            changed_docs.add(n.path)

                for path in changed_docs:
                    for heading, text in all_doc_sections[path]:
                        texts_to_embed.append(text)
                        chunk_metas.append((path, heading, _body_hash(text)))

        vecs = _embed.embed_documents(texts_to_embed) if texts_to_embed else None
        if texts_to_embed:
            validation_error = _embedding_validation_error(vecs, len(chunk_metas))
            if validation_error is not None:
                if _daemon_mode_forced():
                    raise _semantic_daemon_error_type()(validation_error)
                logger.warning("hybrid document embedding invalid (%s); skipping vector update", validation_error)
                vector_available = False
                vecs = None

        # 1. FTS5 (always)
        self.con.execute("DELETE FROM docs")
        self.con.executemany(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?,?,?,?,?)", fts_rows
        )

        # 2. Vector index (only when semantic embeddings are available)
        if vector_available:
            if rebuild_all:
                self._drop_vec_tables()
            else:
                for path in changed_docs:
                    ids = [
                        row[0]
                        for row in self.con.execute(
                            "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", (path,)
                        )
                    ]
                    for cid in ids:
                        self.con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
                    self.con.execute("DELETE FROM chunk_meta WHERE doc_path=?", (path,))

                # Purge chunks for docs no longer in the index
                if current_paths:
                    orphan_rows = self.con.execute(
                        "SELECT chunk_id FROM chunk_meta WHERE doc_path NOT IN ({})".format(
                            ",".join("?" for _ in current_paths)
                        ),
                        list(current_paths),
                    ).fetchall()
                    for (cid,) in orphan_rows:
                        self.con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
                    self.con.execute(
                        "DELETE FROM chunk_meta WHERE doc_path NOT IN ({})".format(
                            ",".join("?" for _ in current_paths)
                        ),
                        list(current_paths),
                    )
                else:
                    orphan_rows = self.con.execute("SELECT chunk_id FROM chunk_meta").fetchall()
                    for (cid,) in orphan_rows:
                        self.con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
                    self.con.execute("DELETE FROM chunk_meta")

            if vecs is not None:
                for (doc_path, heading, bh), vec in zip(chunk_metas, vecs):
                    cur = self.con.execute(
                        "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
                        (doc_path, heading, bh),
                    )
                    cid = cur.lastrowid
                    self.con.execute(
                        "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?,?)",
                        (cid, _pack(vec)),
                    )

            # Upsert vec_meta
            self.con.execute("DELETE FROM vec_meta")
            self.con.execute(
                "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
                (_embed.MODEL_ID, _embed.model_revision(), _embed.DIM),
            )

        self.con.commit()

    def search(self, query: str, statuses: list[str] | None, limit: int) -> list[tuple[str, float]]:
        with self._lock:
            return self._search_locked(query, statuses, limit)

    def _search_locked(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> list[tuple[str, float]]:
        # --- BM25 (always) ---
        sql = (
            "SELECT path, bm25(docs, 0.0, 0.0, 10.0, 5.0, 1.0) AS rank FROM docs WHERE docs MATCH ?"
        )
        params: list[object] = [fts_query(query)]
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            sql += f" AND status IN ({placeholders})"
            params.extend(statuses)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit * 4)

        try:
            bm25_raw: list[tuple[str, float]] = [
                (row[0], row[1]) for row in self.con.execute(sql, params)
            ]
        except sqlite3.OperationalError:
            # FTS query error (e.g. empty query token) → no results
            bm25_raw = []

        if not _embed.is_available():
            return bm25_raw[:limit]

        # --- Vector KNN ---
        try:
            qvec = _embed.embed_query(query)
        except _semantic_daemon_error_type() as exc:
            if _daemon_mode_forced():
                raise
            logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
            return bm25_raw[:limit]
        except Exception as exc:
            logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
            return bm25_raw[:limit]

        if qvec is None:
            return bm25_raw[:limit]
        if len(qvec) != _embed.DIM:
            msg = f"query embedding has dimension {len(qvec)}, expected {_embed.DIM}"
            if _daemon_mode_forced():
                raise _semantic_daemon_error_type()(msg)
            logger.warning("hybrid query embedding invalid (%s); returning BM25 results", msg)
            return bm25_raw[:limit]

        try:
            knn_rows = self.con.execute(
                "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k=?",
                (_pack(qvec), limit * 4),
            ).fetchall()
        except Exception as exc:
            logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
            return bm25_raw[:limit]

        # Map chunk_id → doc_path, keep best (min distance = max similarity) per doc
        chunk_ids = [row[0] for row in knn_rows]
        if not chunk_ids:
            return bm25_raw[:limit]

        id_to_dist: dict[int, float] = {row[0]: row[1] for row in knn_rows}

        placeholders = ",".join("?" for _ in chunk_ids)
        meta_rows = self.con.execute(
            f"SELECT chunk_id, doc_path FROM chunk_meta WHERE chunk_id IN ({placeholders})",
            chunk_ids,
        ).fetchall()

        # doc_path → best similarity (lowest distance → highest sim = 1-dist for cosine)
        doc_best_sim: dict[str, float] = {}
        for cid, doc_path in meta_rows:
            sim = 1.0 - id_to_dist[cid]  # cosine distance → similarity
            if doc_path not in doc_best_sim or sim > doc_best_sim[doc_path]:
                doc_best_sim[doc_path] = sim

        # Apply status filter to vector results
        if statuses:
            # Check statuses via docs FTS table
            doc_paths_list = list(doc_best_sim.keys())
            if doc_paths_list:
                ph = ",".join("?" for _ in doc_paths_list)
                allowed = {
                    row[0]
                    for row in self.con.execute(
                        f"SELECT path FROM docs WHERE path IN ({ph}) AND status IN ({','.join('?' for _ in statuses)})",
                        doc_paths_list + list(statuses),
                    )
                }
                doc_best_sim = {p: s for p, s in doc_best_sim.items() if p in allowed}

        # --- Normalized-weighted fusion ---
        # BM25: raw scores are negative (lower = better); negate → positive (higher = better)
        bm25_dict: dict[str, float] = {p: -s for p, s in bm25_raw}

        all_paths = set(bm25_dict) | set(doc_best_sim)

        if not all_paths:
            return []

        # Min-max normalize BM25 (already negated → higher = better)
        bm25_vals = list(bm25_dict.values()) + [
            0.0
        ]  # anchor at 0 so absent-doc default is in-range
        bm25_min, bm25_max = min(bm25_vals), max(bm25_vals)

        # Min-max normalize vector similarities
        vec_vals = list(doc_best_sim.values()) + [0.0]  # same symmetry for BM25-only docs
        vec_min, vec_max = min(vec_vals), max(vec_vals)

        fused: list[tuple[str, float]] = []
        for path in all_paths:
            bm25_raw_neg = bm25_dict.get(path, 0.0)
            bm25_norm = (bm25_raw_neg - bm25_min) / (bm25_max - bm25_min + _EPS)
            vec_sim = doc_best_sim.get(path, 0.0)
            vec_norm = (vec_sim - vec_min) / (vec_max - vec_min + _EPS)
            score = self.alpha * bm25_norm + (1.0 - self.alpha) * vec_norm
            fused.append((path, score))

        fused.sort(key=lambda x: x[1], reverse=True)
        return fused[:limit]
