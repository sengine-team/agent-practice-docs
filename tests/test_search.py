from pathlib import Path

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
