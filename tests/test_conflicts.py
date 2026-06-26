from __future__ import annotations

from docgraph.model import FieldConflict, Node


def test_field_conflict_model_fields():
    c = FieldConflict(field="status", agent_index="draft", frontmatter="implemented")
    assert (c.field, c.agent_index, c.frontmatter) == ("status", "draft", "implemented")


def test_node_field_conflicts_defaults_empty_and_serializes():
    node = Node(path="docs/a.md")
    assert node.field_conflicts == []
    node2 = Node(path="docs/a.md", field_conflicts=[c_status()])
    dumped = node2.model_dump(mode="json")
    assert dumped["field_conflicts"][0]["field"] == "status"


def c_status() -> FieldConflict:
    return FieldConflict(field="status", agent_index="draft", frontmatter="implemented")
