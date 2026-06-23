import subprocess
from pathlib import Path

from docgraph.discover import DEFAULT_EXCLUDES, discover_docs


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_git_mode_excludes_worktrees_and_untracked(tmp_path: Path):
    _git(tmp_path, "init")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A")
    wt = tmp_path / ".worktrees" / "x"
    wt.mkdir(parents=True)
    (wt / "b.md").write_text("# B")  # noise, also untracked
    (tmp_path / "docs" / "untracked.md").write_text("# U")
    _git(tmp_path, "add", "docs/a.md")

    found = discover_docs(tmp_path, roots=["docs"], mode="git")
    rels = {str(p) for p in found}
    assert "docs/a.md" in rels
    assert "docs/untracked.md" not in rels  # untracked excluded by default
    assert not any(".worktrees" in r for r in rels)


def test_default_excludes_present():
    assert ".worktrees" in DEFAULT_EXCLUDES
    assert ".venv" in DEFAULT_EXCLUDES
    assert "node_modules" in DEFAULT_EXCLUDES
