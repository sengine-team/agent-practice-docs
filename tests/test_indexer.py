from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import agent_practice_docs.index.indexer as _idx_mod
from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.workflows.documents.checks import list_issues
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from agent_practice_docs.core.parse import ParsedDoc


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


def test_body_link_to_existing_non_md_file_resolves(tmp_path: Path) -> None:
    """A doc link to a non-markdown file that exists on disk is not dangling."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nSee [setup](../shell/setup-plugins.sh).\n",
            "shell/setup-plugins.sh": "#!/bin/sh\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "shell/setup-plugins.sh"
    assert edge.resolved is True
    assert idx.graph.dangling() == []


def test_body_link_to_missing_non_md_file_is_dangling(tmp_path: Path) -> None:
    """A doc link to a non-markdown file that does not exist stays dangling."""
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\nSee [setup](../shell/missing.sh).\n"})
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "shell/missing.sh"
    assert edge.resolved is False
    assert idx.graph.dangling()


def test_body_link_to_out_of_scope_md_file_resolves(tmp_path: Path) -> None:
    """A doc link to an existing markdown file outside the indexing roots resolves."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nSee [other](../notes/b.md).\n",
            "notes/b.md": "# B\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "notes/b.md"
    assert edge.resolved is True
    assert idx.graph.dangling() == []


