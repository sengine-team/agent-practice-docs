from pathlib import Path

from docgraph.config import Config
from docgraph.indexer import build_index
from docgraph.search import search_docs
from tests.conftest import make_git_repo


def _repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path, {
        "docs/live.md": "# Reader state\n\nrolling reader state design\n",
        "docs/old.md": (
            "# Reader state old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n\nreader state\n"
        ),
    })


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
