"""Byte-identical equivalence gate for the P2 incremental cache.

Protocol (per shape):
  1. Build repo state A.
  2. Cold build  → db_cache  (cache=True; populates the cache once Task 3 lands).
  3. Apply shape's edit → state B (or monkeypatch for time/version shapes).
  4. Warm build  → db_cache  (cache=True; the path under test).
  5. Full build  → db_full   (cache=False; ground truth).
  6. Assert warm == full on three projections:
       (a) list_issues(index)      - ordered list equality
       (b) index.graph.edges       - same global order
       (c) FTS search results      - identical (path, score) ordering

Status in Task 1: cache=True routes to the same full build as cache=False,
so every assertion is GREEN.  The test gains teeth in Tasks 3-5 when the warm
path diverges in implementation but must stay byte-identical in output.

Shapes covered (Task 1 brief, verbatim):
  no_change · edit_doc · add_doc · delete_doc · rename_doc
  heading_rename_dangles_md_link
  add_target_resolves_dangling
  heading_rename_flips_orphan_via_nonmd_source
  new_nonmd_ref_source_orphan_to_non_orphan
  delete_sole_nonmd_ref_source_to_orphan
  same_size_same_second_doc
  same_size_same_second_ref_source
  config_infer_map_change  · config_convention_change
  config_kind_level_matrix_change  · config_budgets_change
  config_freshness_days_change
  version_bump
  git_head_change_byte_identical_file
  day_boundary_stale_since
  mtime_backward
  doc_gains_frontmatter  · doc_loses_frontmatter
  over_budget_cache_hit  · dangling_source_line_cache_hit
  invalid_utf8_body
"""

from __future__ import annotations

import os
import random
from datetime import date, timedelta
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.index.indexer import (
    BuildOptions,
    build_index,
)
from agent_practice_docs.workflows.documents.checks import list_issues
from tests.conftest import git_run, make_git_repo

if TYPE_CHECKING:
    from collections.abc import Callable

    type _Setup = tuple[Path, Config, Config]

    from pathlib import Path

    from agent_practice_docs.index.indexer import Index


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

_SHAPES: list[str] = [
    "no_change",
    "edit_doc",
    "add_doc",
    "delete_doc",
    "rename_doc",
    "heading_rename_dangles_md_link",
    "add_target_resolves_dangling",
    "heading_rename_flips_orphan_via_nonmd_source",
    "new_nonmd_ref_source_orphan_to_non_orphan",
    "delete_sole_nonmd_ref_source_to_orphan",
    "same_size_same_second_doc",
    "same_size_same_second_ref_source",
    "config_infer_map_change",
    "config_convention_change",
    "config_kind_level_matrix_change",
    "config_budgets_change",
    "config_freshness_days_change",
    "version_bump",
    "git_head_change_byte_identical_file",
    "day_boundary_stale_since",
    "mtime_backward",
    "doc_gains_frontmatter",
    "doc_loses_frontmatter",
    "over_budget_cache_hit",
    "dangling_source_line_cache_hit",
    "invalid_utf8_body",
]

