"""build_index end to end: inference, semantic daemon failures and warm-cache reuse."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

import agent_practice_docs.index.loading as _loading_mod
from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.index.indexer import (
    BuildOptions,
    build_index,
)
from agent_practice_docs.workflows.documents.checks import list_issues
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from datetime import date
    from pathlib import Path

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
        build_index(
            tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=True)
        )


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

    idx = build_index(
        tmp_path, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=True)
    )

    assert isinstance(idx.backend, SqliteFtsBackend)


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

    real_parse_markdown = _loading_mod.parse_markdown
    real_git_mtime = _loading_mod.git_mtime

    def spy_parse_markdown(text: str) -> ParsedDoc:
        nonlocal parse_count
        parse_count += 1
        return real_parse_markdown(text)

    def spy_git_mtime(root: Path, rel_path: str) -> date | None:
        nonlocal git_mtime_count
        git_mtime_count += 1
        return real_git_mtime(root, rel_path)

    monkeypatch.setattr(_loading_mod, "parse_markdown", spy_parse_markdown)
    monkeypatch.setattr(_loading_mod, "git_mtime", spy_git_mtime)

    # Cold build — must populate the cache; spies must fire.
    build_index(repo, cfg, db_cache, BuildOptions(semantic=False, cache=True))
    cold_parse_count = parse_count
    cold_git_mtime_count = git_mtime_count
    assert cold_parse_count > 0, "cold build should have called parse_markdown"
    assert cold_git_mtime_count > 0, "cold build should have called git_mtime for undeclared docs"

    # Reset spy counts.
    parse_count = 0
    git_mtime_count = 0

    # Warm build (same db, no file changes) — spies must NOT fire.
    warm = build_index(repo, cfg, db_cache, BuildOptions(semantic=False, cache=True))
    assert parse_count == 0, f"warm build called parse_markdown {parse_count} times; expected 0"
    assert git_mtime_count == 0, f"warm build called git_mtime {git_mtime_count} times; expected 0"

    # Full build for equivalence comparison.
    db_full = tmp_path / "full.db"
    full = build_index(repo, cfg, db_full, BuildOptions(semantic=False, cache=False))

    assert list_issues(warm) == list_issues(full)
    assert warm.graph.edges == full.graph.edges
