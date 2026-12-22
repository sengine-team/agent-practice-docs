from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.store.backend import (
    RetrievalReport,
    SqliteFtsBackend,
    fts5_available,
    fts_query,
)
from agent_practice_docs.index.store.hybrid import HybridBackend

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path


@pytest.fixture(autouse=True)
def reset_serving_fallback() -> Generator[None]:
    from agent_practice_docs.semantic.embedding import embed

    embed.record_serving_fallback(None)
    yield
    embed.record_serving_fallback(None)


def test_fts5_available():
    assert fts5_available() is True


# --- fts_query helper ---


def test_fts_query_single_word():
    assert fts_query("staleness") == '"staleness"'


def test_fts_query_hyphenated_term():
    """A hyphenated term must be quoted so FTS5 doesn't interpret '-' as subtraction."""
    result = fts_query("multi-pass")
    assert result == '"multi-pass"'


def test_fts_query_multi_word_joins_with_or():
    result = fts_query("cross book")
    assert result == '"cross" OR "book"'


def test_fts_query_empty_string():
    result = fts_query("")
    assert result == '""'


def test_fts_query_internal_quote_escaped():
    result = fts_query('say "hello"')
    assert '""hello""' in result


# --- SqliteFtsBackend: hyphenated queries don't crash ---


def test_hyphenated_query_returns_doc_not_crash(tmp_path: Path):
    """A hyphenated query must return the matching doc, not raise OperationalError."""
    be = SqliteFtsBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="spec.md", title="Multi-pass drafter", status=Status.active),
        Node(path="other.md", title="Unrelated topic", status=Status.active),
    ]
    bodies = {
        "spec.md": "The multi-pass drafter iterates voice and style.",
        "other.md": "Nothing to see here.",
    }
    be.index(nodes, bodies)
    results = [p for p, _ in be.search("multi-pass", statuses=None, limit=10)]
    assert "spec.md" in results, f"Expected 'spec.md' in results, got {results}"


def test_multi_term_query_returns_any_matching_doc(tmp_path: Path):
    """A multi-word query should return docs containing ANY term (OR logic)."""
    be = SqliteFtsBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="BM25 ranking", status=Status.active),
        Node(path="b.md", title="Vector retrieval", status=Status.active),
        Node(path="c.md", title="Unrelated", status=Status.active),
    ]
    bodies = {
        "a.md": "BM25 ranking and lexical search",
        "b.md": "vector retrieval using cosine distance",
        "c.md": "nothing matching here at all",
    }
    be.index(nodes, bodies)
    results = [p for p, _ in be.search("BM25 vector", statuses=None, limit=10)]
    assert "a.md" in results
    assert "b.md" in results


def test_search_ranks_and_filters_status(tmp_path: Path):
    be = SqliteFtsBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="Rolling reader state", status=Status.active),
        Node(path="b.md", title="Reader state old", status=Status.retired),
        Node(path="c.md", title="Unrelated", status=Status.active),
    ]
    bodies = {
        "a.md": "rolling reader state design active",
        "b.md": "reader state superseded",
        "c.md": "nothing here",
    }
    be.index(nodes, bodies)

    all_hits = [p for p, _ in be.search("reader state", statuses=None, limit=10)]
    assert "a.md" in all_hits
    assert "b.md" in all_hits

    active_only = [p for p, _ in be.search("reader state", statuses=["active"], limit=10)]
    assert "a.md" in active_only
    assert "b.md" not in active_only


def test_search_and_index_are_thread_safe(tmp_path: Path) -> None:
    be = SqliteFtsBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="Rolling reader state", status=Status.active),
        Node(path="b.md", title="Vector retrieval", status=Status.active),
    ]
    bodies = {
        "a.md": "rolling reader state design active",
        "b.md": "vector retrieval using cosine distance",
    }
    be.index(nodes, bodies)

    errors: list[Exception] = []

    def reader() -> None:
        for _ in range(25):
            try:
                be.search("reader state", statuses=None, limit=10)
            except Exception as exc:
                errors.append(exc)

    def writer() -> None:
        for _ in range(10):
            try:
                be.index(nodes, bodies)
            except Exception as exc:
                errors.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(4)]
    threads.append(threading.Thread(target=writer))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, f"Thread errors: {errors}"


# --- RetrievalReport: SqliteFtsBackend always reports lexical, no degradation ---


def test_sqlite_fts_search_with_report_is_lexical_undegraded(tmp_path: Path) -> None:
    be = SqliteFtsBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Rolling reader state", status=Status.active)]
    bodies = {"a.md": "rolling reader state design active"}
    be.index(nodes, bodies)

    rows, report = be.search_with_report("reader state", statuses=None, limit=10)

    assert [p for p, _ in rows] == ["a.md"]
    assert report == RetrievalReport("lexical", degraded=False)


