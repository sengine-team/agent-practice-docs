from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.core.path_safety import ensure_agent_practice_docs_dir
from agent_practice_docs.index.indexer import (
    BuildOptions,
    build_index,
)
from agent_practice_docs.workflows.documents.checks import list_issues

if TYPE_CHECKING:
    from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_git(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "user.email", "test@example.com")
    return path


@pytest.mark.parametrize("sidecar_is_git", [True, False])
def test_sidecar_index_cross_repo_refs_links_and_zero_upstream_writes(
    tmp_path: Path, sidecar_is_git: bool
) -> None:
    upstream = _init_git(tmp_path / "upstream")
    (upstream / "src").mkdir()
    (upstream / "src" / "app.py").write_text(
        "# Doc: docs/features/alpha.md#driving-it\ndef main() -> None:\n    pass\n",
        encoding="utf-8",
    )
    _git(upstream, "add", "src/app.py")
    _git(upstream, "commit", "-qm", "upstream code")

    sidecar = _init_git(tmp_path / "sidecar") if sidecar_is_git else tmp_path / "sidecar"
    (sidecar / "docs" / "features").mkdir(parents=True, exist_ok=True)
    (sidecar / "docs" / "context").mkdir(parents=True, exist_ok=True)
    (sidecar / "docs" / "context" / "current-state.md").write_text(
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-12\n---\n\n# State\n",
        encoding="utf-8",
    )
    (sidecar / "docs" / "features" / "README.md").write_text(
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-12\n---\n\n"
        "# Features\n\n- [Alpha](alpha.md)\n",
        encoding="utf-8",
    )
    (sidecar / "docs" / "features" / "alpha.md").write_text(
        "---\nkind: feature\nstatus: active\nlast_verified: 2026-12-12\n---\n\n"
        "# Alpha\n\n## Agent Index\n\n"
        "- **Kind:** feature\n- **Status:** active\n- **Last verified:** 2026-12-12\n"
        "- **Evidence:** `src/app.py`\n\n"
        "## Sub-features\n\nSee [state](../context/current-state.md) and [code](../../src/app.py).\n\n"
        "## How to get to it\n\nRun app.\n\n"
        "## Driving it\n\nInvoke CLI.\n\n"
        "## Gotchas\n\nNone.\n",
        encoding="utf-8",
    )
    (sidecar / "docs" / "dangling.md").write_text(
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-12\n---\n\n"
        "# Broken\n\nSee [missing](../../src/missing.py).\n",
        encoding="utf-8",
    )
    if sidecar_is_git:
        _git(sidecar, "add", ".")
        _git(sidecar, "commit", "-qm", "sidecar docs")

    cfg = load_config(sidecar)
    db_dir = ensure_agent_practice_docs_dir(sidecar)
    idx = build_index(
        sidecar,
        cfg,
        db_dir / "index.db",
        BuildOptions(semantic=False, cache=True, app_root=upstream),
    )
    try:
        assert "docs/features/alpha.md" in idx.graph.nodes
        code_refs = [
            e
            for e in idx.graph.edges
            if e.src == "src/app.py"
            and e.dst == "docs/features/alpha.md"
            and e.kind == EdgeKind.refers_to
        ]
        assert len(code_refs) == 1
        assert code_refs[0].anchor == "driving-it"

        outbound_kinds = {
            e.kind
            for e in idx.graph.edges
            if e.src == "docs/features/alpha.md"
            and e.dst == "src/app.py"
            and e.resolved
            and e.kind in {EdgeKind.refers_to, EdgeKind.evidence}
        }
        assert outbound_kinds == {EdgeKind.refers_to, EdgeKind.evidence}

        issues = list_issues(idx)
        dangling_srcs = {i.path for i in issues if i.type == "dangling"}
        assert dangling_srcs == {"docs/dangling.md"}
        orphan_paths = {i.path for i in issues if i.type == "orphan"}
        assert "docs/features/alpha.md" not in orphan_paths
    finally:
        idx.close()

    assert not (upstream / ".agent-practice-docs").exists()
    assert (sidecar / ".agent-practice-docs" / "index.db").is_file()
    assert _git(upstream, "status", "--porcelain") == ""
