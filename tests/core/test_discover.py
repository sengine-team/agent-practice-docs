from __future__ import annotations

import glob
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, cast, override

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.discover import (
    DEFAULT_EXCLUDES,
    HARD_EXCLUDE_GLOBS,
    DocScope,
    discover_docs,
)
from agent_practice_docs.index.indexer import BuildOptions, build_index, current_mtimes
from tests.conftest import git_run as _git
from tests.conftest import json_list, json_object, make_git_repo

if TYPE_CHECKING:
    from collections.abc import Iterator


_LEXICAL = BuildOptions(semantic=False)


class _CountingPatterns(list[str]):
    def __init__(self, values: list[str]) -> None:
        super().__init__(values)
        self.iterations = 0

    @override
    def __iter__(self) -> Iterator[str]:
        self.iterations += 1
        return super().__iter__()


def test_git_mode_excludes_worktrees_and_untracked(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A")
    wt = tmp_path / ".worktrees" / "x"
    wt.mkdir(parents=True)
    (wt / "b.md").write_text("# B")  # noise, also untracked
    (tmp_path / "docs" / "untracked.md").write_text("# U")
    _git(tmp_path, "add", "docs/a.md")

    found = discover_docs(tmp_path, DocScope(["docs"]), "git")
    rels = {p.as_posix() for p in found}
    assert "docs/a.md" in rels
    assert "docs/untracked.md" not in rels  # untracked excluded by default
    assert not any(".worktrees" in r for r in rels)

    # Opting in surfaces the untracked doc but never the gitignored worktree noise
    # (--exclude-standard still applies).
    opted = {
        p.as_posix()
        for p in discover_docs(tmp_path, DocScope(["docs"]), "git", include_untracked=True)
    }
    assert "docs/untracked.md" in opted
    assert not any(".worktrees" in r for r in opted)


def test_build_index_sees_untracked_docs_by_default(tmp_path: Path) -> None:
    """A freshly authored (untracked) doc is a node and a valid link target
    without a `git add` first — config.index_untracked defaults True."""
    _git(tmp_path, "init")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "committed.md").write_text("# Committed\n\nSee [the new one](new.md).\n")
    _git(tmp_path, "add", "docs/committed.md")
    # Author a new doc but do NOT stage it, and gitignore a build artifact.
    (tmp_path / "docs" / "new.md").write_text("# New\n")
    (tmp_path / ".gitignore").write_text("docs/ignored.md\n")
    (tmp_path / "docs" / "ignored.md").write_text("# Ignored\n")

    cfg = Config(roots=["docs"], include=["docs/**/*.md"], mode="git", reference_include=[])
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db", _LEXICAL)
    nodes = set(idx.graph.nodes)
    assert "docs/new.md" in nodes  # untracked doc is a first-class node
    assert "docs/ignored.md" not in nodes  # gitignored stays out
    # The link committed.md -> new.md now resolves (no dangling edge).
    link_edges = [
        e for e in idx.graph.edges if e.src == "docs/committed.md" and e.dst == "docs/new.md"
    ]
    assert link_edges
    assert all(e.resolved for e in link_edges)
    assert "docs/new.md" in set(current_mtimes(tmp_path, cfg))

    # Opt back out: committed-state-only indexing hides the untracked doc.
    cfg_off = cfg.model_copy(update={"index_untracked": False})
    idx_off = build_index(tmp_path, cfg_off, tmp_path / "idx_off.db", _LEXICAL)
    assert "docs/new.md" not in set(idx_off.graph.nodes)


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
        DocScope(
            ["."], include=["*.md", "docs/**/*.md"], exclude=["docs/_archive/**", "skills/**"]
        ),
    )
    rels = {p.as_posix() for p in found}
    assert rels == {
        "README.md",
        "docs/guide.md",
        "docs/nested/notes.md",
        "docs/skills/internal.md",
    }


def test_discover_respects_agent_practice_docs_ignore_marker(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "kept.md").write_text(
        "# Kept\n\n<!-- agent-practice-docs: ignore -->\nignored below heading\n"
    )
    (tmp_path / "docs" / "ignored.md").write_text(
        "ignore me\nstill ignored\n<!-- agent-practice-docs: ignore -->\n# Should not be read\n"
    )
    (tmp_path / "docs" / "late_ignore.md").write_text(
        "\n".join([f"line {i}" for i in range(10)])
        + "\n<!-- agent-practice-docs: ignore -->\n# Not ignored\n"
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
        tmp_path, DocScope(["."], include=["*.md", "docs/**/*.md"], exclude=["docs/_archive/**"])
    )
    rels = {p.as_posix() for p in found}
    assert "docs/ignored.md" not in rels
    assert "docs/kept.md" in rels
    assert "docs/late_ignore.md" in rels