@pytest.mark.parametrize(
    ("degraded", "reason"),
    [(True, None), (True, ""), (True, "   "), (False, "unexpected fallback")],
)
def test_retrieval_report_rejects_an_ambiguous_degradation_state(
    degraded: bool, reason: str | None
) -> None:
    with pytest.raises(ValueError):
        RetrievalReport("lexical", degraded=degraded, degraded_reason=reason)


# --- RetrievalReport: HybridBackend reports which path served the ranking ---


def _indexed_without_vectors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HybridBackend:
    """A HybridBackend indexed while embeddings were unavailable, so no vectors exist."""
    pytest.importorskip("sqlite_vec")
    from agent_practice_docs.semantic.embedding import embed

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: False)
    be.index(nodes, bodies)
    return be


def test_hybrid_search_with_report_reason_embeddings_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    be = _indexed_without_vectors(tmp_path, monkeypatch)

    rows, report = be.search_with_report("reader state", statuses=None, limit=10)

    assert [p for p, _ in rows] == ["a.md"]  # BM25 still serves the query
    assert report == RetrievalReport(
        "lexical", degraded=True, degraded_reason="embeddings unavailable"
    )


def _succeed_with(vec: list[float]) -> Callable[[str], list[float]]:
    """A fake ``embed_query`` that returns ``vec`` for every query."""

    def embed_query(_query: str) -> list[float]:
        return vec

    return embed_query


def _embed_documents_with(vec: list[float]) -> Callable[[list[str]], list[list[float]]]:
    """A fake ``embed_documents`` that returns ``vec`` for every input text."""

    def embed_documents(texts: list[str]) -> list[list[float]]:
        return [vec[:] for _text in texts]

    return embed_documents


def test_hybrid_search_with_report_reason_vector_matched_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    be = _indexed_without_vectors(tmp_path, monkeypatch)  # chunks_vec stays empty

    fake_vec = [1.0] + [0.0] * (embed.DIM - 1)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "embed_query", _succeed_with(fake_vec))

    rows, report = be.search_with_report("reader state", statuses=None, limit=10)

    assert [p for p, _ in rows] == ["a.md"]  # BM25 still serves the query
    assert report == RetrievalReport(
        "lexical", degraded=True, degraded_reason="vector search matched no chunks"
    )


def test_hybrid_search_with_report_success_is_hybrid_undegraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from agent_practice_docs.semantic.embedding import embed

    fake_vec = [1.0] + [0.0] * (embed.DIM - 1)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "embed_documents", _embed_documents_with(fake_vec))
    monkeypatch.setattr(embed, "embed_query", _succeed_with(fake_vec))

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}
    be.index(nodes, bodies)

    rows, report = be.search_with_report("reader state", statuses=None, limit=10)

    assert [p for p, _ in rows] == ["a.md"]
    assert report == RetrievalReport("hybrid", degraded=False)


def test_two_hybrid_backends_report_their_own_reason_not_the_process_global(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each backend's returned report reflects its own degradation.

    embed.last_serving_fallback() is one process-global overwritten by whichever backend
    searched most recently; the per-call report returned to the FIRST caller must stay
    correct even after a second, differently-degraded backend runs afterward.
    """
    pytest.importorskip("sqlite_vec")
    from agent_practice_docs.semantic.embedding import embed

    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}
    (tmp_path / "repo1").mkdir()
    (tmp_path / "repo2").mkdir()

    # Backend 1 degrades because embeddings are unavailable.
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: False)
    be1 = HybridBackend(tmp_path / "repo1" / "idx.db")
    be1.index(nodes, bodies)
    rows1, report1 = be1.search_with_report("reader state", statuses=None, limit=10)

    # Backend 2 degrades for an unrelated reason: the query embed call itself fails.
    def raise_embed_query(_query: str) -> list[float]:
        raise RuntimeError("daemon unreachable")

    fake_vec = [1.0] + [0.0] * (embed.DIM - 1)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "embed_documents", _embed_documents_with(fake_vec))
    be2 = HybridBackend(tmp_path / "repo2" / "idx.db")
    be2.index(nodes, bodies)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_query", raise_embed_query)
    rows2, report2 = be2.search_with_report("reader state", statuses=None, limit=10)

    assert report1 == RetrievalReport(
        "lexical", degraded=True, degraded_reason="embeddings unavailable"
    )
    assert report2 == RetrievalReport(
        "lexical", degraded=True, degraded_reason="daemon unreachable"
    )
    assert report1.degraded_reason != report2.degraded_reason

    # The global now reflects backend2's run; backend1's already-returned report, captured
    # before backend2 ever searched, is untouched by it.
    assert embed.last_serving_fallback() == "daemon unreachable"
    assert report1.degraded_reason != embed.last_serving_fallback()
    assert rows1
    assert rows2
