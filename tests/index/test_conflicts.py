from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import FieldConflict, Node
from agent_practice_docs.index.conflicts import CONFLICT_FIELDS, detect_field_conflicts
from agent_practice_docs.index.indexer import build_index
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from pathlib import Path


def c_status() -> FieldConflict:
    return FieldConflict(field="status", agent_index="draft", frontmatter="implemented")


def _fields(conflicts: list[FieldConflict]) -> set[str]:
    return {c.field for c in conflicts}


def test_field_conflict_model_fields():
    c = FieldConflict(field="status", agent_index="draft", frontmatter="implemented")
    assert (c.field, c.agent_index, c.frontmatter) == ("status", "draft", "implemented")


def test_node_field_conflicts_defaults_empty_and_serializes():
    node = Node(path="docs/a.md")
    assert node.field_conflicts == []
    node2 = Node(path="docs/a.md", field_conflicts=[c_status()])
    dumped = node2.model_dump(mode="json")
    assert dumped["field_conflicts"][0]["field"] == "status"


def test_status_conflict_detected_case_insensitive():
    # stale capitalized Agent Index vs frontmatter — must still conflict
    assert _fields(detect_field_conflicts({"status": "Draft"}, {"status": "implemented"})) == {
        "status"
    }


def test_status_same_value_differing_case_is_not_a_conflict():
    assert detect_field_conflicts({"status": "Draft"}, {"status": "draft"}) == []


def test_no_conflict_when_field_declared_on_one_side_only():
    assert detect_field_conflicts({"status": "draft"}, {}) == []
    assert detect_field_conflicts({}, {"status": "draft"}) == []


def test_none_inputs_yield_no_conflicts():
    assert detect_field_conflicts(None, {"status": "draft"}) == []
    assert detect_field_conflicts({"status": "draft"}, None) == []


def test_dead_status_pair_is_suppressed():
    # retirement writer leaves frontmatter stale on purpose
    assert detect_field_conflicts({"status": "retired"}, {"status": "implemented"}) == []
    assert detect_field_conflicts({"status": "implemented"}, {"status": "superseded"}) == []


def test_abandoned_status_pair_is_suppressed():
    assert detect_field_conflicts({"status": "abandoned"}, {"status": "implemented"}) == []
    assert detect_field_conflicts({"status": "implemented"}, {"status": "abandoned"}) == []


def test_both_unparseable_but_different_still_flagged():
    assert _fields(detect_field_conflicts({"status": "wip"}, {"status": "in-progress"})) == {
        "status"
    }


def test_level_range_equals_comma_form_no_conflict():
    assert detect_field_conflicts({"level": "C1-C2"}, {"level": "C1, C2"}) == []


def test_level_inverted_range_no_conflict():
    assert detect_field_conflicts({"level": "C2-C1"}, {"level": "C1-C2"}) == []


def test_level_different_sets_conflict():
    assert _fields(detect_field_conflicts({"level": "C1"}, {"level": "C1-C2"})) == {"level"}


def test_kind_conflict():
    assert _fields(detect_field_conflicts({"kind": "spec"}, {"kind": "plan"})) == {"kind"}


def test_last_verified_same_date_no_conflict():
    assert (
        detect_field_conflicts({"last_verified": "2026-06-26"}, {"last_verified": "2026-06-26"})
        == []
    )


def test_last_verified_same_date_different_format_no_conflict():
    out = detect_field_conflicts(
        {"last_verified": "2026-06-26"}, {"last_verified": "2026-06-26T00:00:00"}
    )
    assert out == []


def test_last_verified_date_vs_datetime_conflicts():
    out = detect_field_conflicts(
        {"last_verified": "2026-06-26"}, {"last_verified": "2027-01-01T00:00:00"}
    )
    assert _fields(out) == {"last_verified"}


def test_owner_and_search_terms_are_not_detected():
    out = detect_field_conflicts(
        {"owner": "alice", "search_terms": "a, b"},
        {"owner": "bob", "search_terms": "x, y"},
    )
    assert out == []
    assert "owner" not in CONFLICT_FIELDS
    assert "search_terms" not in CONFLICT_FIELDS


def test_audience_is_a_conflict_field():
    assert "audience" in CONFLICT_FIELDS


def test_audience_conflict_detected():
    assert _fields(detect_field_conflicts({"audience": "how-to"}, {"audience": "reference"})) == {
        "audience"
    }


def test_audience_same_value_differing_case_is_not_a_conflict():
    assert detect_field_conflicts({"audience": "How-To"}, {"audience": "how-to"}) == []


def test_multiple_conflicts_returned_in_field_order():
    out = detect_field_conflicts(
        {"status": "draft", "kind": "spec"}, {"status": "implemented", "kind": "plan"}
    )
    assert [c.field for c in out] == ["status", "kind"]


_CONFLICT_DOC = "---\nStatus: implemented\n---\n\n# A\n\n## Agent Index\n\n- **Status:** draft\n"


def test_indexer_populates_field_conflicts(tmp_path: Path):
    repo = make_git_repo(tmp_path, {"docs/a.md": _CONFLICT_DOC})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]
    assert [c.field for c in node.field_conflicts] == ["status"]
    assert any(w.startswith("conflict:status") for w in node.parse_warnings)
