import glob
from pathlib import Path, PureWindowsPath
from typing import cast

import pytest

from docgraph.config import Config
from docgraph.discover import DEFAULT_EXCLUDES, discover_docs
from docgraph.indexer import build_index, current_mtimes
from tests.conftest import git_run as _git
from tests.conftest import make_git_repo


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


def test_discover_respects_root_include_and_exclude_globs(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "README.md").write_text("# Root\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n")
    (tmp_path / "docs" / "nested").mkdir()
    (tmp_path / "docs" / "nested" / "notes.md").write_text("# Notes\n")
    (tmp_path / "docs" / "_archive").mkdir()
    (tmp_path / "docs" / "_archive" / "old.md").write_text("# Old\n")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "index.md").write_text("# Skill\n")
    (tmp_path / "docs" / "skills").mkdir()
    (tmp_path / "docs" / "skills" / "internal.md").write_text("# Internal\n")
    (tmp_path / "other.txt").write_text("not markdown\n")

    _git(tmp_path, "add", "-A")
    _git(
        tmp_path,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        "init",
    )

    found = discover_docs(
        tmp_path,
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        exclude=["docs/_archive/**", "skills/**"],
    )
    rels = {str(p) for p in found}
    assert rels == {
        "README.md",
        "docs/guide.md",
        "docs/nested/notes.md",
        "docs/skills/internal.md",
    }


def test_discover_respects_docgraph_ignore_marker(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "kept.md").write_text(
        "# Kept\n\n<!-- docgraph: ignore -->\nignored below heading\n"
    )
    (tmp_path / "docs" / "ignored.md").write_text(
        "ignore me\nstill ignored\n<!-- docgraph: ignore -->\n# Should not be read\n"
    )
    (tmp_path / "docs" / "late_ignore.md").write_text(
        "\n".join([f"line {i}" for i in range(10)]) + "\n<!-- docgraph: ignore -->\n# Not ignored\n"
    )

    _git(tmp_path, "add", "-A")
    _git(
        tmp_path,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        "init",
    )

    found = discover_docs(
        tmp_path,
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        exclude=["docs/_archive/**"],
    )
    rels = {str(p) for p in found}
    assert "docs/ignored.md" not in rels
    assert "docs/kept.md" in rels
    assert "docs/late_ignore.md" in rels


def test_discover_excludes_directory_patterns_without_glob(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "README.md").write_text("# Root\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n")
    (tmp_path / "docs" / "_archive").mkdir()
    (tmp_path / "docs" / "_archive" / "old.md").write_text("# Old\n")
    (tmp_path / "docs" / "_archive" / "nested").mkdir()
    (tmp_path / "docs" / "_archive" / "nested" / "deeper.md").write_text("# Deep\n")
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "notes.md").write_text("# Notes\n")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "internal.md").write_text("# Internal\n")
    (tmp_path / "docs" / "skills").mkdir()
    (tmp_path / "docs" / "skills" / "guide.md").write_text("# Internal guide\n")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "other.md").write_text("# Other\n")
    (tmp_path / "other.txt").write_text("not markdown\n")

    _git(tmp_path, "add", "-A")
    _git(
        tmp_path,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        "init",
    )

    found = discover_docs(
        tmp_path,
        roots=["."],
        include=["*.md", "docs/**/*.md", "*.md", "other/*.md"],
        exclude=["docs/_archive", "agent", "skills/**"],
    )
    rels = {str(p) for p in found}
    assert rels == {
        "README.md",
        "docs/guide.md",
        "docs/skills/guide.md",
        "other/other.md",
    }


def test_discover_rejects_invalid_glob_pattern(tmp_path: Path) -> None:
    _git(tmp_path, "init")

    with pytest.raises(ValueError, match="invalid glob pattern for include: 123"):
        discover_docs(tmp_path, roots=["."], include=["**/*.md", 123])  # type: ignore[list-item]

    with pytest.raises(ValueError, match=r"invalid glob pattern '\*\*/\[foo'"):
        discover_docs(tmp_path, roots=["."], include=["**/[foo"])


