"""Tests for incremental re-embed and build_index backend selection."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import Config
from tests.conftest import short_af_unix_directory

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def private_embed_daemon(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Use a daemon of this test's own, stopped afterwards.

    The default socket is shared with every install on the machine, so a test would
    otherwise use whatever code and model state that daemon has.
    """
    from agent_practice_docs.semantic.daemon_client import control

    with short_af_unix_directory() as runtime:
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime))
        try:
            yield
        finally:
            control.kill_daemon(force=True)


def _git(root: Path, *a: str) -> None:
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)


def _make_repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init")
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.md").write_text("# Alpha\n\nRolling reader state design.\n")
    (d / "b.md").write_text("# Beta\n\nAnother document.\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")
    return tmp_path


@pytest.mark.usefixtures("private_embed_daemon")
def test_build_index_selects_hybrid_when_available(tmp_path: Path) -> None:
    """build_index must return an Index whose backend is HybridBackend when semantic is installed."""
    from agent_practice_docs.semantic.embedding.embed import is_available

    if not is_available(load=True):
        pytest.skip("semantic extra not installed")

    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.hybrid import HybridBackend

    repo = _make_repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    assert isinstance(idx.backend, HybridBackend), (
        f"Expected HybridBackend, got {type(idx.backend).__name__}"
    )


@pytest.mark.usefixtures("private_embed_daemon")
def test_required_semantic_build_uses_hybrid_when_requested(tmp_path: Path) -> None:
    if os.environ.get("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC") != "1":
        pytest.skip("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC is not set")

    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding.embed import is_available

    # load=True so the assertion is deterministic in isolation: is_available()
    # without a load only reflects the lazy per-process flag, which makes this
    # test order-dependent (it passed only after a prior test loaded the model).
    assert is_available(load=True)
    repo = _make_repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    assert isinstance(idx.backend, HybridBackend), (
        f"Expected HybridBackend, got {type(idx.backend).__name__}"
    )


def test_build_index_selects_fts_when_semantic_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """build_index falls back to SqliteFtsBackend when semantic availability is false."""
    from agent_practice_docs.semantic.embedding import embed

    def unavailable(*, load: bool = False) -> bool:
        return False

    monkeypatch.setattr(embed, "is_available", unavailable)

    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    repo = _make_repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    assert isinstance(idx.backend, SqliteFtsBackend), (
        f"Expected SqliteFtsBackend, got {type(idx.backend).__name__}"
    )


def test_build_index_falls_back_when_hybrid_backend_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend
    from agent_practice_docs.semantic.embedding import embed

    def available(*, load: bool = False) -> bool:
        return True

    monkeypatch.setattr(embed, "is_available", available)
    monkeypatch.setitem(sys.modules, "sqlite_vec", None)

    repo = _make_repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")

    assert isinstance(idx.backend, SqliteFtsBackend), (
        f"Expected SqliteFtsBackend fallback, got {type(idx.backend).__name__}"
    )


def test_build_index_falls_back_when_hybrid_indexing_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend
    from agent_practice_docs.semantic.embedding import embed

    class FailingHybridBackend:
        def __init__(self, db_path: Path) -> None:
            self.db_path = db_path

        def index(self, nodes: list[object], bodies: dict[str, str]) -> None:
            raise RuntimeError("encode failed")

        def search(
            self, query: str, statuses: list[str] | None, limit: int
        ) -> list[tuple[str, float]]:
            return []

    import agent_practice_docs.index.store.hybrid as hybrid

    def available(*, load: bool = False) -> bool:
        return True

    monkeypatch.setattr(embed, "is_available", available)
    monkeypatch.setattr(hybrid, "HybridBackend", FailingHybridBackend)

    repo = _make_repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")

    assert isinstance(idx.backend, SqliteFtsBackend), (
        f"Expected SqliteFtsBackend fallback, got {type(idx.backend).__name__}"
    )


