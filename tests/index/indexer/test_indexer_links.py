"""How build_index resolves Markdown body links and marks dangling ones."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.index.indexer import (
    BuildOptions,
    build_index,
)
from agent_practice_docs.workflows.documents.checks import list_issues
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from pathlib import Path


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
    idx = build_index(
        tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )
    (edge,) = idx.graph.neighbors(
        "docs/source.md", edge_kinds=[EdgeKind.refers_to], direction="out"
    )
    assert edge.dst == f"docs/{filename}"
    assert edge.resolved is True


def test_dangling_markdown_link_reports_decoded_path(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/source.md": "# Source\n\n[x](<Growth checks/a.md>)\n"})
    idx = build_index(
        tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )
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
    idx = build_index(
        tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )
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
    idx = build_index(
        tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )
    (edge,) = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out")
    assert edge.dst == "docs/baseline-data"
    assert edge.resolved is (suffix == "")


def test_missing_repo_root_relative_link_is_still_dangling(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/a.md": "# A\n\n[x](/docs/missing.md)\n"})
    idx = build_index(
        tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )
    (issue,) = list_issues(idx, types=["dangling"])
    assert issue.target == "docs/missing.md"


def test_absolute_markdown_links_skip_missing_external_paths(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".nobackup").touch()
    make_git_repo(repo, {"docs/a.md": f"# A\n\n[x](<{tmp_path / 'missing.md'}>)\n"})
    idx = build_index(repo, Config(roots=["docs"]), repo / "idx.db", BuildOptions(semantic=False))
    assert idx.graph.neighbors("docs/a.md", direction="out") == []


def test_markdown_link_to_directory_symlink_outside_repo_is_dangling(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".nobackup").touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    make_git_repo(repo, {"docs/a.md": "# A\n\n[x](data)\n"})
    (repo / "docs/data").symlink_to(outside, target_is_directory=True)
    idx = build_index(repo, Config(roots=["docs"]), repo / "idx.db", BuildOptions(semantic=False))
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
    idx = build_index(
        tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )
    (edge,) = idx.graph.neighbors("docs/a.md", edge_kinds=[EdgeKind.supersedes], direction="out")
    assert edge.dst == "docs/Growth checks/a.md"
    assert edge.resolved is True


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
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db", BuildOptions(cache=cache))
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
