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
import logging
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Self, override

from agent_practice_docs.core.search_budget import (
    SearchDeadlineExceeded,
    current_budget,
    remaining_timeout,
)
from agent_practice_docs.core.search_budget import (
    check as check_search_budget,
)
from agent_practice_docs.core.sqlite_budget import (
    LOADABLE_OPERATIONAL_ERROR,
)
from agent_practice_docs.core.sqlite_budget import (
    connect as budgeted_sqlite_connect,
)
from agent_practice_docs.index.store.backend import (
    FTS_DOCS_DDL,
    FTS_INSERT_SQL,
    SQLITE_BUSY_TIMEOUT_MS,
    ReportedSearch,
    RetrievalReport,
    bm25_statement,
    fts_rows,
)
from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.index.store.db_health import read_semantic_index_health
from agent_practice_docs.index.store.vectors import (
    embedding_validation_error,
    load_sqlite_vec,
    normalized_weighted_fusion,
    pack_vector,
)
from agent_practice_docs.semantic.embedding import embed as _embed

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.model import Node

logger = logging.getLogger(__name__)

_ALPHA = 0.5  # BM25 weight in fusion (1 - alpha = vec weight)

# Reasons for the two search-time paths that fall back to BM25 without raising or logging a
# warning of their own (embed.record_serving_fallback is not called on either). Named here so
# the retrieval report can distinguish them from each other and from every other fallback.
_REASON_EMBEDDINGS_UNAVAILABLE = "embeddings unavailable"
_REASON_VECTOR_MATCHED_NOTHING = "vector search matched no chunks"


def _exception_reason(exc: Exception) -> str:
    """Return a non-empty fallback reason for a caught semantic-search failure."""
    return str(exc).strip() or exc.__class__.__name__


# Target combined UTF-8 byte size of one embedding-request group. A document's
# chunks are never split across groups — one whose own chunks exceed this on
# their own become a (larger) solo group. Measured on an RTX 3070 Ti: one
# ~262144-byte group (~292 markdown-sized chunks) embeds in ~2.2s, so a build
# keeps committing progress and releasing the write lock at a steady cadence
# instead of embedding an entire multi-hundred-node corpus in one uninterrupted
# call.
VECTOR_GROUP_TARGET_BYTES = 262144
_CPU_VECTOR_GROUP_TARGET_BYTES = 16 * 1024

# Upper bound on the whole vector build (every group combined), independent of
# any per-request embed timeout underneath it. Once exceeded, the loop stops
# committing further groups instead of extending the build group by group
# against a persistently busy daemon; whatever already committed is kept.
BUILD_DEADLINE_SEC = 1800.0


def _body_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _embedding_validation_error(vecs: list[list[float]] | None, expected_count: int) -> str | None:
    return embedding_validation_error(vecs, expected_count, _embed.DIM)


def _vector_group_target_bytes() -> int:
    target = VECTOR_GROUP_TARGET_BYTES
    if (_embed.model_device() or _embed.device_policy()) == "cpu":
        target = min(target, _CPU_VECTOR_GROUP_TARGET_BYTES)
    batch_limit = _embed.document_batch_limit()
    if batch_limit is not None:
        # A typical Markdown chunk is about 1 KiB. Keep each group close to one request.
        target = min(target, batch_limit * 1024)
    return target


def _group_documents_for_embedding(
    doc_order: Sequence[str],
    doc_chunks: Mapping[str, Sequence[tuple[str | None, str]]],
    target_bytes: int,
) -> list[list[str]]:
    """Partition documents needing embedding into groups under ``target_bytes`` each.

    A document is never split across two groups: one whose own chunk text
    already exceeds ``target_bytes`` becomes a (larger) solo group.
    """
    groups: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    for path in doc_order:
        doc_bytes = sum(len(text.encode()) for _heading, text in doc_chunks[path])
        if current and current_bytes + doc_bytes > target_bytes:
            groups.append(current)
            current = []
            current_bytes = 0
        current.append(path)
        current_bytes += doc_bytes
    if current:
        groups.append(current)
    return groups