def test_discover_globs_do_not_require_python_313_glob_translate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(glob, "translate", raising=False)
    _git(tmp_path, "init")
    (tmp_path / "README.md").write_text("# Root\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n")
    (tmp_path / "docs" / "nested").mkdir()
    (tmp_path / "docs" / "nested" / "notes.md").write_text("# Notes\n")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "index.md").write_text("# Skill\n")
    _git(tmp_path, "add", "-A")

    found = discover_docs(
        tmp_path,
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        exclude=["skills/**"],
    )

    assert {str(p) for p in found} == {
        "README.md",
        "docs/guide.md",
        "docs/nested/notes.md",
    }


def test_build_index_and_current_mtimes_use_posix_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "docs").mkdir()
    legacy_path = tmp_path / "docs" / "legacy.md"
    legacy_path.write_text("# Legacy style\n")

    seen_excludes: list[list[str] | None] = []

    def fake_discover_docs(
        _repo_root: Path,
        _roots: list[str],
        _mode: str,
        include: list[str] | None = None,
        include_untracked: bool = False,
        exclude: list[str] | None = None,
    ) -> list[Path]:
        assert include == ["*.md", "docs/**/*.md"]
        assert include_untracked is False
        seen_excludes.append(exclude)
        return [cast(Path, PureWindowsPath("docs/legacy.md"))]

    monkeypatch.setattr("docgraph.indexer.discover_docs", fake_discover_docs)
    cfg = Config(
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        mode="git",
        exclude=["docs/_archive/**"],
        reference_include=[],  # this unit mocks discover_docs over a non-git dir
    )
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db")
    assert set(idx.graph.nodes) == {"docs/legacy.md"}
    assert set(current_mtimes(tmp_path, cfg)) == {"docs/legacy.md"}
    assert seen_excludes == [["docs/_archive/**"], ["docs/_archive/**"]]


def test_discover_removed_extra_excludes_keyword_raises_type_error(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    with pytest.raises(TypeError, match="extra_excludes"):
        discover_docs(
            tmp_path,
            roots=["."],
            extra_excludes=["docs/_archive/**"],  # type: ignore[call-arg]
        )


def test_current_mtimes_matches_build_index_paths(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "README.md").write_text("# Root\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n")
    (tmp_path / "docs" / "ignored.md").write_text("<!-- docgraph: ignore -->\n# skip\n")
    (tmp_path / "docs" / "_archive").mkdir()
    (tmp_path / "docs" / "_archive" / "old.md").write_text("# Old\n")
    _git(tmp_path, "add", "-A")
    _git(
        tmp_path,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        "init",
    )

    cfg = Config(
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        exclude=["docs/_archive/**"],
    )
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db")
    assert set(idx.graph.nodes) == set(current_mtimes(tmp_path, cfg))


def test_default_excludes_present():
    assert ".worktrees" in DEFAULT_EXCLUDES
    assert ".venv" in DEFAULT_EXCLUDES
    assert "node_modules" in DEFAULT_EXCLUDES


def test_reference_to_ignored_md_produces_no_edge(tmp_path: Path) -> None:
    """A mention of a docgraph-ignored md doc yields no edge and no dangling."""
    make_git_repo(
        tmp_path,
        {
            "docs/ignored.md": "<!-- docgraph: ignore -->\n# Ignored\n",
            "src/x.py": "# Doc: docs/ignored.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db")
    assert "docs/ignored.md" not in idx.graph.nodes
    assert not any(e.dst == "docs/ignored.md" for e in idx.graph.edges)
    assert idx.graph.dangling() == []


def test_reference_to_excluded_md_produces_no_dangling(tmp_path: Path) -> None:
    """A mention of a config-excluded md doc yields no edge and no dangling."""
    make_git_repo(
        tmp_path,
        {
            "docs/_archive/old.md": "# Old\n",
            "src/x.py": "# Doc: docs/_archive/old.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(exclude=["docs/_archive/**"]), tmp_path / "idx.db")
    assert "docs/_archive/old.md" not in idx.graph.nodes
    assert not any(e.dst == "docs/_archive/old.md" for e in idx.graph.edges)
    assert idx.graph.dangling() == []


def test_non_md_source_not_in_find_docs(tmp_path: Path) -> None:
    from docgraph.server import build_tools

    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nsearchable doc body\n",
            "src/x.py": "# Doc: docs/a.md\n# zzqqx distinctive token\n",
        },
    )
    tools = build_tools(tmp_path)
    hits = tools.find_docs("zzqqx distinctive token")
    assert all(h["path"] != "src/x.py" for h in hits)
    assert "src/x.py" not in tools.index.graph.nodes