# FTS (query, statuses, limit) tuples applied to both warm and full backends.
_FTS_QUERIES: list[tuple[str, list[str] | None, int]] = [
    ("alpha", None, 5),
    ("beta", None, 5),
    ("content", None, 5),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _assert_warm_equals_full(warm: Index, full: Index) -> None:
    """Assert byte-identical output on all three required projections."""
    warm_issues = list_issues(warm)
    full_issues = list_issues(full)
    assert warm_issues == full_issues, (
        f"issues diverge:\n  warm={warm_issues}\n  full={full_issues}"
    )

    warm_edges = warm.graph.edges
    full_edges = full.graph.edges
    assert warm_edges == full_edges, (
        f"edges diverge (len warm={len(warm_edges)}, full={len(full_edges)}):\n"
        f"  warm={warm_edges}\n  full={full_edges}"
    )

    for query, statuses, limit in _FTS_QUERIES:
        warm_hits = warm.backend.search(query, statuses, limit)
        full_hits = full.backend.search(query, statuses, limit)
        assert warm_hits == full_hits, (
            f"FTS diverges for {query!r}:\n  warm={warm_hits}\n  full={full_hits}"
        )


class _FixedToday:
    """Drop-in for the ``date`` name in agent_practice_docs.index.indexer with a pinned ``today()``.

    Only ``today()`` and ``fromisoformat()`` are called on ``date`` inside
    _node_from; both are satisfied here.  monkeypatch replaces the module-level
    name ``date`` with an instance of this class via a string-target setattr so
    the replacement is undone automatically after each test.
    """

    def __init__(self, today: date) -> None:
        self._today = today

    def today(self) -> date:
        return self._today

    @staticmethod
    def fromisoformat(s: str) -> date:
        return date.fromisoformat(s)


def _cfg_ref(roots: list[str] | None = None) -> Config:
    """Config with reference scanning limited to *.py files (keeps tests fast)."""
    return Config(
        roots=roots or ["docs"],
        reference_include=["**/*.py"],
        reference_exclude=[],
    )


# ---------------------------------------------------------------------------
# Parametrised equivalence test
# ---------------------------------------------------------------------------


_SAME_SIZE_DOC = "# Alpha\n\nfoo bar\n"


_SAME_SIZE_SOURCE = "# Doc: docs/a.md\nx = 1\n"


def _setup_no_change(tmp_path: Path) -> _Setup:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\nalpha content\n",
            "docs/b.md": "# Beta\n\nbeta content\n",
        },
    )
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_edit_doc(tmp_path: Path) -> _Setup:
    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_delete_doc(tmp_path: Path) -> _Setup:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\nalpha content\n",
            "docs/b.md": "# Beta\n\nSee [Alpha](a.md).\n",
        },
    )
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_heading_rename_dangles_md_link(tmp_path: Path) -> _Setup:
    # b.md links to a.md#known; renaming that heading dangles the link
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\n## Known\n\ncontent\n",
            "docs/b.md": "# Beta\n\nSee [detail](a.md#known).\n",
        },
    )
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_add_target_resolves_dangling(tmp_path: Path) -> _Setup:
    # a.md links to missing.md which does not exist yet
    repo = make_git_repo(
        tmp_path,
        {"docs/a.md": "# Alpha\n\nSee [missing](missing.md).\n"},
    )
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_heading_rename_flips_orphan_via_nonmd_source(tmp_path: Path) -> _Setup:
    # src/x.py references docs/a.md#flow; renaming the heading drops the edge
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\n## Flow\n\ncontent\n",
            "src/x.py": "# Doc: docs/a.md#flow\nx = 1\n",
        },
    )
    cfg_cold = cfg_warm = _cfg_ref()
    return repo, cfg_cold, cfg_warm


def _setup_new_nonmd_ref_source_orphan_to_non_orphan(tmp_path: Path) -> _Setup:
    repo = make_git_repo(
        tmp_path,
        {"docs/a.md": "# Alpha\n\nalpha content\n"},
    )
    cfg_cold = cfg_warm = _cfg_ref()
    return repo, cfg_cold, cfg_warm


def _setup_delete_sole_nonmd_ref_source_to_orphan(tmp_path: Path) -> _Setup:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\nalpha content\n",
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    cfg_cold = cfg_warm = _cfg_ref()
    return repo, cfg_cold, cfg_warm


def _setup_same_size_same_second_doc(tmp_path: Path) -> _Setup:
    # Content A and B must have the SAME byte length (proves hash check fires)
    repo = make_git_repo(tmp_path, {"docs/a.md": _SAME_SIZE_DOC})
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_same_size_same_second_ref_source(tmp_path: Path) -> _Setup:
    # _SAME_SIZE_SOURCE and source_b have the same length (proves hash fires for reference sources)
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\nalpha content\n",
            "src/x.py": _SAME_SIZE_SOURCE,
        },
    )
    cfg_cold = cfg_warm = _cfg_ref()
    return repo, cfg_cold, cfg_warm


def _setup_config_infer_map_change(tmp_path: Path) -> _Setup:
    # docs/specs/a.md — with default infer_map, kind=spec is inferred
    repo = make_git_repo(
        tmp_path,
        {"docs/specs/a.md": "# Alpha\n\nalpha content\n"},
    )
    cfg_cold = Config(roots=["docs"])
    # After change: clear infer_map so kind is no longer inferred
    cfg_warm = Config(roots=["docs"], infer_map={})
    return repo, cfg_cold, cfg_warm


