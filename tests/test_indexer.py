from pathlib import Path

from docgraph.config import Config
from docgraph.indexer import build_index
from docgraph.model import EdgeKind
from tests.conftest import make_git_repo


def test_build_index_resolves_and_infers(tmp_path: Path):
    make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": "# A\n\nSee [b](b.md#known).\n",
            "docs/specs/b.md": "# B\n\n## Known\n",
        },
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    a = idx.graph.nodes["docs/specs/a.md"]
    assert a.kind is not None
    assert a.kind.value == "spec"  # inferred from specs/ path
    assert a.provenance.value == "inferred"

    out = idx.graph.neighbors("docs/specs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "docs/specs/b.md"
    assert edge.resolved is True  # b.md#known exists with a "Known" heading


def test_unresolved_link_marked_dangling(tmp_path: Path):
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\n[gone](nope.md)\n"})
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    assert idx.graph.dangling()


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

    from docgraph.model import Status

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
                "---\n"
                "Owner: CT\n"
                "Search terms: migration, docgraph hardening\n"
                "---\n"
                "# A\n"
            )
        },
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]

    assert node.owner == "CT"
    assert node.search_terms == ["migration", "docgraph hardening"]


def test_declared_status_without_last_verified_uses_git_date(tmp_path: Path):
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "---\n"
                "Status: active\n"
                "---\n"
                "# A\n"
            )
        },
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
