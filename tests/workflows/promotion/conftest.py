"""Pytest fixtures shared by the workflow tests."""

from __future__ import annotations

import importlib.util
import json
import shutil
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from agent_practice_docs.memory.config import load_memory_config, select_memory_profile
from agent_practice_docs.memory.identity import memory_entry_id, resolve_memory_repo_identity
from agent_practice_docs.memory.search.store import MemoryIndex
from tests.conftest import make_git_repo, node_in_directory
from tests.workflows.promotion.promotion_support import (
    PromotionFixture,
    StubEmbedding,
    write_templates,
)

if TYPE_CHECKING:
    from collections.abc import Generator


@pytest.fixture
def promotion_fixture(tmp_path: Path) -> Generator[PromotionFixture]:
    """Create canonical templates, a prepared anchor, and one declared memory source."""
    repo = tmp_path / "repo"
    repo.mkdir()
    make_git_repo(repo, {".gitkeep": "fixture\n"})
    today = date.today().isoformat()
    destination = f"{today}-private-note.md"
    write_templates(repo)
    anchor = repo / "docs" / "context" / "intent-map.md"
    anchor.parent.mkdir(parents=True)
    anchor.write_text(
        "# Intent map\n\n[planned research](../research/" + destination + ")\n",
        encoding="utf-8",
    )
    evidence = repo / "docs" / "evidence.md"
    evidence.write_text("# Evidence\n\nverified repository evidence\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text(
        'schema_version = 1\nroots = ["docs"]\nmode = "filesystem"\nconvention = "agent-index"\n',
        encoding="utf-8",
    )
    repo_id = resolve_memory_repo_identity(repo).repo_id
    source = tmp_path / "source"
    source.mkdir()
    (source / "note.md").write_text("# Private note\n\nprivate promoted fact\n", encoding="utf-8")
    private_root = Path.home() / f".agent-practice-docs-memory-promotion-{uuid4().hex}"
    private_root.mkdir(mode=0o700)
    config_path = private_root / "memory.toml"
    config_path.write_text(
        "\n".join(
            (
                "schema_version = 1",
                f"state_root = {json.dumps(str(private_root / 'state'))}",
                "",
                "[profiles.owner]",
                "sources = [",
                "  {"
                ' id = "repo-source", source_kind = "markdown", scope = "repo", '
                f"root = {json.dumps(str(source))}, repo_id = {json.dumps(repo_id)} "
                "}",
                "]",
                "",
            )
        ),
        encoding="utf-8",
    )
    config_path.chmod(0o600)
    config = load_memory_config(config_path)
    index = MemoryIndex(config, select_memory_profile(config, "owner"))
    result = index.reindex(StubEmbedding())
    assert result.indexed_entries == 1
    try:
        yield PromotionFixture(
            repo,
            config_path,
            source,
            "owner",
            repo_id,
            memory_entry_id("owner", "repo-source", "note.md"),
        )
    finally:
        shutil.rmtree(private_root)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Promotion tests take fcntl locks that Windows does not provide."""
    if importlib.util.find_spec("fcntl") is not None:
        return
    skip = pytest.mark.skip(reason="promotion locks files with fcntl")
    for item in items:
        if node_in_directory(item.nodeid, "tests/workflows/promotion"):
            item.add_marker(skip)