def _setup_config_convention_change(tmp_path: Path) -> _Setup:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "# Alpha\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n\n"
                "alpha content\n"
            )
        },
    )
    cfg_cold = Config(roots=["docs"], convention="agent-index")
    # Flip convention to "none": agent_index block is ignored for attributes
    cfg_warm = Config(roots=["docs"], convention="none")
    return repo, cfg_cold, cfg_warm


def _setup_config_kind_level_matrix_change(tmp_path: Path) -> _Setup:
    # a.md inferred as spec/I0; matrix says spec must be I1+ → violation
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# Alpha\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Level:** I0\n\n"
                "alpha content\n"
            )
        },
    )
    cfg_cold = Config(roots=["docs"])
    cfg_warm = Config(roots=["docs"], kind_level_matrix={"spec": ["I1", "I2", "C1", "C2"]})
    return repo, cfg_cold, cfg_warm


def _setup_config_budgets_change(tmp_path: Path) -> _Setup:
    # a.md has many lines; budget is set below line_count
    long_content = "# Alpha\n\n" + "line\n" * 20  # 22 lines
    repo = make_git_repo(tmp_path, {"docs/specs/a.md": long_content})
    cfg_cold = Config(roots=["docs"])
    cfg_warm = Config(roots=["docs"], budgets={"spec": 5})
    return repo, cfg_cold, cfg_warm


def _setup_config_freshness_days_change(tmp_path: Path) -> _Setup:
    # Explicit last_verified in the past; cold build: not stale; warm: stale
    repo = make_git_repo(
        tmp_path,
        {"docs/a.md": "---\nLast verified: 2020-01-01\n---\n# Alpha\n\ncontent\n"},
    )
    cfg_cold = Config(roots=["docs"], freshness_days=10_000)  # not stale
    cfg_warm = Config(roots=["docs"], freshness_days=1)  # stale
    return repo, cfg_cold, cfg_warm


def _setup_version_bump(tmp_path: Path) -> _Setup:
    # Bumping __version__ is a cache-invalidation signal for Task 3.
    # In Task 1 it has no effect on output; both builds produce identical results.
    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_git_head_change_byte_identical_file(tmp_path: Path) -> _Setup:
    # docs/a.md has no declared last_verified → git_mtime is used.
    # After an unrelated commit, git HEAD advances but a.md is unchanged.
    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_day_boundary_stale_since(tmp_path: Path) -> _Setup:
    # Explicit last_verified; cold build with far-future today (not stale);
    # warm/full with today past the freshness window (stale).
    repo = make_git_repo(
        tmp_path,
        {"docs/a.md": "---\nLast verified: 2020-01-01\n---\n# Alpha\n\ncontent\n"},
    )
    cfg_cold = cfg_warm = Config(roots=["docs"], freshness_days=365)
    return repo, cfg_cold, cfg_warm


def _setup_mtime_backward(tmp_path: Path) -> _Setup:
    # Write content A, cold build, then write content B with an EARLIER mtime.
    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\noriginal content\n"})
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_doc_gains_frontmatter(tmp_path: Path) -> _Setup:
    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_doc_loses_frontmatter(tmp_path: Path) -> _Setup:
    repo = make_git_repo(
        tmp_path,
        {"docs/a.md": "---\nStatus: active\nLast verified: 2026-01-01\n---\n# Alpha\n\ncontent\n"},
    )
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_over_budget_cache_hit(tmp_path: Path) -> _Setup:
    # a.md stays UNCHANGED across cold→warm (it will be a cache hit in Task 3).
    # b.md is added in the edit step so that there IS a change to trigger a
    # partial rebuild; a.md must still surface its over_budget issue.
    long_content = "# Alpha\n\n" + "line\n" * 20
    repo = make_git_repo(tmp_path, {"docs/specs/a.md": long_content})
    cfg_cold = Config(roots=["docs"], budgets={"spec": 5})
    cfg_warm = cfg_cold
    return repo, cfg_cold, cfg_warm


def _setup_dangling_source_line_cache_hit(tmp_path: Path) -> _Setup:
    # a.md stays UNCHANGED; dangling link on line 3 must survive the cache hit.
    repo = make_git_repo(
        tmp_path,
        {"docs/a.md": "# Alpha\n\n[gone](missing.md)\n\nalpha content\n"},
    )
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _setup_invalid_utf8_body(tmp_path: Path) -> _Setup:
    # Cold build with valid UTF-8; warm/full builds with invalid UTF-8 bytes
    # in the body.  The incremental path must decode with the same errors=
    # mode as the full-build path so bodies[rel] is byte-identical.
    repo = make_git_repo(
        tmp_path,
        {"docs/a.md": "# Alpha\n\nalpha content\n"},
    )
    cfg_cold = cfg_warm = Config(roots=["docs"])
    return repo, cfg_cold, cfg_warm


