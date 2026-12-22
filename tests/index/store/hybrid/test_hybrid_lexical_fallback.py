"""HybridBackend lexical fallback, semantic daemon errors and serving-fallback reasons."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.store.hybrid import HybridBackend
from tests.index.store.hybrid.hybrid_support import fake_vector, vector_row_counts

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("reset_serving_fallback")


def _small_hybrid_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HybridBackend:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.semantic.embedding import embed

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


# --- lexical fallback (no embedding) ---


def test_hybrid_lexical_fallback(tmp_path: Path) -> None:
    """When semantic availability is forced off, HybridBackend behaves like FTS5."""
    import unittest.mock as mock

    from agent_practice_docs.semantic.embedding import embed

    with mock.patch.object(embed, "is_available", return_value=False):
        from agent_practice_docs.index.store.hybrid import HybridBackend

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
    import unittest.mock as mock

    from agent_practice_docs.semantic.embedding import embed

    with mock.patch.object(embed, "is_available", return_value=False):
        from agent_practice_docs.index.store.hybrid import HybridBackend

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

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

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
    from agent_practice_docs.semantic.embedding import embed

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
    from agent_practice_docs.semantic.embedding import embed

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
    from agent_practice_docs.semantic.embedding import embed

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

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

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

    assert vector_row_counts(be) == (0, 0)


def test_forced_daemon_index_rejects_vector_count_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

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

    assert vector_row_counts(be) == (0, 0)


def test_forced_daemon_index_rejects_vector_dimension_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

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

    assert vector_row_counts(be) == (0, 0)


def test_non_forced_invalid_embedding_result_cleans_stale_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

    vec = fake_vector(embed.DIM)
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
    assert vector_row_counts(be) == (1, 1)

    def invalid_documents(_texts: list[str]) -> list[list[float]]:
        return []

    monkeypatch.setattr(embed, "embed_documents", invalid_documents)

    be.index(
        [Node(path="active.md", title="Active Doc", status=Status.active)],
        {"active.md": "current replacement content"},
    )

    assert vector_row_counts(be) == (0, 0)
    paths = [p for p, _ in be.search("vectoronly", statuses=None, limit=10)]
    assert "removed.md" not in paths


# --- serving fallback channel ---


def test_search_fallback_records_serving_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def boom(_text: str) -> list[float]:
        raise RuntimeError("vec0 exploded")

    monkeypatch.setattr(embed, "embed_query", boom)
    be.search("anything", statuses=None, limit=3)  # swallows → BM25 fallback
    assert "vec0 exploded" in (embed.last_serving_fallback() or "")


def test_clean_serve_clears_prior_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.embedding import embed

    embed.record_serving_fallback("stale reason")
    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def query_vector(_text: str) -> list[float]:
        return fake_vector(embed.DIM)

    monkeypatch.setattr(embed, "embed_query", query_vector)
    be.search("rolling reader state", statuses=None, limit=3)  # no exception → clears at entry
    assert embed.last_serving_fallback() is None


def test_search_fallback_records_serving_reason_when_embed_query_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """embed_query returning None (not raising) must still record a serving fallback.

    This is distinct from test_search_fallback_records_serving_reason which tests
    the exception (raise) path. This tests the silent-None return path that was
    previously invisible in agent_practice_docs_status.semantic_error.
    """
    from agent_practice_docs.semantic.embedding import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def returns_none(_text: str) -> list[float] | None:
        return None

    monkeypatch.setattr(embed, "embed_query", returns_none)
    be.search("anything", statuses=None, limit=3)
    reason = embed.last_serving_fallback()
    assert reason is not None, (
        "embed_query returning None must record a non-empty serving fallback reason"
    )
    assert len(reason) > 0, (
        "embed_query returning None must record a non-empty serving fallback reason"
    )
