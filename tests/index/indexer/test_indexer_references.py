"""How build_index resolves evidence tokens, non-Markdown references and the reference_edges flag."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.index.indexer import (
    BuildOptions,
    build_index,
)
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from pathlib import Path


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


def test_evidence_wrapped_multi_target_backtick_list_extracts_all_paths(
    tmp_path: Path,
) -> None:
    """A wrapped, semicolon-separated, backtick-quoted Evidence list resolves every
    path-shaped backtick span and ignores non-path backtick spans (symbol/rule
    names) even when they carry a trailing parenthetical annotation."""
    make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Evidence:** `src/agent_practice_docs/model.py` (`Kind`/`Level` enums);\n"
                "  `src/agent_practice_docs/checks.py` (`missing_section` finding, 176-204);\n"
                "  `src/agent_practice_docs/index/conflicts.py` (`CONFLICT_FIELDS`).\n"
            ),
            "src/agent_practice_docs/model.py": "x = 1\n",
            "src/agent_practice_docs/checks.py": "x = 1\n",
            "src/agent_practice_docs/index/conflicts.py": "x = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/specs/a.md"]
    assert node.parse_warnings == []
    evid = {
        e.dst for e in idx.graph.edges if e.kind is EdgeKind.evidence and e.src == "docs/specs/a.md"
    }
    assert evid == {
        "src/agent_practice_docs/model.py",
        "src/agent_practice_docs/checks.py",
        "src/agent_practice_docs/index/conflicts.py",
    }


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


# ---------------------------------------------------------------------------
# reference_edges flag
# ---------------------------------------------------------------------------


def test_reference_edges_false_omits_non_md_edges(tmp_path: Path) -> None:
    """With reference_edges=False, no refers_to edges from code sources are built."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "docs/b.md": "# B\n\nSee [A](a.md).\n",
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db", BuildOptions(reference_edges=False))

    # No edge whose src is the code file
    code_edges = [e for e in idx.graph.edges if e.src == "src/x.py"]
    assert code_edges == [], f"Expected no code-source edges; got {code_edges}"


def test_reference_edges_false_preserves_markdown_link_edges(tmp_path: Path) -> None:
    """Markdown refers_to edges are unaffected by reference_edges=False."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "docs/b.md": "# B\n\nSee [A](a.md).\n",
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db", BuildOptions(reference_edges=False))

    md_edges = [
        e
        for e in idx.graph.edges
        if e.kind is EdgeKind.refers_to and e.src == "docs/b.md" and e.dst == "docs/a.md"
    ]
    assert len(md_edges) == 1, f"Expected one markdown refers_to edge; got {md_edges}"
    assert md_edges[0].resolved is True


def test_reference_edges_false_code_only_doc_is_orphan(tmp_path: Path) -> None:
    """A doc referenced only from code becomes an orphan when reference_edges=False."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",  # only mentioned from code, no markdown link
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db", BuildOptions(reference_edges=False))

    orphans = idx.graph.orphans(exempt=set())
    assert "docs/a.md" in orphans, f"Expected docs/a.md to be an orphan; orphans={orphans}"


def test_reference_edges_recorded_on_index(tmp_path: Path) -> None:
    """Index.reference_edges records the value passed to build_index."""
    make_git_repo(tmp_path, {"docs/a.md": "# A\n"})

    idx_false = build_index(
        tmp_path, Config(), tmp_path / "false.db", BuildOptions(reference_edges=False)
    )
    idx_true = build_index(
        tmp_path, Config(), tmp_path / "true.db", BuildOptions(reference_edges=True)
    )

    assert idx_false.reference_edges is False
    assert idx_true.reference_edges is True


def test_reference_edges_default_true_unchanged(tmp_path: Path) -> None:
    """The default (reference_edges=True) preserves existing behaviour: code edges are built."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db")

    code_edges = [
        e
        for e in idx.graph.edges
        if e.kind is EdgeKind.refers_to and e.src == "src/x.py" and e.dst == "docs/a.md"
    ]
    assert len(code_edges) == 1, f"Expected one code-source edge with default; got {code_edges}"
    assert idx.reference_edges is True