def test_classify_doc_candidate_does_not_read_missing_included_file(tmp_path: Path) -> None:
    from agent_practice_docs.core.discover import classify_doc_candidate

    rel = Path("docs/missing.md")
    result = classify_doc_candidate(
        tmp_path,
        rel,
        DocScope(["."], include=["*.md", "docs/**/*.md"], exclude=[]),
        check_ignore_marker=True,
    )

    assert result.in_scope is True
    assert result.exists is False
    assert result.ignored is False
    assert result.excluded is False


def test_classify_doc_candidate_excludes_missing_archived_file(tmp_path: Path) -> None:
    from agent_practice_docs.core.discover import classify_doc_candidate

    result = classify_doc_candidate(
        tmp_path,
        Path("docs/_archive/old.md"),
        DocScope(["."], include=["*.md", "docs/**/*.md"], exclude=["docs/_archive/**"]),
        check_ignore_marker=True,
    )

    assert result.in_scope is False
    assert result.exists is False
    assert result.excluded is True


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
        DocScope(
            ["."],
            include=["*.md", "docs/**/*.md", "*.md", "other/*.md"],
            exclude=["docs/_archive", "agent", "skills/**"],
        ),
    )
    rels = {p.as_posix() for p in found}
    assert rels == {
        "README.md",
        "docs/guide.md",
        "docs/skills/guide.md",
        "other/other.md",
    }


def test_discover_rejects_invalid_glob_pattern(tmp_path: Path) -> None:
    _git(tmp_path, "init")

    with pytest.raises(ValueError, match="invalid glob pattern for include: 123"):
        discover_docs(tmp_path, DocScope(["."], include=["**/*.md", 123]))  # type: ignore[list-item]  # bad type on purpose: must be rejected

    with pytest.raises(ValueError, match=r"invalid glob pattern '\*\*/\[foo'"):
        discover_docs(tmp_path, DocScope(["."], include=["**/[foo"]))


def test_discover_rejects_invalid_exclude_without_candidates(tmp_path: Path) -> None:
    _git(tmp_path, "init")

    with pytest.raises(ValueError, match="invalid glob pattern for exclude: 123"):
        discover_docs(tmp_path, DocScope(["."], exclude=[123]))  # type: ignore[list-item]  # bad type on purpose: must be rejected


def test_discover_normalizes_include_and_exclude_once(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n")
    (tmp_path / "docs" / "b.md").write_text("# B\n")
    _git(tmp_path, "add", "-A")

    include = _CountingPatterns(["docs/*.md"])
    exclude = _CountingPatterns(["docs/b.md"])

    found = discover_docs(tmp_path, DocScope(["."], include=include, exclude=exclude))

    assert {path.as_posix() for path in found} == {"docs/a.md"}
    assert include.iterations == 1
    assert exclude.iterations == 1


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
        tmp_path, DocScope(["."], include=["*.md", "docs/**/*.md"], exclude=["skills/**"])
    )

    assert {p.as_posix() for p in found} == {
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

    seen_excludes: list[object] = []

    def fake_discover_docs(
        repo_root: Path,
        scope: DocScope,
        mode: str = "git",
        *,
        include_untracked: bool = False,
    ) -> list[Path]:
        assert scope.include == ["*.md", "docs/**/*.md"]
        assert include_untracked is True  # build_index opts in via config.index_untracked (default)
        seen_excludes.append(scope.exclude)
        # Simulate a Windows-flavoured path crossing this mocked boundary.
        return [cast("Path", PureWindowsPath("docs/legacy.md"))]

    monkeypatch.setattr("agent_practice_docs.index.indexer.discover_docs", fake_discover_docs)
    cfg = Config(
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        mode="git",
        exclude=["docs/_archive/**"],
        reference_include=[],  # this unit mocks discover_docs over a non-git dir
    )
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db", _LEXICAL)
    assert set(idx.graph.nodes) == {"docs/legacy.md"}
    assert set(current_mtimes(tmp_path, cfg)) == {"docs/legacy.md"}
    assert seen_excludes == [["docs/_archive/**"], ["docs/_archive/**"]]


def test_discover_removed_extra_excludes_keyword_raises_type_error(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    with pytest.raises(TypeError, match="extra_excludes"):
        discover_docs(tmp_path, DocScope(["."]), extra_excludes=["docs/_archive/**"])  # type: ignore[call-arg]  # removed keyword on purpose: must be rejected


def test_current_mtimes_matches_build_index_paths(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / "README.md").write_text("# Root\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n")
    (tmp_path / "docs" / "ignored.md").write_text("<!-- agent-practice-docs: ignore -->\n# skip\n")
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
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db", _LEXICAL)
    assert set(idx.graph.nodes) == set(current_mtimes(tmp_path, cfg))


def test_default_excludes_present() -> None:
    assert ".worktrees" in DEFAULT_EXCLUDES
    assert ".venv" in DEFAULT_EXCLUDES
    assert "node_modules" in DEFAULT_EXCLUDES


def test_reference_to_ignored_md_produces_no_edge(tmp_path: Path) -> None:
    """A mention of an agent-practice-docs-ignored md doc yields no edge and no dangling."""
    make_git_repo(
        tmp_path,
        {
            "docs/ignored.md": "<!-- agent-practice-docs: ignore -->\n# Ignored\n",
            "src/x.py": "# Doc: docs/ignored.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db", _LEXICAL)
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
    idx = build_index(tmp_path, Config(exclude=["docs/_archive/**"]), tmp_path / "idx.db", _LEXICAL)
    assert "docs/_archive/old.md" not in idx.graph.nodes
    assert not any(e.dst == "docs/_archive/old.md" for e in idx.graph.edges)
    assert idx.graph.dangling() == []


def test_non_md_source_not_in_find_docs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")
    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nsearchable doc body\n",
            "src/x.py": "# Doc: docs/a.md\n# zzqqx distinctive token\n",
        },
    )
    tools = build_tools(tmp_path)
    hits = json_list(tools.find_docs("zzqqx distinctive token")["results"])
    assert all(json_object(h)["path"] != "src/x.py" for h in hits)
    assert "src/x.py" not in tools.index.graph.nodes


# ---------------------------------------------------------------------------
# Hard built-in handoff exclusion
# ---------------------------------------------------------------------------


def test_hard_exclude_live_handoff_no_user_config(tmp_path: Path) -> None:
    """Live handoff is excluded even when no user exclude config is provided."""
    (tmp_path / "docs" / "handoff").mkdir(parents=True)
    (tmp_path / "docs" / "handoff" / "2026-01-01-000000-x.md").write_text("# Handoff\n")
    (tmp_path / "docs" / "spec.md").write_text("# Spec\n")

    found = discover_docs(tmp_path, DocScope(["."]), "filesystem")
    rels = {p.as_posix() for p in found}
    assert "docs/handoff/2026-01-01-000000-x.md" not in rels
    assert "docs/spec.md" in rels  # non-vacuous: discovery still works


def test_hard_exclude_live_handoff_survives_custom_user_exclude(tmp_path: Path) -> None:
    """Hard built-in is not replaced when caller passes its own exclude list.

    This is the core regression the change prevents: setting exclude=["tmp/**"]
    must not silently drop the handoff exclusion.
    """
    (tmp_path / "docs" / "handoff").mkdir(parents=True)
    (tmp_path / "docs" / "handoff" / "2026-01-01-000000-x.md").write_text("# Handoff\n")
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "noise.md").write_text("# Noise\n")
    (tmp_path / "docs" / "spec.md").write_text("# Spec\n")

    found = discover_docs(tmp_path, DocScope(["."], exclude=["tmp/**"]), "filesystem")
    rels = {p.as_posix() for p in found}
    assert "docs/handoff/2026-01-01-000000-x.md" not in rels  # hard built-in still applied
    assert "tmp/noise.md" not in rels  # user exclude also applied
    assert "docs/spec.md" in rels  # normal docs unaffected