def test_body_link_to_md_file_not_matching_include_resolves(tmp_path: Path) -> None:
    """A link to an existing md file the include patterns never match resolves.

    Mirrors the live case: a root README linking into a vendored tree that the
    default include patterns (root ``*.md`` + ``docs/**/*.md``) do not cover.
    """
    make_git_repo(
        tmp_path,
        {
            "README.md": "# Root\n\nSee [evals](marketplace/plugins/adv/evals/README.md).\n",
            "marketplace/plugins/adv/evals/README.md": "# Evals\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db")
    out = idx.graph.neighbors("README.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "marketplace/plugins/adv/evals/README.md"
    assert edge.resolved is True
    assert idx.graph.dangling() == []


def test_body_link_to_in_scope_but_unindexed_md_file_is_dangling(tmp_path: Path) -> None:
    """A link to an in-scope md file missing from the index stays dangling.

    A gitignored file under the indexing roots matches the include patterns
    but is never discovered in git mode; the link keeps flagging.
    """
    make_git_repo(
        tmp_path,
        {
            ".gitignore": "docs/gen.md\n",
            "docs/a.md": "# A\n\nSee [gen](gen.md).\n",
            "docs/gen.md": "# Generated\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "docs/gen.md"
    assert edge.resolved is False
    assert idx.graph.dangling()


def test_body_link_to_ignore_marker_md_file_resolves(tmp_path: Path) -> None:
    """A link to an existing md file that opted out via the ignore marker resolves."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nSee [scratch](scratch.md).\n",
            "docs/scratch.md": "<!-- agent-practice-docs: ignore -->\n\nscratch notes\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "docs/scratch.md"
    assert edge.resolved is True
    assert idx.graph.dangling() == []


def test_body_link_to_out_of_scope_md_file_with_anchor_is_dangling(tmp_path: Path) -> None:
    """An anchor on an unindexed md target never resolves, even if the file exists."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nSee [other](../notes/b.md#section).\n",
            "notes/b.md": "# B\n\n## Section\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "notes/b.md"
    assert edge.resolved is False
    assert idx.graph.dangling()


def test_body_link_to_missing_out_of_scope_md_file_is_dangling(tmp_path: Path) -> None:
    """A link to a nonexistent md file outside the indexing roots stays dangling."""
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\nSee [other](../notes/missing.md).\n"})
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "notes/missing.md"
    assert edge.resolved is False
    assert idx.graph.dangling()


def test_body_link_to_existing_non_md_file_with_anchor_is_dangling(tmp_path: Path) -> None:
    """An anchor on a non-doc target never resolves, even if the file exists."""
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nSee [setup](../shell/setup-plugins.sh#install).\n",
            "shell/setup-plugins.sh": "#!/bin/sh\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    out = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    edge = out[0]
    assert edge.dst == "shell/setup-plugins.sh"
    assert edge.resolved is False
    assert idx.graph.dangling()


@pytest.mark.parametrize(
    ("destination", "filename"),
    [
        ("<Growth checks/a.md>", "Growth checks/a.md"),
        ("Growth%20checks/a.md", "Growth checks/a.md"),
        ("Percent%2520literal/%23note.md", "Percent%20literal/#note.md"),
        ("<Growth checks/a.md#section>", "Growth checks/a.md"),
    ],
)
def test_markdown_link_destination_decodes_once(
    tmp_path: Path, destination: str, filename: str
) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/source.md": f"# Source\n\n[x]({destination})\n",
            f"docs/{filename}": "# Target\n\n## Section\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=False)
    (edge,) = idx.graph.neighbors(
        "docs/source.md", edge_kinds=[EdgeKind.refers_to], direction="out"
    )
    assert edge.dst == f"docs/{filename}"
    assert edge.resolved is True


def test_dangling_markdown_link_reports_decoded_path(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/source.md": "# Source\n\n[x](<Growth checks/a.md>)\n"})
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=False)
    (issue,) = list_issues(idx, types=["dangling"])
    assert issue.target == "docs/Growth checks/a.md"
    assert issue.raw_target == "Growth%20checks/a.md"


@pytest.mark.parametrize("destination", ["{repo}/docs/x.md#section", "/docs/x.md#section"])
def test_body_link_to_local_absolute_or_repo_root_target(tmp_path: Path, destination: str) -> None:
    href = destination.format(repo=tmp_path)
    make_git_repo(
        tmp_path,
        {"docs/a.md": f"# A\n\n[x](<{href}>)\n", "docs/x.md": "# X\n\n## Section\n"},
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=False)
    (edge,) = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    assert edge.dst == "docs/x.md"
    assert edge.resolved is True


@pytest.mark.parametrize("suffix", ["", "#section"])
def test_body_link_to_existing_directory(tmp_path: Path, suffix: str) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": f"# A\n\n[data](baseline-data{suffix}).\n",
            "docs/baseline-data/sample.txt": "sample\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=False)
    (edge,) = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    assert edge.dst == "docs/baseline-data"
    assert edge.resolved is (suffix == "")


def test_missing_repo_root_relative_link_is_still_dangling(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\n[x](/docs/missing.md)\n"})
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=False)
    (issue,) = list_issues(idx, types=["dangling"])
    assert issue.target == "docs/missing.md"


def test_absolute_markdown_links_skip_missing_external_paths(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".nobackup").touch()
    make_git_repo(repo, {"docs/a.md": f"# A\n\n[x](<{tmp_path / 'missing.md'}>)\n"})
    idx = build_index(repo, Config(roots=["docs"]), repo / "idx.db", semantic=False)
    assert idx.graph.neighbors("docs/a.md", direction="out") == []


def test_markdown_link_to_directory_symlink_outside_repo_is_dangling(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".nobackup").touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    make_git_repo(repo, {"docs/a.md": "# A\n\n[x](data)\n"})
    (repo / "docs/data").symlink_to(outside, target_is_directory=True)
    idx = build_index(repo, Config(roots=["docs"]), repo / "idx.db", semantic=False)
    (issue,) = list_issues(idx, types=["dangling"])
    assert issue.target == "docs/data"


def test_agent_index_markdown_link_with_spaces_resolves_typed_edge(tmp_path: Path) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\n## Agent Index\n\n- **Supersedes:** [x](<Growth checks/a.md>)\n",
            "docs/Growth checks/a.md": "# Target\n",
        },
    )
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=False)
    (edge,) = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.supersedes], direction="out")
    assert edge.dst == "docs/Growth checks/a.md"
    assert edge.resolved is True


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


def test_build_index_reraises_semantic_daemon_error_in_forced_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.semantic.embedding import embed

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
    from agent_practice_docs.index.store import hybrid
    from agent_practice_docs.index.store.backend import SqliteFtsBackend
    from agent_practice_docs.semantic.embedding import embed

    class FailingHybridBackend:
        def __init__(self, _db_path: Path) -> None:
            raise RuntimeError("hybrid unavailable")

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(hybrid, "HybridBackend", FailingHybridBackend)
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\nreader state design\n"})

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", semantic=True)

    assert isinstance(idx.backend, SqliteFtsBackend)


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
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db", reference_edges=False)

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
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db", reference_edges=False)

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
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db", reference_edges=False)

    orphans = idx.graph.orphans(exempt=set())
    assert "docs/a.md" in orphans, f"Expected docs/a.md to be an orphan; orphans={orphans}"


def test_reference_edges_recorded_on_index(tmp_path: Path) -> None:
    """Index.reference_edges records the value passed to build_index."""
    make_git_repo(tmp_path, {"docs/a.md": "# A\n"})

    idx_false = build_index(tmp_path, Config(), tmp_path / "false.db", reference_edges=False)
    idx_true = build_index(tmp_path, Config(), tmp_path / "true.db", reference_edges=True)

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


