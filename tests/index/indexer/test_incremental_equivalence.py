"""Byte-identical equivalence gate for the P2 incremental cache.

Protocol (per shape):
  1. Build repo state A.
  2. Cold build  → db_cache  (cache=True; populates the cache once Task 3 lands).
  3. Apply shape's edit → state B (or monkeypatch for time/version shapes).
  4. Warm build  → db_cache  (cache=True; the path under test).
  5. Full build  → db_full   (cache=False; ground truth).
  6. Assert warm == full on three projections:
       (a) list_issues(index)      – ordered list equality
       (b) index.graph.edges       – same global order
       (c) FTS search results      – identical (path, score) ordering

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
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.workflows.documents.checks import list_issues
from tests.conftest import git_run, make_git_repo

if TYPE_CHECKING:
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


@pytest.mark.parametrize("shape", _SHAPES)
def test_warm_equals_full(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    shape: str,
) -> None:
    """For every edit shape: warm (cache=True) == full (cache=False) on all projections."""

    # -----------------------------------------------------------------------
    # STEP 1 — Build initial repo state A and choose configs
    # -----------------------------------------------------------------------

    # cfg_cold : config used for the cold build
    # cfg_warm : config used for warm + full builds (may differ for config-change shapes)
    repo: Path
    cfg_cold: Config
    cfg_warm: Config
    # Carry-over content strings for same-size/same-second shapes; pre-declared so
    # basedpyright sees them as always-bound when referenced in the edit step.
    content_a = ""
    source_a = ""

    if shape == "no_change":
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "# Alpha\n\nalpha content\n",
                "docs/b.md": "# Beta\n\nbeta content\n",
            },
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "edit_doc":
        repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "add_doc":
        repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "delete_doc":
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "# Alpha\n\nalpha content\n",
                "docs/b.md": "# Beta\n\nSee [Alpha](a.md).\n",
            },
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "rename_doc":
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "# Alpha\n\nalpha content\n",
                "docs/b.md": "# Beta\n\nSee [Alpha](a.md).\n",
            },
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "heading_rename_dangles_md_link":
        # b.md links to a.md#known; renaming that heading dangles the link
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "# Alpha\n\n## Known\n\ncontent\n",
                "docs/b.md": "# Beta\n\nSee [detail](a.md#known).\n",
            },
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "add_target_resolves_dangling":
        # a.md links to missing.md which does not exist yet
        repo = make_git_repo(
            tmp_path,
            {"docs/a.md": "# Alpha\n\nSee [missing](missing.md).\n"},
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "heading_rename_flips_orphan_via_nonmd_source":
        # src/x.py references docs/a.md#flow; renaming the heading drops the edge
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "# Alpha\n\n## Flow\n\ncontent\n",
                "src/x.py": "# Doc: docs/a.md#flow\nx = 1\n",
            },
        )
        cfg_cold = cfg_warm = _cfg_ref()

    elif shape == "new_nonmd_ref_source_orphan_to_non_orphan":
        repo = make_git_repo(
            tmp_path,
            {"docs/a.md": "# Alpha\n\nalpha content\n"},
        )
        cfg_cold = cfg_warm = _cfg_ref()

    elif shape == "delete_sole_nonmd_ref_source_to_orphan":
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "# Alpha\n\nalpha content\n",
                "src/x.py": "# Doc: docs/a.md\nx = 1\n",
            },
        )
        cfg_cold = cfg_warm = _cfg_ref()

    elif shape == "same_size_same_second_doc":
        # Content A and B must have the SAME byte length (proves hash check fires)
        content_a = "# Alpha\n\nfoo bar\n"
        repo = make_git_repo(tmp_path, {"docs/a.md": content_a})
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "same_size_same_second_ref_source":
        # source_a and source_b same length (proves hash fires for reference sources)
        source_a = "# Doc: docs/a.md\nx = 1\n"
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "# Alpha\n\nalpha content\n",
                "src/x.py": source_a,
            },
        )
        cfg_cold = cfg_warm = _cfg_ref()

    elif shape == "config_infer_map_change":
        # docs/specs/a.md — with default infer_map, kind=spec is inferred
        repo = make_git_repo(
            tmp_path,
            {"docs/specs/a.md": "# Alpha\n\nalpha content\n"},
        )
        cfg_cold = Config(roots=["docs"])
        # After change: clear infer_map so kind is no longer inferred
        cfg_warm = Config(roots=["docs"], infer_map={})

    elif shape == "config_convention_change":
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

    elif shape == "config_kind_level_matrix_change":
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

    elif shape == "config_budgets_change":
        # a.md has many lines; budget is set below line_count
        long_content = "# Alpha\n\n" + "line\n" * 20  # 22 lines
        repo = make_git_repo(tmp_path, {"docs/specs/a.md": long_content})
        cfg_cold = Config(roots=["docs"])
        cfg_warm = Config(roots=["docs"], budgets={"spec": 5})

    elif shape == "config_freshness_days_change":
        # Explicit last_verified in the past; cold build: not stale; warm: stale
        repo = make_git_repo(
            tmp_path,
            {"docs/a.md": "---\nLast verified: 2020-01-01\n---\n# Alpha\n\ncontent\n"},
        )
        cfg_cold = Config(roots=["docs"], freshness_days=10_000)  # not stale
        cfg_warm = Config(roots=["docs"], freshness_days=1)  # stale

    elif shape == "version_bump":
        # Bumping __version__ is a cache-invalidation signal for Task 3.
        # In Task 1 it has no effect on output; both builds produce identical results.
        repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "git_head_change_byte_identical_file":
        # docs/a.md has no declared last_verified → git_mtime is used.
        # After an unrelated commit, git HEAD advances but a.md is unchanged.
        repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "day_boundary_stale_since":
        # Explicit last_verified; cold build with far-future today (not stale);
        # warm/full with today past the freshness window (stale).
        repo = make_git_repo(
            tmp_path,
            {"docs/a.md": "---\nLast verified: 2020-01-01\n---\n# Alpha\n\ncontent\n"},
        )
        cfg_cold = cfg_warm = Config(roots=["docs"], freshness_days=365)

    elif shape == "mtime_backward":
        # Write content A, cold build, then write content B with an EARLIER mtime.
        repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\noriginal content\n"})
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "doc_gains_frontmatter":
        repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nalpha content\n"})
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "doc_loses_frontmatter":
        repo = make_git_repo(
            tmp_path,
            {
                "docs/a.md": "---\nStatus: active\nLast verified: 2026-01-01\n---\n# Alpha\n\ncontent\n"
            },
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "over_budget_cache_hit":
        # a.md stays UNCHANGED across cold→warm (it will be a cache hit in Task 3).
        # b.md is added in the edit step so that there IS a change to trigger a
        # partial rebuild; a.md must still surface its over_budget issue.
        long_content = "# Alpha\n\n" + "line\n" * 20
        repo = make_git_repo(tmp_path, {"docs/specs/a.md": long_content})
        cfg_cold = Config(roots=["docs"], budgets={"spec": 5})
        cfg_warm = cfg_cold

    elif shape == "dangling_source_line_cache_hit":
        # a.md stays UNCHANGED; dangling link on line 3 must survive the cache hit.
        repo = make_git_repo(
            tmp_path,
            {"docs/a.md": "# Alpha\n\n[gone](missing.md)\n\nalpha content\n"},
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    elif shape == "invalid_utf8_body":
        # Cold build with valid UTF-8; warm/full builds with invalid UTF-8 bytes
        # in the body.  The incremental path must decode with the same errors=
        # mode as the full-build path so bodies[rel] is byte-identical.
        repo = make_git_repo(
            tmp_path,
            {"docs/a.md": "# Alpha\n\nalpha content\n"},
        )
        cfg_cold = cfg_warm = Config(roots=["docs"])

    else:
        raise AssertionError(f"unhandled shape: {shape!r}")

    # -----------------------------------------------------------------------
    # STEP 2 — Cold build (populates cache when Task 3 lands)
    # -----------------------------------------------------------------------
    db_cache = tmp_path / "cache.db"
    build_index(repo, cfg_cold, db_cache, semantic=False, cache=True)

    # -----------------------------------------------------------------------
    # STEP 3 — Apply shape's edit → state B (and any monkeypatching)
    # -----------------------------------------------------------------------

    if shape == "no_change":
        pass  # state B == state A

    elif shape == "edit_doc":
        (repo / "docs/a.md").write_text("# Alpha\n\nnew alpha content\n")

    elif shape == "add_doc":
        new_b = repo / "docs/b.md"
        new_b.write_text("# Beta\n\nbeta content\n")
        git_run(repo, "add", "docs/b.md")

    elif shape == "delete_doc":
        git_run(repo, "rm", "docs/a.md")

    elif shape == "rename_doc":
        git_run(repo, "mv", "docs/a.md", "docs/c.md")

    elif shape == "heading_rename_dangles_md_link":
        # Rename "Known" → "Changed"; b.md's link to #known is now dangling
        (repo / "docs/a.md").write_text("# Alpha\n\n## Changed\n\ncontent\n")

    elif shape == "add_target_resolves_dangling":
        missing = repo / "docs/missing.md"
        missing.write_text("# Missing\n\ncontent\n")
        git_run(repo, "add", "docs/missing.md")

    elif shape == "heading_rename_flips_orphan_via_nonmd_source":
        # Rename "Flow" → "Process" in a.md; src/x.py is UNCHANGED
        (repo / "docs/a.md").write_text("# Alpha\n\n## Process\n\ncontent\n")

    elif shape == "new_nonmd_ref_source_orphan_to_non_orphan":
        src_dir = repo / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "x.py").write_text("# Doc: docs/a.md\nx = 1\n")
        git_run(repo, "add", "src/x.py")

    elif shape == "delete_sole_nonmd_ref_source_to_orphan":
        git_run(repo, "rm", "src/x.py")

    elif shape == "same_size_same_second_doc":
        fpath = repo / "docs/a.md"
        original_mtime = fpath.stat().st_mtime
        # content_b is defined in the setup branch above (same scope)
        content_b = "# Alpha\n\nbaz qux\n"
        # Both strings must be same length — enforced here so any future typo fails fast
        assert len(content_b) == len(content_a), (
            f"content_b len={len(content_b)} != content_a len={len(content_a)}"
        )
        fpath.write_text(content_b)
        # Restore mtime so mtime+size signal is identical to cold build
        os.utime(fpath, (original_mtime, original_mtime))

    elif shape == "same_size_same_second_ref_source":
        fpath = repo / "src/x.py"
        original_mtime = fpath.stat().st_mtime
        # source_b is defined in the setup branch above (same scope)
        source_b = "# Doc: docs/a.md\ny = 2\n"
        assert len(source_b) == len(source_a), (
            f"source_b len={len(source_b)} != source_a len={len(source_a)}"
        )
        fpath.write_text(source_b)
        os.utime(fpath, (original_mtime, original_mtime))

    elif shape in {
        "config_infer_map_change",
        "config_convention_change",
        "config_kind_level_matrix_change",
        "config_budgets_change",
        "config_freshness_days_change",
    }:
        pass  # edit is purely the Config change (cfg_warm != cfg_cold)

    elif shape == "version_bump":
        from agent_practice_docs.core import version

        monkeypatch.setattr(version, "__version__", "99.0.0")

    elif shape == "git_head_change_byte_identical_file":
        # Add an unrelated file and commit; docs/a.md is NOT touched
        (repo / "README.md").write_text("readme\n")
        git_run(repo, "add", "README.md")
        git_run(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "add readme")

    elif shape == "day_boundary_stale_since":
        # Inject a far-future date so the doc becomes stale
        fake_today = date.today() + timedelta(days=10_000)
        monkeypatch.setattr("agent_practice_docs.index.indexer.date", _FixedToday(fake_today))

    elif shape == "mtime_backward":
        fpath = repo / "docs/a.md"
        original_mtime = fpath.stat().st_mtime
        earlier_mtime = original_mtime - 3600  # one hour earlier
        fpath.write_text("# Alpha\n\nmodified content\n")
        os.utime(fpath, (earlier_mtime, earlier_mtime))

    elif shape == "doc_gains_frontmatter":
        (repo / "docs/a.md").write_text(
            "---\nStatus: active\nLast verified: 2026-01-01\n---\n# Alpha\n\nalpha content\n"
        )

    elif shape == "doc_loses_frontmatter":
        (repo / "docs/a.md").write_text("# Alpha\n\nalpha content\n")

    elif shape == "over_budget_cache_hit":
        # Add b.md so there is a change to process; a.md must remain a cache hit
        new_b = repo / "docs/specs/b.md"
        new_b.write_text("# Beta\n\nbeta content\n")
        git_run(repo, "add", "docs/specs/b.md")

    elif shape == "dangling_source_line_cache_hit":
        # Add b.md so there is a change; a.md (with dangling link on line 3) is
        # a cache hit — its source_line must be preserved
        new_b = repo / "docs/b.md"
        new_b.write_text("# Beta\n\nbeta content\n")
        git_run(repo, "add", "docs/b.md")

    elif shape == "invalid_utf8_body":
        # Overwrite a.md with raw bytes containing invalid UTF-8 (0xFF bytes).
        # write_bytes is required because Path.write_text cannot emit invalid UTF-8.
        # The frontmatter keeps the file indexable as a node; only the body is invalid.
        (repo / "docs/a.md").write_bytes(
            b"---\nStatus: active\n---\n# Alpha\n\n\xff\xff invalid utf-8 body\n"
        )

    # -----------------------------------------------------------------------
    # STEP 4 & 5 — Warm build (cache=True) and full build (cache=False)
    # -----------------------------------------------------------------------
    db_full = tmp_path / "full.db"
    warm = build_index(repo, cfg_warm, db_cache, semantic=False, cache=True)
    full = build_index(repo, cfg_warm, db_full, semantic=False, cache=False)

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
    build_index(repo, cfg, db_cache, semantic=False, cache=True)

    _edit_choices: list[str] = ["edit_a", "edit_b", "add_d", "edit_c"]
    d_exists = False

    for step in range(6):
        choice = rng.choice(_edit_choices)

        if choice == "edit_a":
            (repo / "docs/a.md").write_text(f"# Alpha\n\nalpha content step-{step}\n")
        elif choice == "edit_b":
            (repo / "docs/b.md").write_text(f"# Beta\n\nbeta content step-{step}\n")
        elif choice == "add_d":
            d_path = repo / "docs/d.md"
            d_path.write_text(f"# Delta\n\ndelta content step-{step}\n")
            if not d_exists:
                git_run(repo, "add", "docs/d.md")
                d_exists = True
        elif choice == "edit_c":
            (repo / "docs/c.md").write_text(f"# Gamma\n\nSee [Alpha](a.md). step-{step}\n")

        db_full = tmp_path / f"full_{step}.db"
        warm = build_index(repo, cfg, db_cache, semantic=False, cache=True)
        full = build_index(repo, cfg, db_full, semantic=False, cache=False)
        _assert_warm_equals_full(warm, full)