def test_search_docs_filters_apply_on_hybrid_results(tmp_path: Path) -> None:
    """search_docs lifecycle/kind/level filters still work on top of hybrid results."""
    from agent_practice_docs.semantic.embedding.embed import is_available

    if not is_available():
        pytest.skip("semantic extra not installed")

    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.retrieval.search import SearchOptions, search_docs

    _git(tmp_path, "init")
    d = tmp_path / "docs"
    d.mkdir()
    (d / "spec.md").write_text(
        "# Spec Doc\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n\nspec content here\n"
    )
    (d / "plan.md").write_text(
        "# Plan Doc\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\nspec content in a plan\n"
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    hits = search_docs(idx, "spec content", SearchOptions(kinds=["spec"]))
    paths = [h.path for h in hits]
    assert "docs/spec.md" in paths
    # Kind filter must exclude the plan even if it matched semantically
    assert "docs/plan.md" not in paths


def test_incremental_reindex_only_reembeds_changed_chunks(tmp_path: Path) -> None:
    """On second build_index with same db_path, only changed chunks are re-embedded."""
    from agent_practice_docs.semantic.embedding.embed import is_available

    if not is_available():
        pytest.skip("semantic extra not installed")

    import sqlite3

    from agent_practice_docs.index.indexer import build_index

    repo = _make_repo(tmp_path)
    db_path = tmp_path / "idx.db"

    # First index — record b.md chunk_ids
    build_index(repo, Config(roots=["docs"]), db_path)
    con = sqlite3.connect(str(db_path))
    try:
        b_ids_before = {
            row[0]
            for row in con.execute(
                "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", ("docs/b.md",)
            )
        }
    finally:
        con.close()

    assert b_ids_before, "b.md must have at least one chunk after first index"

    # Modify only a.md — b.md is unchanged
    (repo / "docs" / "a.md").write_text("# Alpha\n\nCompletely new content here.\n")

    # Second index (same db_path) — incremental path
    build_index(repo, Config(roots=["docs"]), db_path)

    con = sqlite3.connect(str(db_path))
    try:
        b_ids_after = {
            row[0]
            for row in con.execute(
                "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", ("docs/b.md",)
            )
        }
    finally:
        con.close()

    # b.md didn't change — its chunk_ids must be IDENTICAL (not just present)
    assert b_ids_before == b_ids_after, (
        f"b.md chunks should have the same IDs after incremental reindex "
        f"(before={b_ids_before}, after={b_ids_after})"
    )


def test_incremental_reindex_purges_removed_heading_chunks(tmp_path: Path) -> None:
    """Removing a heading in a doc must purge the old section's chunk from chunk_meta/chunks_vec."""
    from agent_practice_docs.semantic.embedding.embed import is_available

    if not is_available():
        pytest.skip("semantic extra not installed")

    import sqlite3

    from agent_practice_docs.index.indexer import build_index

    repo = _make_repo(tmp_path)
    # Overwrite a.md with two headings
    (repo / "docs" / "a.md").write_text(
        "# Alpha\n\nFirst section content.\n\n## Beta Section\n\nSecond section content.\n"
    )
    db_path = tmp_path / "idx.db"

    # First index — both headings present
    build_index(repo, Config(roots=["docs"]), db_path)
    con = sqlite3.connect(str(db_path))
    try:
        headings_before = {
            row[0]
            for row in con.execute(
                "SELECT heading FROM chunk_meta WHERE doc_path=?", ("docs/a.md",)
            )
        }
    finally:
        con.close()

    assert "Beta Section" in headings_before, (
        f"'Beta Section' heading should exist before removal; got {headings_before}"
    )

    # Remove the second heading from a.md
    (repo / "docs" / "a.md").write_text("# Alpha\n\nFirst section content.\n")

    # Second index (same db_path) — incremental path
    build_index(repo, Config(roots=["docs"]), db_path)

    con = sqlite3.connect(str(db_path))
    try:
        headings_after = {
            row[0]
            for row in con.execute(
                "SELECT heading FROM chunk_meta WHERE doc_path=?", ("docs/a.md",)
            )
        }
        chunk_count_after = con.execute(
            "SELECT COUNT(*) FROM chunk_meta WHERE doc_path=?", ("docs/a.md",)
        ).fetchone()[0]
    finally:
        con.close()

    assert "Beta Section" not in headings_after, (
        f"Removed heading 'Beta Section' should not remain in chunk_meta; got {headings_after}"
    )
    # After removing a heading, there should be exactly one chunk for a.md (just "Alpha")
    assert chunk_count_after == 1, (
        f"Expected 1 chunk for docs/a.md after removing Beta Section, got {chunk_count_after}"
    )