class HybridBackend(ReportedSearch):
    """IndexBackend that combines FTS5 BM25 with sqlite-vec KNN retrieval."""

    def __init__(self, db_path: Path | str, alpha: float = _ALPHA) -> None:
        self.alpha = alpha
        self._lock = threading.RLock()
        # Serializes whole builds against each other. Distinct from _lock, which guards
        # the connection and is released between vector groups so search stays live
        # during a long build. Without this, two concurrent index() calls could
        # interleave their group writes.
        self._build_lock = threading.Lock()
        resolved_db_path = Path(db_path).resolve()
        self._build_lock_path = (
            None
            if str(db_path) == ":memory:"
            else resolved_db_path.with_name(resolved_db_path.name + ".build-lock.sqlite")
        )
        self.con = budgeted_sqlite_connect(
            str(db_path), timeout=SQLITE_BUSY_TIMEOUT_MS / 1000, check_same_thread=False
        )
        # Enable sqlite_vec extension
        self.con.enable_load_extension(True)
        load_sqlite_vec(self.con)
        self.con.enable_load_extension(False)

        # FTS5 table (same as SqliteFtsBackend)
        self.con.execute(FTS_DOCS_DDL)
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

    def _purge_orphan_vectors(self, current_paths: set[str]) -> None:
        """Delete chunk_meta/chunks_vec rows for documents no longer in the index.

        Committed on its own: this must run regardless of any embed outcome in
        the vector group loop, since purging a deleted document's chunks needs
        no vectors.
        """
        if current_paths:
            placeholders = ",".join("?" for _ in current_paths)
            orphan_rows = self.con.execute(
                f"SELECT chunk_id FROM chunk_meta WHERE doc_path NOT IN ({placeholders})",
                list(current_paths),
            ).fetchall()
            for (cid,) in orphan_rows:
                self.con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
            self.con.execute(
                f"DELETE FROM chunk_meta WHERE doc_path NOT IN ({placeholders})",
                list(current_paths),
            )
        else:
            orphan_rows = self.con.execute("SELECT chunk_id FROM chunk_meta").fetchall()
            for (cid,) in orphan_rows:
                self.con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
            self.con.execute("DELETE FROM chunk_meta")
        self.con.commit()

    def _replace_group_vectors(
        self,
        group_paths: list[str],
        group_chunk_metas: list[tuple[str, str | None, str]],
        vecs: list[list[float]],
    ) -> None:
        """Delete then insert one embedding group's chunk rows.

        Caller holds ``self._lock`` and commits — this must only ever be
        called after the group's embed vectors have already been validated,
        so a delete never runs without its replacement rows in hand.
        """
        for path in group_paths:
            ids = [
                row[0]
                for row in self.con.execute(
                    "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", (path,)
                )
            ]
            for cid in ids:
                self.con.execute("DELETE FROM chunks_vec WHERE chunk_id=?", (cid,))
            self.con.execute("DELETE FROM chunk_meta WHERE doc_path=?", (path,))
        for (doc_path, heading, bh), vec in zip(group_chunk_metas, vecs, strict=True):
            cur = self.con.execute(
                "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
                (doc_path, heading, bh),
            )
            cid = cur.lastrowid
            self.con.execute(
                "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?,?)",
                (cid, pack_vector(vec)),
            )

    def _write_vec_meta(self) -> None:
        """Upsert the single vec_meta row naming the current model. Caller commits."""
        self.con.execute("DELETE FROM vec_meta")
        self.con.execute(
            "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
            (_embed.MODEL_ID, _embed.model_revision(), _embed.DIM),
        )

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
        if current_budget() is None:
            self._build_lock.acquire()
        elif not self._build_lock.acquire(timeout=remaining_timeout(BUILD_DEADLINE_SEC)):
            raise SearchDeadlineExceeded("semantic index build lock did not become available")
        try:
            check_search_budget()
            if self._build_lock_path is None:
                self._index_locked(nodes, bodies)
                return
            # A separate SQLite transaction serializes processes without holding a
            # write lock on the searchable index. Never unlink this persistent file:
            # all clients must keep addressing the same lock inode.
            with closing(
                budgeted_sqlite_connect(
                    str(self._build_lock_path), timeout=remaining_timeout(BUILD_DEADLINE_SEC)
                )
            ) as build_lock:
                try:
                    build_lock.execute("BEGIN IMMEDIATE")
                except LOADABLE_OPERATIONAL_ERROR:
                    if current_budget() is not None:
                        check_search_budget()
                    raise
                try:
                    self._index_locked(nodes, bodies)
                finally:
                    build_lock.rollback()
        finally:
            self._build_lock.release()

    @classmethod
    def for_search(cls, db_path: Path, nodes: list[Node], bodies: dict[str, str]) -> Self | None:
        """Reuse compatible saved vectors while refreshing searchable text."""
        if not read_semantic_index_health(db_path).embeddings_available:
            return None
        if not _embed.is_available(load=True):
            return None

        backend = cls(db_path)
        try:
            if not backend._needs_rebuild_vec():
                backend._refresh_lexical(nodes, bodies)
                return backend
        except BaseException:
            backend.con.close()
            raise
        backend.con.close()
        return None

    def _refresh_lexical(self, nodes: list[Node], bodies: dict[str, str]) -> None:
        with self._lock:
            check_search_budget()
            self.con.execute("DELETE FROM docs")
            self.con.executemany(FTS_INSERT_SQL, fts_rows(nodes, bodies))
            self.con.commit()

    def _index_locked(self, nodes: list[Node], bodies: dict[str, str]) -> None:
        """Write the FTS and vector indexes.

        Despite the name, ``self._lock`` is no longer held for the whole
        build: only the FTS rebuild and each individual vector group take it,
        one commit at a time. ``search()`` takes the same lock, so holding it
        across every group of a large corpus (each of which may itself retry
        against a busy daemon) would block all search on this backend for the
        duration of the build. A search that runs between two groups still
        sees a fully consistent index — just one whose vectors are partially
        updated. ``index()`` holds ``self._build_lock`` instead, so two builds
        still cannot interleave.

        The one visible window is a ``rebuild_all``: between dropping the vector
        tables and the first group's commit, a concurrent search finds no vectors
        and serves BM25. That is acceptable because ``rebuild_all`` only runs when
        the stored vectors are absent or were built by a different model, so they
        were never usable for that search anyway.
        """
        check_search_budget()

        current_paths = {n.path for n in nodes}
        vector_available = _embed.is_available()

        rebuild_all = False
        changed_docs: set[str] = set()
        doc_chunks: dict[str, list[tuple[str | None, str]]] = {}
        doc_order: list[str] = []

        # Gather changed chunks using read-only queries; embedding itself
        # happens later, one group at a time, so this pass never blocks on
        # the daemon.
        if vector_available:
            rebuild_all = self._needs_rebuild_vec()
            if rebuild_all:
                for n in nodes:
                    check_search_budget()
                    body = bodies.get(n.path, "")
                    doc_chunks[n.path] = chunk_doc(body)
                    doc_order.append(n.path)
            else:
                all_doc_sections: dict[str, list[tuple[str | None, str]]] = {}
                for n in nodes:
                    check_search_budget()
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
                    doc_chunks[path] = all_doc_sections[path]
                    doc_order.append(path)

        self._refresh_lexical(nodes, bodies)

        if not vector_available:
            return

        if rebuild_all:
            with self._lock:
                self._drop_vec_tables()
        else:
            # Own committed step, run unconditionally: purging a deleted
            # document's chunks needs no vectors, so it must not be skipped
            # by a failure in the embedding loop below.
            with self._lock:
                self._purge_orphan_vectors(current_paths)

        groups = _group_documents_for_embedding(doc_order, doc_chunks, _vector_group_target_bytes())

        vec_meta_written = False
        deadline = time.monotonic() + BUILD_DEADLINE_SEC
        for group_paths in groups:
            check_search_budget()
            if time.monotonic() > deadline:
                logger.warning(
                    "hybrid vector build exceeded its %.0fs deadline; %d document(s) "
                    "left stale: %s",
                    BUILD_DEADLINE_SEC,
                    len(group_paths),
                    ", ".join(group_paths),
                )
                break

            group_chunk_metas: list[tuple[str, str | None, str]] = []
            group_texts: list[str] = []
            for path in group_paths:
                check_search_budget()
                for heading, text in doc_chunks[path]:
                    group_texts.append(text)
                    group_chunk_metas.append((path, heading, _body_hash(text)))

            vecs = _embed.embed_documents(group_texts) if group_texts else []
            check_search_budget()
            validation_error = _embedding_validation_error(vecs, len(group_chunk_metas))
            if validation_error is not None:
                logger.warning(
                    "hybrid document embedding invalid (%s); leaving prior vectors "
                    "unchanged for %d document(s): %s",
                    validation_error,
                    len(group_paths),
                    ", ".join(group_paths),
                )
                if _embed.daemon_mode_forced():
                    raise _embed.SemanticDaemonError(validation_error)
                _embed.record_serving_fallback(validation_error)
                break  # stop the loop; every remaining group stays untouched

            # _embedding_validation_error only returns None (no error) when
            # vecs is a populated list, so this is never actually None here.
            assert vecs is not None
            with self._lock:
                check_search_budget()
                self._replace_group_vectors(group_paths, group_chunk_metas, vecs)
                if rebuild_all and not vec_meta_written:
                    # Name the current model as soon as the FIRST group
                    # commits, not at the end. That is what lets a fresh
                    # worktree converge: once vec_meta matches the current
                    # model, _needs_rebuild_vec() is False on the next build,
                    # so it takes the incremental path above and fills in
                    # only the documents whose stored chunk count still
                    # doesn't match — instead of restarting the whole corpus
                    # from scratch on every retry.
                    self._write_vec_meta()
                    vec_meta_written = True
                self.con.commit()

        if not vec_meta_written:
            with self._lock:
                self._write_vec_meta()
                self.con.commit()

    @override
    def _search_locked(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> tuple[list[tuple[str, float]], RetrievalReport]:
        _embed.record_serving_fallback(None)
        # --- BM25 (always) ---
        sql, params = bm25_statement(query, statuses, limit * 4)

        try:
            bm25_raw: list[tuple[str, float]] = [
                (row[0], row[1]) for row in self.con.execute(sql, params)
            ]
        except LOADABLE_OPERATIONAL_ERROR:
            # FTS query error (e.g. empty query token) → no results
            bm25_raw = []

        if not _embed.is_available():
            return bm25_raw[:limit], RetrievalReport(
                "lexical", degraded=True, degraded_reason=_REASON_EMBEDDINGS_UNAVAILABLE
            )

        # --- Vector KNN ---
        try:
            qvec = _embed.embed_query(query)
        except SearchDeadlineExceeded:
            raise
        except _embed.SemanticDaemonError as exc:
            if _embed.daemon_mode_forced():
                raise
            logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
            reason = _exception_reason(exc)
            _embed.record_serving_fallback(reason)
            return bm25_raw[:limit], RetrievalReport(
                "lexical", degraded=True, degraded_reason=reason
            )
        except Exception as exc:
            logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
            reason = _exception_reason(exc)
            _embed.record_serving_fallback(reason)
            return bm25_raw[:limit], RetrievalReport(
                "lexical", degraded=True, degraded_reason=reason
            )

        if qvec is None:
            reason = "embed_query returned no result"
            _embed.record_serving_fallback(reason)
            return bm25_raw[:limit], RetrievalReport(
                "lexical", degraded=True, degraded_reason=reason
            )
        if len(qvec) != _embed.DIM:
            msg = f"query embedding has dimension {len(qvec)}, expected {_embed.DIM}"
            if _embed.daemon_mode_forced():
                raise _embed.SemanticDaemonError(msg)
            logger.warning("hybrid query embedding invalid (%s); returning BM25 results", msg)
            _embed.record_serving_fallback(msg)
            return bm25_raw[:limit], RetrievalReport("lexical", degraded=True, degraded_reason=msg)

        try:
            knn_rows = self.con.execute(
                "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k=?",
                (pack_vector(qvec), limit * 4),
            ).fetchall()
        except Exception as exc:
            logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
            reason = _exception_reason(exc)
            _embed.record_serving_fallback(reason)
            return bm25_raw[:limit], RetrievalReport(
                "lexical", degraded=True, degraded_reason=reason
            )

        # Map chunk_id → doc_path, keep best (min distance = max similarity) per doc
        chunk_ids = [row[0] for row in knn_rows]
        if not chunk_ids:
            return bm25_raw[:limit], RetrievalReport(
                "lexical", degraded=True, degraded_reason=_REASON_VECTOR_MATCHED_NOTHING
            )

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
            return [], RetrievalReport("hybrid", degraded=False)

        fused = normalized_weighted_fusion(bm25_dict, doc_best_sim, alpha=self.alpha)
        return fused[:limit], RetrievalReport("hybrid", degraded=False)

    def close(self) -> None:
        with self._lock:
            self.con.close()
