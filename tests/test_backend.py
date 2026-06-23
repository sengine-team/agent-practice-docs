from docgraph.backend import SqliteFtsBackend, fts5_available
from docgraph.model import Node, Status


def test_fts5_available():
    assert fts5_available() is True


def test_search_ranks_and_filters_status(tmp_path):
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

    active_only = [
        p for p, _ in be.search("reader state", statuses=["active"], limit=10)
    ]
    assert "a.md" in active_only and "b.md" not in active_only
