from agent_practice_docs.core.model import Edge, EdgeKind, Node
from agent_practice_docs.index.graph import Graph


def _g():
    nodes = [Node(path=p) for p in ("a.md", "b.md", "c.md")]
    edges = [
        Edge(src="a.md", dst="b.md", kind=EdgeKind.refers_to),
        Edge(src="b.md", dst="c.md", kind=EdgeKind.refers_to),
        Edge(src="a.md", dst="missing.md", kind=EdgeKind.refers_to, resolved=False),
    ]
    return Graph(nodes, edges)


def test_reverse_edges_give_backlinks():
    g = _g()
    back = g.neighbors("b.md", edge_kinds=[EdgeKind.referred_by])
    assert [e.dst for e in back] == ["a.md"]


def test_depth_walk():
    g = _g()
    out = g.neighbors("a.md", edge_kinds=[EdgeKind.refers_to], direction="out", depth=2)
    dsts = {e.dst for e in out}
    assert "b.md" in dsts
    assert "c.md" in dsts


def test_dangling_and_orphans():
    g = _g()
    assert [e.dst for e in g.dangling()] == ["missing.md"]
    assert g.orphans(exempt=set()) == ["a.md"]


def test_cycle_detection():
    nodes = [Node(path=p) for p in ("x.md", "y.md")]
    edges = [
        Edge(src="x.md", dst="y.md", kind=EdgeKind.supersedes),
        Edge(src="y.md", dst="x.md", kind=EdgeKind.supersedes),
    ]
    g = Graph(nodes, edges)
    assert g.cycles([EdgeKind.supersedes])
