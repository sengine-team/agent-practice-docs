"""HybridBackend: BM25 (FTS5) + dense vector (bge-m3) with normalized-weighted fusion.

Falls back to pure BM25 when semantic embeddings are unavailable.

Schema (all in same SQLite file as FTS5):
  docs            — FTS5 virtual table (path, status, title, terms, body)
  chunk_meta      — (chunk_id INTEGER PK AUTOINCREMENT, doc_path TEXT, heading TEXT, body_hash TEXT)
  chunks_vec      — vec0 virtual table (chunk_id INTEGER PK, embedding FLOAT[1024] distance_metric=cosine)
  vec_meta        — (model_id TEXT, revision TEXT, dim INTEGER) — single row
"""

from __future__ import annotations

import logging
import threading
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
from agent_practice_docs.index.store import vector_tables
from agent_practice_docs.index.store.backend import (
    SQLITE_BUSY_TIMEOUT_MS,
    ReportedSearch,
    RetrievalReport,
    bm25_statement,
    ensure_fts_table,
    refresh_fts_docs,
)
from agent_practice_docs.index.store.db_health import read_semantic_index_health
from agent_practice_docs.index.store.vector_build import (
    BUILD_DEADLINE_SEC,
    changed_chunks,
    write_vectors,
)
from agent_practice_docs.index.store.vector_search import VectorSearchFailed, vector_scores
from agent_practice_docs.index.store.vectors import load_sqlite_vec, normalized_weighted_fusion
from agent_practice_docs.semantic.embedding import embed as _embed

if TYPE_CHECKING:
    from agent_practice_docs.core.model import Node

logger = logging.getLogger(__name__)

_ALPHA = 0.5  # BM25 weight in fusion (1 - alpha = vec weight)

# Reasons for the two search-time paths that fall back to BM25 without raising or logging a
# warning of their own (embed.record_serving_fallback is not called on either). Named here so
# the retrieval report can distinguish them from each other and from every other fallback.
_REASON_EMBEDDINGS_UNAVAILABLE = "embeddings unavailable"
_REASON_VECTOR_MATCHED_NOTHING = "vector search matched no chunks"


def _lexical(
    rows: list[tuple[str, float]], limit: int, reason: str
) -> tuple[list[tuple[str, float]], RetrievalReport]:
    return rows[:limit], RetrievalReport("lexical", degraded=True, degraded_reason=reason)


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

        # FTS5 table (same as SqliteFtsBackend), then chunk metadata + vec tables
        ensure_fts_table(self.con)
        vector_tables.create_tables(self.con)

    # ------------------------------------------------------------------
    # IndexBackend implementation
    # ------------------------------------------------------------------

    def index(
        self, nodes: list[Node], bodies: dict[str, str], *, docs_unchanged: bool = False
    ) -> None:
        if current_budget() is None:
            self._build_lock.acquire()
        elif not self._build_lock.acquire(timeout=remaining_timeout(BUILD_DEADLINE_SEC)):
            raise SearchDeadlineExceeded("semantic index build lock did not become available")
        try:
            check_search_budget()
            if self._build_lock_path is None:
                self._index_locked(nodes, bodies, docs_unchanged=docs_unchanged)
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
                    self._index_locked(nodes, bodies, docs_unchanged=docs_unchanged)
                finally:
                    build_lock.rollback()
        finally:
            self._build_lock.release()

    @classmethod
    def for_search(
        cls,
        db_path: Path,
        nodes: list[Node],
        bodies: dict[str, str],
        *,
        docs_unchanged: bool = False,
    ) -> Self | None:
        """Reuse compatible saved vectors while refreshing searchable text."""
        if not read_semantic_index_health(db_path).embeddings_available:
            return None
        if not _embed.is_available(load=True):
            return None

        backend = cls(db_path)
        try:
            if not vector_tables.needs_rebuild(backend.con):
                backend._refresh_lexical(nodes, bodies, docs_unchanged=docs_unchanged)
                return backend
        except BaseException:
            backend.con.close()
            raise
        backend.con.close()
        return None

    def _refresh_lexical(
        self, nodes: list[Node], bodies: dict[str, str], *, docs_unchanged: bool = False
    ) -> None:
        with self._lock:
            check_search_budget()
            refresh_fts_docs(self.con, nodes, bodies, docs_unchanged=docs_unchanged)

    def _index_locked(
        self, nodes: list[Node], bodies: dict[str, str], *, docs_unchanged: bool = False
    ) -> None:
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
        # Gather changed chunks first; embedding happens later, one group at a time,
        # so this pass never blocks on the daemon.
        rebuild_all = vector_available and vector_tables.needs_rebuild(self.con)
        doc_chunks = (
            changed_chunks(self.con, nodes, bodies, rebuild_all=rebuild_all)
            if vector_available
            else {}
        )

        self._refresh_lexical(nodes, bodies, docs_unchanged=docs_unchanged)

        if not vector_available:
            return

        with self._lock:
            if rebuild_all:
                vector_tables.drop_tables(self.con)
            else:
                # Own committed step, run unconditionally: purging a deleted
                # document's chunks needs no vectors, so it must not be skipped
                # by a failure in the embedding loop below.
                vector_tables.purge_orphans(self.con, current_paths)

        write_vectors(self.con, self._lock, doc_chunks, rebuild_all=rebuild_all)

    def _bm25_rows(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> list[tuple[str, float]]:
        sql, params = bm25_statement(query, statuses, limit * 4)
        try:
            return [(row[0], row[1]) for row in self.con.execute(sql, params)]
        except LOADABLE_OPERATIONAL_ERROR:
            # FTS query error (e.g. empty query token) → no results
            return []

    @override
    def _search_locked(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> tuple[list[tuple[str, float]], RetrievalReport]:
        _embed.record_serving_fallback(None)
        bm25_raw = self._bm25_rows(query, statuses, limit)

        if not _embed.is_available():
            return _lexical(bm25_raw, limit, _REASON_EMBEDDINGS_UNAVAILABLE)

        try:
            similarity = vector_scores(self.con, query, statuses, limit)
        except VectorSearchFailed as exc:
            reason = str(exc)
            _embed.record_serving_fallback(reason)
            return _lexical(bm25_raw, limit, reason)
        if similarity is None:
            return _lexical(bm25_raw, limit, _REASON_VECTOR_MATCHED_NOTHING)

        # --- Normalized-weighted fusion ---
        # BM25: raw scores are negative (lower = better); negate → positive (higher = better)
        bm25_dict: dict[str, float] = {p: -s for p, s in bm25_raw}
        if not bm25_dict and not similarity:
            return [], RetrievalReport("hybrid", degraded=False)

        fused = normalized_weighted_fusion(bm25_dict, similarity, alpha=self.alpha)
        return fused[:limit], RetrievalReport("hybrid", degraded=False)

    def close(self) -> None:
        with self._lock:
            self.con.close()
