from __future__ import annotations

from datetime import date

from agent_practice_docs.core.model import Edge, EdgeKind, Kind, Level, Node, Provenance, Status


def test_kind_includes_issue_and_decision() -> None:
    assert Kind.issue.value == "issue"
    assert Kind.decision.value == "decision"


def test_node_defaults_and_enums():
    n = Node(path="docs/a.md", kind=Kind.spec, level=Level.I1, status=Status.active)
    assert n.provenance is Provenance.declared
    assert n.secondary_levels == []
    assert n.kind is not None
    assert n.kind.value == "spec"


def test_node_accepts_inferred_provenance_and_dates():
    n = Node(path="docs/a.md", provenance=Provenance.inferred, last_verified=date(2026, 1, 1))
    assert n.provenance is Provenance.inferred
    assert n.last_verified == date(2026, 1, 1)


def test_node_audience_defaults_to_none_and_accepts_a_value():
    n = Node(path="docs/a.md")
    assert n.audience is None
    n2 = Node(path="docs/a.md", audience="how-to")
    assert n2.audience == "how-to"


def test_edge_refers_to_round_trip():
    e = Edge(src="docs/a.md", dst="docs/b.md", kind=EdgeKind.refers_to, source_line=12)
    assert e.resolved is True
    assert e.kind is EdgeKind.refers_to
