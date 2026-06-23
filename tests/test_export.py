import json

from docgraph.export import to_dot, to_json, to_mermaid
from docgraph.graph import Graph
from docgraph.model import Edge, EdgeKind, Node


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
    assert "a.md" in to_mermaid(_g())
