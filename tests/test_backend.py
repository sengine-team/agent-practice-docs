import threading
from pathlib import Path

from docgraph.backend import SqliteFtsBackend, fts5_available, fts_query
from docgraph.model import Node, Status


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
    assert "a.md" in all_hits and "b.md" in all_hits

    active_only = [p for p, _ in be.search("reader state", statuses=["active"], limit=10)]
    assert "a.md" in active_only and "b.md" not in active_only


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