def test_hard_exclude_live_handoff_nested(tmp_path: Path) -> None:
    """Files nested deeper inside docs/handoff/ are also hard-excluded."""
    (tmp_path / "docs" / "handoff" / "sub").mkdir(parents=True)
    (tmp_path / "docs" / "handoff" / "sub" / "x.md").write_text("# Nested\n")
    (tmp_path / "docs" / "spec.md").write_text("# Spec\n")

    found = discover_docs(tmp_path, DocScope(["."]), "filesystem")
    rels = {p.as_posix() for p in found}
    assert "docs/handoff/sub/x.md" not in rels
    assert "docs/spec.md" in rels


def test_hard_exclude_archive_handoff_is_discoverable(tmp_path: Path) -> None:
    """The archive at docs/_archive/handoff/ is NOT hard-excluded and stays indexed."""
    (tmp_path / "docs" / "_archive" / "handoff").mkdir(parents=True)
    (tmp_path / "docs" / "_archive" / "handoff" / "2026-01-01-000000-x.md").write_text(
        "# Retired\n"
    )

    found = discover_docs(tmp_path, DocScope(["."]), "filesystem")
    rels = {p.as_posix() for p in found}
    assert "docs/_archive/handoff/2026-01-01-000000-x.md" in rels


def test_hard_exclude_does_not_overmatch_normal_docs(tmp_path: Path) -> None:
    """Hard built-in exclusion does not bleed into unrelated doc paths."""
    (tmp_path / "docs" / "specs").mkdir(parents=True)
    (tmp_path / "docs" / "specs" / "x.md").write_text("# Spec\n")

    found = discover_docs(tmp_path, DocScope(["."]), "filesystem")
    rels = {p.as_posix() for p in found}
    assert "docs/specs/x.md" in rels


def test_hard_exclude_globs_constant_covers_live_dir() -> None:
    """HARD_EXCLUDE_GLOBS exports the live handoff glob and excludes only that dir."""
    assert "docs/handoff/**" in HARD_EXCLUDE_GLOBS
    # Archive is intentionally absent so it stays indexable.
    assert not any("_archive" in g for g in HARD_EXCLUDE_GLOBS)
