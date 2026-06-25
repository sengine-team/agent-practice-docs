from pathlib import Path

import pytest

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
        {"docs/a.md": ("---\nOwner: CT\nSearch terms: migration, docgraph hardening\n---\n# A\n")},
    )

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]

    assert node.owner == "CT"
    assert node.search_terms == ["migration", "docgraph hardening"]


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


def test_evidence_relative_token_resolves_source_relative(tmp_path: Path) -> None:
    """A ./ or ../ evidence token resolves SOURCE-relative, not repo-root-relative."""
    make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Evidence:** ../b.md\n"
            ),
            "docs/b.md": "# B\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    evid = [
        e for e in idx.graph.edges if e.kind is EdgeKind.evidence and e.src == "docs/specs/a.md"
    ]
    assert len(evid) == 1
    assert evid[0].dst == "docs/b.md"
    assert evid[0].resolved is True
    assert evid[0].external is True


def test_evidence_bare_token_resolves_repo_root_first(tmp_path: Path) -> None:
    """A bare evidence token resolves REPO-ROOT-first (may target non-doc source)."""
    make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Evidence:** src/x.py\n"
            ),
            "src/x.py": "x = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    evid = [
        e for e in idx.graph.edges if e.kind is EdgeKind.evidence and e.src == "docs/specs/a.md"
    ]
    assert len(evid) == 1
    assert evid[0].dst == "src/x.py"
    assert evid[0].resolved is True
    assert evid[0].external is True


def test_evidence_bare_token_collision_prefers_repo_root(tmp_path: Path) -> None:
    """When both a source-relative and a repo-root file exist, bare prefers repo-root."""
    make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Evidence:** [config](config.py)\n"
            ),
            "docs/specs/config.py": "source_relative = 1\n",
            "config.py": "repo_root = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    evid = [
        e for e in idx.graph.edges if e.kind is EdgeKind.evidence and e.src == "docs/specs/a.md"
    ]
    assert len(evid) == 1
    assert evid[0].dst == "config.py"  # repo-root wins over docs/specs/config.py
    assert evid[0].resolved is True


def test_evidence_leading_slash_token_resolves_repo_root(tmp_path: Path) -> None:
    """A leading-/ evidence token is REPO-ROOT-relative (strip the /), not //malformed."""
    make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Evidence:** /src/x.py\n"
            ),
            "src/x.py": "x = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    evid = [
        e for e in idx.graph.edges if e.kind is EdgeKind.evidence and e.src == "docs/specs/a.md"
    ]
    assert len(evid) == 1
    assert evid[0].dst == "src/x.py"  # repo-root-relative, never //src/x.py
    assert evid[0].resolved is True
    assert evid[0].external is True


def test_evidence_leading_slash_token_cannot_escape_repo(tmp_path: Path) -> None:
    """A leading-/ token with internal .. is clamped at the repo root, never escapes."""
    make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Evidence:** /../../etc/passwd\n"
            ),
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    evid = [
        e for e in idx.graph.edges if e.kind is EdgeKind.evidence and e.src == "docs/specs/a.md"
    ]
    assert len(evid) == 1
    # The .. segments are clamped at the repo root: the dst stays in-repo and the
    # existence probe never reaches outside repo_root.
    assert not evid[0].dst.startswith("..")
    assert ".." not in evid[0].dst.split("/")
    assert evid[0].dst == "etc/passwd"
    assert evid[0].resolved is False  # no such file inside the repo


def test_non_md_reference_creates_resolved_edge_and_referred_by(tmp_path: Path) -> None:
    """A code file's `# Doc:` mention becomes a resolved refers_to + referred_by."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\n## Data flow\n",
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db")

    fwd = [
        e
        for e in idx.graph.edges
        if e.kind is EdgeKind.refers_to and e.src == "src/x.py" and e.dst == "docs/a.md"
    ]
    assert len(fwd) == 1
    assert fwd[0].resolved is True
    assert fwd[0].source_line == 1

    # The non-md source is an edge endpoint, never a graph node.
    assert "src/x.py" not in idx.graph.nodes

    referred = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.referred_by], direction="in")
    assert any(e.dst == "src/x.py" for e in referred)


def test_non_md_reference_resolves_valid_anchor(tmp_path: Path) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\n## Data flow\n",
            "src/x.py": "# Doc: docs/a.md#data-flow\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db")
    fwd = [e for e in idx.graph.edges if e.src == "src/x.py" and e.dst == "docs/a.md"]
    assert len(fwd) == 1
    assert fwd[0].anchor == "data-flow"
    assert fwd[0].resolved is True


def test_non_md_reference_bad_anchor_produces_no_edge(tmp_path: Path) -> None:
    """A known doc with an unknown anchor must NOT produce an unresolved edge."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",  # no 'missing' heading
            "src/x.py": "# Doc: docs/a.md#missing\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db")
    assert not any(e.src == "src/x.py" for e in idx.graph.edges)
    assert idx.graph.dangling() == []


def test_build_index_reraises_semantic_daemon_error_in_forced_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def raise_embed_documents(_texts: list[str]) -> list[list[float]] | None:
        raise embed.SemanticDaemonError("daemon failed")

    monkeypatch.setattr(embed, "embed_documents", raise_embed_documents)
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\nreader state design\n"})

    with pytest.raises(embed.SemanticDaemonError):
        build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=True)


def test_build_index_non_forced_hybrid_failure_falls_back_to_fts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed, hybrid
    from docgraph.backend import SqliteFtsBackend

    class FailingHybridBackend:
        def __init__(self, _db_path: Path) -> None:
            raise RuntimeError("hybrid unavailable")

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(hybrid, "HybridBackend", FailingHybridBackend)
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\nreader state design\n"})

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=True)

    assert isinstance(idx.backend, SqliteFtsBackend)
