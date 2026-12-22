import json

from agent_practice_docs.core.model import Edge, EdgeKind, Node
from agent_practice_docs.index.export import to_dot, to_json, to_mermaid
from agent_practice_docs.index.graph import Graph


def _g():
    return Graph(
        [Node(path="a.md"), Node(path="b.md")],
        [Edge(src="a.md", dst="b.md", kind=EdgeKind.refers_to)],
    )


def test_json_round_trip():
    data = json.loads(to_json(_g()))
    assert {"path": "a.md"} in [{"path": n["path"]} for n in data["nodes"]]
    assert {"src": "a.md", "dst": "b.md"} in [
        {"src": e["src"], "dst": e["dst"]} for e in data["edges"]
    ]


def test_dot_and_mermaid_contain_edge():
    assert '"a.md" -> "b.md"' in to_dot(_g())
    mermaid = to_mermaid(_g())
    # Paths must appear as quoted labels, never as bare node ids.
    assert '"a.md"' in mermaid
    assert "a.md --> b.md" not in mermaid


def test_unresolved_edges_excluded():
    """Unresolved edges must be absent from all three export formats."""
    g = Graph(
        [Node(path="docs/a.md"), Node(path="docs/b.md"), Node(path="docs/c.md")],
        [
            Edge(src="docs/a.md", dst="docs/b.md", kind=EdgeKind.refers_to, resolved=True),
            Edge(src="docs/a.md", dst="docs/c.md", kind=EdgeKind.refers_to, resolved=False),
        ],
    )

    # JSON: resolved target present, unresolved target absent.
    data = json.loads(to_json(g))
    edge_dsts = [e["dst"] for e in data["edges"]]
    assert "docs/b.md" in edge_dsts
    assert "docs/c.md" not in edge_dsts

    # DOT: resolved edge present, unresolved edge absent.
    dot = to_dot(g)
    assert '"docs/b.md"' in dot
    assert '"docs/c.md"' not in dot

    # Mermaid: resolved edge present as quoted label; unresolved target absent.
    mermaid = to_mermaid(g)
    assert '"docs/a.md"' in mermaid
    assert '"docs/b.md"' in mermaid
    assert '"docs/c.md"' not in mermaid


def test_export_respects_limit_and_reports_truncation() -> None:
    import pytest

    g = Graph(
        [Node(path="a.md"), Node(path="b.md"), Node(path="c.md"), Node(path="d.md")],
        [
            Edge(src="a.md", dst="b.md", kind=EdgeKind.refers_to),
            Edge(src="a.md", dst="c.md", kind=EdgeKind.refers_to),
            Edge(src="b.md", dst="d.md", kind=EdgeKind.refers_to),
        ],
    )
    bounded = json.loads(to_json(g, limit=2))
    assert bounded["nodes"] == [{"path": "a.md"}, {"path": "b.md"}]
    assert bounded["edges"] == [{"dst": "b.md", "src": "a.md"}, {"dst": "c.md", "src": "a.md"}]
    assert bounded["total_nodes"] == 4
    assert bounded["total_edges"] == 3
    assert bounded["truncated"] is True
    assert bounded["truncated_nodes"] == 2
    assert bounded["truncated_edges"] == 1

    full = json.loads(to_json(g, limit=0))
    assert len(full["nodes"]) == 4
    assert len(full["edges"]) == 3
    assert full["truncated"] is False
    assert full["truncated_nodes"] == 0
    assert full["truncated_edges"] == 0

    assert "truncated 1 of 3 edges" in to_dot(g, limit=2)
    assert "truncated 1 of 3 edges" in to_mermaid(g, limit=2)
    assert "truncated" not in to_dot(g, limit=0)
    assert "truncated" not in to_mermaid(g, limit=0)

    with pytest.raises(ValueError, match="limit must be >= 0"):
        to_json(g, limit=-1)