# ---------------------------------------------------------------------------
# Incremental cache spy test (P2 Task 3)
# ---------------------------------------------------------------------------


def test_warm_no_change_zero_parse_and_git_mtime_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Warm no-change build: zero parse_markdown calls and zero git_mtime subprocesses.

    Includes one undeclared doc (no ``last_verified``) so that ``git_mtime`` WOULD
    be called on a full build.  Asserts the cold build calls both (>0), resets the
    spy, then asserts the warm build calls neither (==0).  Also asserts that the
    warm index is byte-identical to a fresh full build on ``list_issues`` and
    ``graph.edges``.
    """
    # Two docs: a.md undeclared (needs git_mtime), b.md declared (last_verified present).
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\nalpha content\n",
            "docs/b.md": "---\nLast verified: 2026-01-01\n---\n# Beta\n\nbeta content\n",
        },
    )
    cfg = Config(roots=["docs"])
    db_cache = tmp_path / "cache.db"

    # ------------------------------------------------------------------
    # Install counting spies BEFORE the cold build so we can confirm it
    # actually calls both functions.
    # ------------------------------------------------------------------
    parse_count = 0
    git_mtime_count = 0

    real_parse_markdown = _idx_mod.parse_markdown
    real_git_mtime = _idx_mod.git_mtime

    def spy_parse_markdown(text: str) -> ParsedDoc:
        nonlocal parse_count
        parse_count += 1
        return real_parse_markdown(text)

    def spy_git_mtime(root: Path, rel_path: str) -> date | None:
        nonlocal git_mtime_count
        git_mtime_count += 1
        return real_git_mtime(root, rel_path)

    monkeypatch.setattr(_idx_mod, "parse_markdown", spy_parse_markdown)
    monkeypatch.setattr(_idx_mod, "git_mtime", spy_git_mtime)

    # Cold build — must populate the cache; spies must fire.
    build_index(repo, cfg, db_cache, semantic=False, cache=True)
    cold_parse_count = parse_count
    cold_git_mtime_count = git_mtime_count
    assert cold_parse_count > 0, "cold build should have called parse_markdown"
    assert cold_git_mtime_count > 0, "cold build should have called git_mtime for undeclared docs"

    # Reset spy counts.
    parse_count = 0
    git_mtime_count = 0

    # Warm build (same db, no file changes) — spies must NOT fire.
    warm = build_index(repo, cfg, db_cache, semantic=False, cache=True)
    assert parse_count == 0, f"warm build called parse_markdown {parse_count} times; expected 0"
    assert git_mtime_count == 0, f"warm build called git_mtime {git_mtime_count} times; expected 0"

    # Full build for equivalence comparison.
    db_full = tmp_path / "full.db"
    full = build_index(repo, cfg, db_full, semantic=False, cache=False)

    assert list_issues(warm) == list_issues(full)
    assert warm.graph.edges == full.graph.edges


@pytest.mark.parametrize("cache", [False, True])
def test_link_resolution_uses_rendered_slugs_and_checks_self_links(
    tmp_path: Path, cache: bool
) -> None:
    make_git_repo(
        tmp_path,
        {
            "docs/menu.md": "# Menu\n\n## *Café*\n\n## See [menu](menu.md) here\n",
            "docs/guide.md": (
                "# Guide\n\n[jump](#guide) [broken jump](#gone) [top](#)\n\n"
                '<a href="menu.md#caf%C3%A9">menu</a>\n\n'
                "[good](menu.md#see-menu-here) [bad](menu.md#see-menumenumd-here)\n\n"
                '<div>\n<a href="menu.md#missing">broken</a>\n</div>\n'
            ),
        },
    )
    cfg = Config(roots=["docs"])
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db", cache=cache)
    out = idx.graph.neighbors("docs/guide.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    assert [(edge.dst, edge.anchor, edge.resolved) for edge in out] == [
        ("docs/guide.md", "guide", True),
        ("docs/guide.md", "gone", False),
        ("docs/menu.md", "café", True),
        ("docs/menu.md", "see-menu-here", True),
        ("docs/menu.md", "see-menumenumd-here", False),
        ("docs/menu.md", "missing", False),
    ]
    assert idx.graph.orphans(set()) == ["docs/guide.md"]
    assert not idx.graph.neighbors("docs/guide.md", direction="in")
    assert {(issue.line, issue.raw_target) for issue in list_issues(idx, types=["dangling"])} == {
        (3, "#gone"),
        (7, "menu.md"),
        (10, "menu.md"),
    }
