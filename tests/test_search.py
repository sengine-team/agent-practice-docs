from pathlib import Path

import pytest

from docgraph.config import Config
from docgraph.graph import Graph
from docgraph.indexer import Index, build_index
from docgraph.model import Node, Status
from docgraph.search import search_docs
from tests.conftest import make_git_repo


def _repo(tmp_path: Path) -> Path:
    return make_git_repo(
        tmp_path,
        {
            "docs/live.md": "# Reader state\n\nrolling reader state design\n",
            "docs/old.md": (
                "# Reader state old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n\nreader state\n"
            ),
        },
    )


def test_retired_is_flagged_not_hidden(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hits = search_docs(idx, "reader state")
    paths = [h.path for h in hits]
    assert "docs/old.md" in paths  # not hidden
    old = next(h for h in hits if h.path == "docs/old.md")
    assert old.excluded_reason  # flagged
    # good-standing hit ranks before the deprioritised one
    assert paths.index("docs/live.md") < paths.index("docs/old.md")


def test_include_stale_false_excludes_retired(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    paths = [h.path for h in search_docs(idx, "reader state", include_stale=False)]
    assert "docs/live.md" in paths
    assert "docs/old.md" not in paths  # deprioritised status excluded when asked


def test_snippet_comes_from_body(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    live = next(h for h in search_docs(idx, "rolling") if h.path == "docs/live.md")
    assert "rolling" in live.snippet.lower()  # body-derived, not title-only


def test_compact_view_carries_no_snippet_or_body(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hits = search_docs(idx, "reader state", view="compact")
    assert hits
    assert all(h.snippet == "" for h in hits)
    assert all(h.agent_index is None and h.headings is None for h in hits)


def test_agent_index_view_returns_index_and_headings(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/rich.md": (
                "# Rich Doc\n\n"
                "## Agent Index\n\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n\n"
                "## Details\n\nreader state details here\n"
            ),
        },
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hit = next(
        h
        for h in search_docs(idx, "reader state details", view="agent_index")
        if h.path == "docs/rich.md"
    )
    assert hit.snippet == ""  # no prose body
    assert hit.agent_index is not None
    assert hit.agent_index.get("kind") == "spec"
    assert hit.headings is not None
    slugs = {h["slug"] for h in hit.headings}
    assert {"rich-doc", "details"} <= slugs
    assert set(hit.headings[0]) >= {"slug", "text", "line"}


def test_max_snippet_chars_caps_and_zero_is_unlimited(tmp_path: Path):
    body = "# Long\n\nalpha " + ("filler " * 80) + "reader state\n"
    repo = make_git_repo(tmp_path, {"docs/long.md": body})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")

    capped = next(
        h
        for h in search_docs(idx, "alpha", view="snippet", max_snippet_chars=20)
        if h.path == "docs/long.md"
    )
    assert len(capped.snippet) <= 20

    uncapped = next(
        h
        for h in search_docs(idx, "alpha", view="snippet", max_snippet_chars=0)
        if h.path == "docs/long.md"
    )
    assert len(uncapped.snippet) > 160  # unlimited reaches past the default window

    default = next(h for h in search_docs(idx, "alpha") if h.path == "docs/long.md")
    assert len(default.snippet) <= 160  # default 160 matches today's window


def test_unknown_view_raises(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    with pytest.raises(ValueError):
        search_docs(idx, "reader state", view="bogus")


def test_views_share_hits_and_order(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    base = [h.path for h in search_docs(idx, "reader state")]
    assert base
    for view in ("compact", "agent_index"):
        assert [h.path for h in search_docs(idx, "reader state", view=view)] == base


class _ScoredBackend:
    def index(self, nodes: list[Node], bodies: dict[str, str]) -> None:
        pass

    def search(self, query: str, statuses: list[str] | None, limit: int) -> list[tuple[str, float]]:
        return [
            ("low.md", 0.1),
            ("high.md", 0.9),
            ("retired.md", 1.0),
        ]


def test_search_sorts_active_hits_by_descending_score(tmp_path: Path) -> None:
    nodes = [
        Node(path="low.md", title="Low", status=Status.active),
        Node(path="high.md", title="High", status=Status.active),
        Node(path="retired.md", title="Retired", status=Status.retired),
    ]
    idx = Index(
        graph=Graph(nodes, []),
        backend=_ScoredBackend(),
        config=Config(roots=["docs"]),
        repo_root=tmp_path,
        bodies={node.path: node.title or "" for node in nodes},
        mtimes={},
        reindexed_at="2026-06-24T00:00:00",
    )

    paths = [hit.path for hit in search_docs(idx, "anything")]

    assert paths == ["high.md", "low.md", "retired.md"]
