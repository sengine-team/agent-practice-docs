"""How build_index coerces kinds and merges agent-index and frontmatter metadata."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.index.indexer import build_index
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from pathlib import Path


def test_annotated_agent_index_coerces(tmp_path: Path):
    make_git_repo(
        tmp_path,
        {
            "docs/x.md": (
                "# X\n\n## Agent Index\n\n"
                "- **Kind:** spec\n"
                "- **Status:** draft\n"
                "- **Level:** I0-I2 (intent to component design)\n"
            ),
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    n = idx.graph.nodes["docs/x.md"]
    assert n.kind is not None
    assert n.kind.value == "spec"
    assert n.provenance.value == "declared"
    assert n.level is not None
    assert n.level.value == "I0"
    assert [lv.value for lv in n.secondary_levels] == ["I1", "I2"]
    assert n.parse_warnings == []


def test_issue_kind_coerces_without_warning(tmp_path: Path) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/issues/a.md": (
                "# Issue\n\n## Agent Index\n\n"
                "- **Kind:** issue\n"
                "- **Status:** active\n"
                "- **Level:** I1\n"
            ),
        },
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/issues/a.md"]

    assert node.kind is not None
    assert node.kind.value == "issue"
    assert not any("kind:" in warning for warning in node.parse_warnings)


def test_decision_kind_coerces_without_warning(tmp_path: Path) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/decisions/a.md": (
                "# Decision\n\n## Agent Index\n\n"
                "- **Kind:** decision\n"
                "- **Status:** active\n"
                "- **Level:** I1\n"
            ),
        },
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/decisions/a.md"]

    assert node.kind is not None
    assert node.kind.value == "decision"
    assert not any("kind:" in warning for warning in node.parse_warnings)


def test_issue_and_decision_paths_infer_first_class_kinds(tmp_path: Path) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/issues/open.md": "# Open issue\n",
            "docs/decisions/adr.md": "# Decision record\n",
        },
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")

    issue = idx.graph.nodes["docs/issues/open.md"]
    decision = idx.graph.nodes["docs/decisions/adr.md"]
    assert issue.kind is not None
    assert issue.kind.value == "issue"
    assert issue.status is not None
    assert issue.status.value == "active"
    assert decision.kind is not None
    assert decision.kind.value == "decision"
    assert decision.status is not None
    assert decision.status.value == "active"


def test_inverted_level_range_emits_warning(tmp_path: Path):
    """A node with Level: I2-I0 (inverted range) should get a parse_warning (cleanup C3)."""
    make_git_repo(
        tmp_path,
        {
            "docs/inv.md": (
                "# Inv\n\n## Agent Index\n\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Level:** I2-I0\n"
            ),
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    n = idx.graph.nodes["docs/inv.md"]
    assert any("inverted range" in w for w in n.parse_warnings), (
        f"Expected inverted range warning; got {n.parse_warnings}"
    )


def test_agent_index_overrides_metadata_per_field(tmp_path: Path):
    from datetime import date

    from agent_practice_docs.core.model import Status

    make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "---\n"
                "Status: draft\n"
                "Last verified: 2026-01-01\n"
                "---\n"
                "# A\n\n"
                "## Agent Index\n"
                "- **Status:** active\n"
            )
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]
    assert node.status is Status.active
    assert node.last_verified == date(2026, 1, 1)


def test_metadata_owner_and_search_terms_flow_to_node(tmp_path: Path):
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "---\nOwner: CT\nSearch terms: migration, agent-practice-docs hardening\n---\n# A\n"
            )
        },
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]

    assert node.owner == "CT"
    assert node.search_terms == ["migration", "agent-practice-docs hardening"]


def test_agent_index_audience_promotes_to_node(tmp_path: Path):
    make_git_repo(
        tmp_path,
        {"docs/a.md": ("# A\n\n## Agent Index\n- **Audience:** how-to\n")},
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]
    assert node.audience == "how-to"


def test_agent_index_audience_overrides_frontmatter(tmp_path: Path):
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "---\nAudience: reference\n---\n# A\n\n## Agent Index\n- **Audience:** how-to\n"
            )
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]
    assert node.audience == "how-to"


def test_absent_audience_is_none_with_no_parse_warning(tmp_path: Path):
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\nplain doc, no agent index\n"})
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]
    assert node.audience is None
    assert not any("audience" in w for w in node.parse_warnings)


def test_declared_status_without_last_verified_uses_git_date(tmp_path: Path):
    make_git_repo(
        tmp_path,
        {"docs/a.md": ("---\nStatus: active\n---\n# A\n")},
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]

    assert node.provenance.value == "declared"
    assert node.last_verified is not None


def test_multiword_convention_edge_key_is_used(tmp_path: Path) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Promotes to:** [B](b.md)\n"
            ),
            "docs/b.md": "# B\n",
        },
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    assert any(
        edge.kind is EdgeKind.promotes_to and edge.src == "docs/a.md" and edge.dst == "docs/b.md"
        for edge in idx.graph.edges
    )
