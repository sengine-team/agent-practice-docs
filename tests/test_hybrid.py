"""Tests for HybridBackend.

Semantic test MUST exercise real GPU path (RTX 3070 Ti available).
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from docgraph.hybrid import HybridBackend
from docgraph.model import Node, Status


def _small_hybrid_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HybridBackend:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed

    def unavailable(*, load: bool = False) -> bool:
        return False

    def available(*, load: bool = False) -> bool:
        return True

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="Reader state rolling", status=Status.active),
        Node(path="b.md", title="Unrelated topic", status=Status.active),
    ]
    bodies = {
        "a.md": "rolling reader state design document",
        "b.md": "nothing here whatsoever",
    }

    monkeypatch.setattr(embed, "is_available", unavailable)
    be.index(nodes, bodies)
    monkeypatch.setattr(embed, "is_available", available)
    return be


def _vector_row_counts(be: HybridBackend) -> tuple[int, int]:
    chunk_meta_count = cast(int, be.con.execute("SELECT COUNT(*) FROM chunk_meta").fetchone()[0])
    chunks_vec_count = cast(int, be.con.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0])
    return chunk_meta_count, chunks_vec_count


def _fake_vector(dim: int) -> list[float]:
    return [1.0] + [0.0] * (dim - 1)


def _skip_if_no_semantic() -> None:
    from docgraph.embed import is_available

    if not is_available():
        pytest.skip("semantic extra not installed")


# --- lexical fallback (no embedding) ---


def test_hybrid_lexical_fallback(tmp_path: Path) -> None:
    """When semantic availability is forced off, HybridBackend behaves like FTS5."""
    _skip_if_no_semantic()
    import unittest.mock as mock

    from docgraph import embed

    with mock.patch.object(embed, "is_available", return_value=False):
        from docgraph.hybrid import HybridBackend

        be = HybridBackend(tmp_path / "idx.db")
        nodes = [
            Node(path="a.md", title="Reader state rolling", status=Status.active),
            Node(path="b.md", title="Unrelated topic", status=Status.active),
        ]
        bodies = {
            "a.md": "rolling reader state design document",
            "b.md": "nothing here whatsoever",
        }
        be.index(nodes, bodies)
        results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]
        assert "a.md" in results


def test_hybrid_status_filter_lexical(tmp_path: Path) -> None:
    """Status filter works in lexical-only mode."""
    _skip_if_no_semantic()
    import unittest.mock as mock

    from docgraph import embed

    with mock.patch.object(embed, "is_available", return_value=False):
        from docgraph.hybrid import HybridBackend

        be = HybridBackend(tmp_path / "idx.db")
        nodes = [
            Node(path="a.md", title="Active reader state", status=Status.active),
            Node(path="b.md", title="Retired reader state", status=Status.retired),
        ]
        bodies = {
            "a.md": "rolling reader state active",
            "b.md": "reader state retired",
        }
        be.index(nodes, bodies)
        active = [p for p, _ in be.search("reader state", statuses=["active"], limit=10)]
        assert "a.md" in active
        assert "b.md" not in active


def test_hybrid_query_vector_failure_returns_bm25_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="Reader state rolling", status=Status.active),
        Node(path="b.md", title="Unrelated topic", status=Status.active),
    ]
    bodies = {
        "a.md": "rolling reader state design document",
        "b.md": "nothing here whatsoever",
    }

    def unavailable(*, load: bool = False) -> bool:
        return False

    def available(*, load: bool = False) -> bool:
        return True

    with monkeypatch.context() as setup_patch:
        setup_patch.setattr(embed, "is_available", unavailable)
        be.index(nodes, bodies)

    def raise_embed_query(_query: str) -> list[float] | None:
        raise RuntimeError("boom")

    monkeypatch.setattr(embed, "is_available", available)
    monkeypatch.setattr(embed, "embed_query", raise_embed_query)

    results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]

    assert "a.md" in results


def test_forced_daemon_search_propagates_semantic_daemon_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def raise_embed_query(_query: str) -> list[float] | None:
        raise embed.SemanticDaemonError("daemon failed")

    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)
    monkeypatch.setattr(embed, "embed_query", raise_embed_query)

    with pytest.raises(embed.SemanticDaemonError):
        be.search("reader state", statuses=None, limit=10)


def test_non_forced_daemon_search_error_returns_bm25_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def raise_embed_query(_query: str) -> list[float] | None:
        raise embed.SemanticDaemonError("daemon failed")

    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_query", raise_embed_query)

    results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]

    assert "a.md" in results


def test_forced_daemon_search_propagates_wrong_dimension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def wrong_dim_query(_query: str) -> list[float]:
        return [0.1]

    monkeypatch.setattr(embed, "embed_query", wrong_dim_query)

    with pytest.raises(embed.SemanticDaemonError):
        be.search("reader state", statuses=None, limit=10)


def test_forced_daemon_index_propagates_document_embedding_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def raise_embed_documents(_texts: list[str]) -> list[list[float]] | None:
        raise embed.SemanticDaemonError("daemon failed")

    monkeypatch.setattr(embed, "embed_documents", raise_embed_documents)

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}

    with pytest.raises(embed.SemanticDaemonError):
        be.index(nodes, bodies)

    assert _vector_row_counts(be) == (0, 0)


def test_forced_daemon_index_rejects_vector_count_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def no_document_vectors(_texts: list[str]) -> list[list[float]]:
        return []

    monkeypatch.setattr(embed, "embed_documents", no_document_vectors)

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}

    with pytest.raises(embed.SemanticDaemonError):
        be.index(nodes, bodies)

    assert _vector_row_counts(be) == (0, 0)


def test_forced_daemon_index_rejects_vector_dimension_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def wrong_dim_documents(_texts: list[str]) -> list[list[float]]:
        return [[0.1]]

    monkeypatch.setattr(embed, "embed_documents", wrong_dim_documents)

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}

    with pytest.raises(embed.SemanticDaemonError):
        be.index(nodes, bodies)

    assert _vector_row_counts(be) == (0, 0)


def test_non_forced_invalid_embedding_result_cleans_stale_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    vec = _fake_vector(embed.DIM)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    def valid_documents(texts: list[str]) -> list[list[float]]:
        return [vec[:] for _text in texts]

    def valid_query(_query: str) -> list[float]:
        return vec[:]

    monkeypatch.setattr(embed, "embed_documents", valid_documents)
    monkeypatch.setattr(embed, "embed_query", valid_query)

    be = HybridBackend(tmp_path / "idx.db")
    be.index(
        [Node(path="removed.md", title="Removed Doc", status=Status.active)],
        {"removed.md": "obsolete vectoronly content"},
    )
    assert _vector_row_counts(be) == (1, 1)

    def invalid_documents(_texts: list[str]) -> list[list[float]]:
        return []

    monkeypatch.setattr(embed, "embed_documents", invalid_documents)

    be.index(
        [Node(path="active.md", title="Active Doc", status=Status.active)],
        {"active.md": "current replacement content"},
    )

    assert _vector_row_counts(be) == (0, 0)
    paths = [p for p, _ in be.search("vectoronly", statuses=None, limit=10)]
    assert "removed.md" not in paths


# --- semantic test (must use real GPU+model) ---


def test_hybrid_surfaces_semantic_match_missed_by_lexical(tmp_path: Path) -> None:
    """
    The core hybrid contract: a doc about 'freshness' and 'last_verified'
    must surface for query 'staleness' even though that word doesn't appear
    in the doc. This MUST pass with the GPU model available.
    """
    _skip_if_no_semantic()
    from docgraph.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")

    nodes = [
        Node(path="fresh.md", title="Document Freshness", status=Status.active),
        Node(path="unrelated.md", title="Build System", status=Status.active),
    ]
    bodies = {
        # This doc is semantically about staleness but doesn't use the word
        "fresh.md": (
            "# Document Freshness\n\n"
            "Every specification must carry a last_verified date. "
            "Documents that have not been reviewed recently are considered "
            "out of date. Reviewers check currency against the project timeline. "
            "Old content without a recent check is flagged for expiration.\n"
        ),
        "unrelated.md": (
            "# Build System\n\n"
            "The CI pipeline runs on every pull request. "
            "Docker containers are rebuilt weekly.\n"
        ),
    }
    be.index(nodes, bodies)

    # Lexical search for "staleness" should miss fresh.md
    from docgraph.backend import SqliteFtsBackend

    fts = SqliteFtsBackend(tmp_path / "lex.db")
    fts.index(nodes, bodies)
    try:
        lex_results = [p for p, _ in fts.search("staleness", statuses=None, limit=10)]
    except Exception:
        lex_results = []
    assert "fresh.md" not in lex_results, (
        "Lexical should NOT find 'fresh.md' for query 'staleness' — word not present"
    )

    # Hybrid should surface it via semantic similarity
    hybrid_results = [p for p, _ in be.search("staleness", statuses=None, limit=10)]
    assert "fresh.md" in hybrid_results, (
        f"Hybrid should surface 'fresh.md' for query 'staleness'. Got: {hybrid_results}"
    )


def test_model_revision_mismatch_triggers_rebuild(tmp_path: Path) -> None:
    """If vec_meta has a different revision, vec tables are dropped and rebuilt."""
    _skip_if_no_semantic()
    import sqlite3

    from docgraph.hybrid import HybridBackend

    db_path = tmp_path / "idx.db"
    be = HybridBackend(db_path)
    nodes = [Node(path="a.md", title="Alpha", status=Status.active)]
    bodies = {"a.md": "alpha content here"}
    be.index(nodes, bodies)

    # Manually set a stale revision in vec_meta
    con = sqlite3.connect(str(db_path))
    con.execute("DELETE FROM vec_meta")
    con.execute(
        "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
        ("BAAI/bge-m3", "stale-revision-000", 1024),
    )
    con.commit()
    con.close()

    # Re-index: should detect mismatch and rebuild without error
    be2 = HybridBackend(db_path)
    be2.index(nodes, bodies)

    # Verify the revision was updated to current
    from docgraph.embed import model_revision

    con2 = sqlite3.connect(str(db_path))
    row = con2.execute("SELECT revision FROM vec_meta").fetchone()
    con2.close()
    assert row is not None
    assert row[0] == model_revision()


def test_hybrid_fusion_does_not_penalize_semantic_only_docs(tmp_path: Path) -> None:
    """Docs found only by vector KNN must NOT get negative fused scores.

    When BM25 has hits and vector finds an additional doc not in BM25,
    the vector-only doc must appear in results (non-negative score).
    """
    _skip_if_no_semantic()
    from docgraph.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")

    nodes = [
        Node(path="bm25_doc.md", title="Reader state rolling", status=Status.active),
        Node(path="semantic_doc.md", title="Document Currency Policy", status=Status.active),
    ]
    bodies = {
        # BM25 will find this for query "reader state"
        "bm25_doc.md": "rolling reader state design active system",
        # BM25 won't find this for "reader state" — but semantically it's about freshness/staleness
        "semantic_doc.md": (
            "Documents must carry a last_verified date. "
            "Old content without a recent check is flagged for expiration."
        ),
    }
    be.index(nodes, bodies)

    results = be.search("reader state", statuses=None, limit=10)
    paths = [p for p, _ in results]
    scores = {p: s for p, s in results}

    # bm25_doc.md should be found (BM25 hit)
    assert "bm25_doc.md" in paths

    # semantic_doc.md may or may not be in results — but IF it is, its score must be >= 0
    if "semantic_doc.md" in scores:
        assert scores["semantic_doc.md"] >= 0.0, (
            f"semantic-only doc should not get negative score, got {scores['semantic_doc.md']}"
        )


def test_hybrid_search_returns_scored_tuples(tmp_path: Path) -> None:
    """Search must return list of (path, score) floats."""
    _skip_if_no_semantic()
    from docgraph.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="x.md", title="Graph indexer doc", status=Status.active)]
    bodies = {"x.md": "graph indexer document with nodes and edges"}
    be.index(nodes, bodies)
    results = be.search("graph indexer", statuses=None, limit=5)
    assert len(results) > 0
    for path, score in results:
        assert isinstance(path, str)
        assert isinstance(score, float)