def _keep_state(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """State B is state A: any change is in the config."""


def _edit_edit_doc(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "docs/a.md").write_text("# Alpha\n\nnew alpha content\n", encoding="utf-8")


def _edit_add_doc(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    new_b = repo / "docs/b.md"
    new_b.write_text("# Beta\n\nbeta content\n", encoding="utf-8")
    git_run(repo, "add", "docs/b.md")


def _edit_delete_doc(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_run(repo, "rm", "docs/a.md")


def _edit_rename_doc(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_run(repo, "mv", "docs/a.md", "docs/c.md")


def _edit_heading_rename_dangles_md_link(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Rename "Known" → "Changed"; b.md's link to #known is now dangling
    (repo / "docs/a.md").write_text("# Alpha\n\n## Changed\n\ncontent\n", encoding="utf-8")


def _edit_add_target_resolves_dangling(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = repo / "docs/missing.md"
    missing.write_text("# Missing\n\ncontent\n", encoding="utf-8")
    git_run(repo, "add", "docs/missing.md")


def _edit_heading_rename_flips_orphan_via_nonmd_source(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Rename "Flow" → "Process" in a.md; src/x.py is UNCHANGED
    (repo / "docs/a.md").write_text("# Alpha\n\n## Process\n\ncontent\n", encoding="utf-8")


def _edit_new_nonmd_ref_source_orphan_to_non_orphan(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_dir = repo / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "x.py").write_text("# Doc: docs/a.md\nx = 1\n", encoding="utf-8")
    git_run(repo, "add", "src/x.py")


def _edit_delete_sole_nonmd_ref_source_to_orphan(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_run(repo, "rm", "src/x.py")


def _edit_same_size_same_second_doc(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fpath = repo / "docs/a.md"
    original_mtime = fpath.stat().st_mtime
    content_b = "# Alpha\n\nbaz qux\n"
    # Both strings must be same length — enforced here so any future typo fails fast
    assert len(content_b) == len(_SAME_SIZE_DOC), (
        f"content_b len={len(content_b)} != _SAME_SIZE_DOC len={len(_SAME_SIZE_DOC)}"
    )
    fpath.write_text(content_b, encoding="utf-8")
    # Restore mtime so mtime+size signal is identical to cold build
    os.utime(fpath, (original_mtime, original_mtime))


def _edit_same_size_same_second_ref_source(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fpath = repo / "src/x.py"
    original_mtime = fpath.stat().st_mtime
    source_b = "# Doc: docs/a.md\ny = 2\n"
    assert len(source_b) == len(_SAME_SIZE_SOURCE), (
        f"source_b len={len(source_b)} != _SAME_SIZE_SOURCE len={len(_SAME_SIZE_SOURCE)}"
    )
    fpath.write_text(source_b, encoding="utf-8")
    os.utime(fpath, (original_mtime, original_mtime))


def _edit_version_bump(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.core import version

    monkeypatch.setattr(version, "__version__", "99.0.0")


def _edit_git_head_change_byte_identical_file(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Add an unrelated file and commit; docs/a.md is NOT touched
    (repo / "README.md").write_text("readme\n", encoding="utf-8")
    git_run(repo, "add", "README.md")
    git_run(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "add readme")


def _edit_day_boundary_stale_since(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Inject a far-future date so the doc becomes stale
    fake_today = date.today() + timedelta(days=10_000)
    monkeypatch.setattr("agent_practice_docs.index.nodes.date", _FixedToday(fake_today))


def _edit_mtime_backward(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fpath = repo / "docs/a.md"
    original_mtime = fpath.stat().st_mtime
    earlier_mtime = original_mtime - 3600  # one hour earlier
    fpath.write_text("# Alpha\n\nmodified content\n", encoding="utf-8")
    os.utime(fpath, (earlier_mtime, earlier_mtime))


def _edit_doc_gains_frontmatter(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "docs/a.md").write_text(
        "---\nStatus: active\nLast verified: 2026-01-01\n---\n# Alpha\n\nalpha content\n",
        encoding="utf-8",
    )


def _edit_doc_loses_frontmatter(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "docs/a.md").write_text("# Alpha\n\nalpha content\n", encoding="utf-8")


def _edit_over_budget_cache_hit(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Add b.md so there is a change to process; a.md must remain a cache hit
    new_b = repo / "docs/specs/b.md"
    new_b.write_text("# Beta\n\nbeta content\n", encoding="utf-8")
    git_run(repo, "add", "docs/specs/b.md")


def _edit_dangling_source_line_cache_hit(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Add b.md so there is a change; a.md (with dangling link on line 3) is
    # a cache hit — its source_line must be preserved
    new_b = repo / "docs/b.md"
    new_b.write_text("# Beta\n\nbeta content\n", encoding="utf-8")
    git_run(repo, "add", "docs/b.md")


def _edit_invalid_utf8_body(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Overwrite a.md with raw bytes containing invalid UTF-8 (0xFF bytes).
    # write_bytes is required because Path.write_text cannot emit invalid UTF-8.
    # The frontmatter keeps the file indexable as a node; only the body is invalid.
    (repo / "docs/a.md").write_bytes(
        b"---\nStatus: active\n---\n# Alpha\n\n\xff\xff invalid utf-8 body\n"
    )


_SETUPS: dict[str, Callable[[Path], _Setup]] = {
    "no_change": _setup_no_change,
    "edit_doc": _setup_edit_doc,
    "add_doc": _setup_edit_doc,
    "delete_doc": _setup_delete_doc,
    "rename_doc": _setup_delete_doc,
    "heading_rename_dangles_md_link": _setup_heading_rename_dangles_md_link,
    "add_target_resolves_dangling": _setup_add_target_resolves_dangling,
    "heading_rename_flips_orphan_via_nonmd_source": _setup_heading_rename_flips_orphan_via_nonmd_source,
    "new_nonmd_ref_source_orphan_to_non_orphan": _setup_new_nonmd_ref_source_orphan_to_non_orphan,
    "delete_sole_nonmd_ref_source_to_orphan": _setup_delete_sole_nonmd_ref_source_to_orphan,
    "same_size_same_second_doc": _setup_same_size_same_second_doc,
    "same_size_same_second_ref_source": _setup_same_size_same_second_ref_source,
    "config_infer_map_change": _setup_config_infer_map_change,
    "config_convention_change": _setup_config_convention_change,
    "config_kind_level_matrix_change": _setup_config_kind_level_matrix_change,
    "config_budgets_change": _setup_config_budgets_change,
    "config_freshness_days_change": _setup_config_freshness_days_change,
    "version_bump": _setup_version_bump,
    "git_head_change_byte_identical_file": _setup_git_head_change_byte_identical_file,
    "day_boundary_stale_since": _setup_day_boundary_stale_since,
    "mtime_backward": _setup_mtime_backward,
    "doc_gains_frontmatter": _setup_doc_gains_frontmatter,
    "doc_loses_frontmatter": _setup_doc_loses_frontmatter,
    "over_budget_cache_hit": _setup_over_budget_cache_hit,
    "dangling_source_line_cache_hit": _setup_dangling_source_line_cache_hit,
    "invalid_utf8_body": _setup_invalid_utf8_body,
}


_EDITS: dict[str, Callable[[Path, pytest.MonkeyPatch], None]] = {
    "no_change": _keep_state,
    "edit_doc": _edit_edit_doc,
    "add_doc": _edit_add_doc,
    "delete_doc": _edit_delete_doc,
    "rename_doc": _edit_rename_doc,
    "heading_rename_dangles_md_link": _edit_heading_rename_dangles_md_link,
    "add_target_resolves_dangling": _edit_add_target_resolves_dangling,
    "heading_rename_flips_orphan_via_nonmd_source": _edit_heading_rename_flips_orphan_via_nonmd_source,
    "new_nonmd_ref_source_orphan_to_non_orphan": _edit_new_nonmd_ref_source_orphan_to_non_orphan,
    "delete_sole_nonmd_ref_source_to_orphan": _edit_delete_sole_nonmd_ref_source_to_orphan,
    "same_size_same_second_doc": _edit_same_size_same_second_doc,
    "same_size_same_second_ref_source": _edit_same_size_same_second_ref_source,
    "config_infer_map_change": _keep_state,
    "config_convention_change": _keep_state,
    "config_kind_level_matrix_change": _keep_state,
    "config_budgets_change": _keep_state,
    "config_freshness_days_change": _keep_state,
    "version_bump": _edit_version_bump,
    "git_head_change_byte_identical_file": _edit_git_head_change_byte_identical_file,
    "day_boundary_stale_since": _edit_day_boundary_stale_since,
    "mtime_backward": _edit_mtime_backward,
    "doc_gains_frontmatter": _edit_doc_gains_frontmatter,
    "doc_loses_frontmatter": _edit_doc_loses_frontmatter,
    "over_budget_cache_hit": _edit_over_budget_cache_hit,
    "dangling_source_line_cache_hit": _edit_dangling_source_line_cache_hit,
    "invalid_utf8_body": _edit_invalid_utf8_body,
}


@pytest.mark.parametrize("shape", _SHAPES)
def test_warm_equals_full(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    shape: str,
) -> None:
    """For every edit shape: warm (cache=True) == full (cache=False) on all projections."""

    # STEP 1 — initial repo state A; cfg_warm differs only for config-change shapes
    repo, cfg_cold, cfg_warm = _SETUPS[shape](tmp_path)

    # -----------------------------------------------------------------------
    # STEP 2 — Cold build (populates cache when Task 3 lands)
    # -----------------------------------------------------------------------
    db_cache = tmp_path / "cache.db"
    build_index(repo, cfg_cold, db_cache, BuildOptions(semantic=False, cache=True))

    # -----------------------------------------------------------------------
    # STEP 3 — Apply shape's edit → state B (and any monkeypatching)
    # -----------------------------------------------------------------------

    _EDITS[shape](repo, monkeypatch)

    # -----------------------------------------------------------------------
    # STEP 4 & 5 — Warm build (cache=True) and full build (cache=False)
    # -----------------------------------------------------------------------
    db_full = tmp_path / "full.db"
    warm = build_index(repo, cfg_warm, db_cache, BuildOptions(semantic=False, cache=True))
    full = build_index(repo, cfg_warm, db_full, BuildOptions(semantic=False, cache=False))

    # -----------------------------------------------------------------------
    # STEP 6 — Assert byte-identical output on all three projections
    # -----------------------------------------------------------------------
    _assert_warm_equals_full(warm, full)


# ---------------------------------------------------------------------------
# Randomised N-edit sequence test
# ---------------------------------------------------------------------------


def test_randomized_n_edits(tmp_path: Path) -> None:
    """Seeded random N-edit sequence: warm (cache=True) == full (cache=False) at each step."""
    rng = random.Random(42)  # fixed seed — deterministic by requirement

    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\nalpha content\n",
            "docs/b.md": "# Beta\n\nbeta content\n",
            "docs/c.md": "# Gamma\n\nSee [Alpha](a.md).\n",
        },
    )
    cfg = Config(roots=["docs"])
    db_cache = tmp_path / "cache.db"

    # Cold build
    build_index(repo, cfg, db_cache, BuildOptions(semantic=False, cache=True))

    _edit_choices: list[str] = ["edit_a", "edit_b", "add_d", "edit_c"]
    d_exists = False

    for step in range(6):
        choice = rng.choice(_edit_choices)

        if choice == "edit_a":
            (repo / "docs/a.md").write_text(
                f"# Alpha\n\nalpha content step-{step}\n", encoding="utf-8"
            )
        elif choice == "edit_b":
            (repo / "docs/b.md").write_text(
                f"# Beta\n\nbeta content step-{step}\n", encoding="utf-8"
            )
        elif choice == "add_d":
            d_path = repo / "docs/d.md"
            d_path.write_text(f"# Delta\n\ndelta content step-{step}\n", encoding="utf-8")
            if not d_exists:
                git_run(repo, "add", "docs/d.md")
                d_exists = True
        elif choice == "edit_c":
            (repo / "docs/c.md").write_text(
                f"# Gamma\n\nSee [Alpha](a.md). step-{step}\n", encoding="utf-8"
            )

        db_full = tmp_path / f"full_{step}.db"
        warm = build_index(repo, cfg, db_cache, BuildOptions(semantic=False, cache=True))
        full = build_index(repo, cfg, db_full, BuildOptions(semantic=False, cache=False))
        _assert_warm_equals_full(warm, full)
