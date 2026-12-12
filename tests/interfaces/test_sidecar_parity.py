from __future__ import annotations

import asyncio
import json
import subprocess
from typing import TYPE_CHECKING, cast

from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import pytest
    from mcp.server.fastmcp import FastMCP


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_upstream(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "user.email", "test@example.com")
    (path / "src").mkdir()
    (path / "src" / "engine.py").write_text(
        "# Doc: docs/features/alpha.md#driving-it\ndef run() -> int:\n    return 1\n",
        encoding="utf-8",
    )
    _git(path, "add", "src/engine.py")
    _git(path, "commit", "-qm", "initial upstream")
    return path


def _seed_sidecar_docs(sidecar: Path) -> None:
    (sidecar / "docs" / "features").mkdir(parents=True, exist_ok=True)
    (sidecar / "docs" / "handoff").mkdir(parents=True, exist_ok=True)
    (sidecar / "docs" / "features" / "README.md").write_text(
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-12\n---\n\n"
        "# Feature Index\n\n- [Alpha](alpha.md)\n",
        encoding="utf-8",
    )
    (sidecar / "docs" / "features" / "alpha.md").write_text(
        "---\nkind: feature\nstatus: active\nlast_verified: 2026-12-12\n---\n\n"
        "# Alpha Engine\n\n## Agent Index\n\n"
        "- **Kind:** feature\n- **Status:** active\n- **Last verified:** 2026-12-12\n"
        "- **Evidence:** `src/engine.py`\n\n"
        "## Sub-features\n\nTracks [engine](../../src/engine.py).\n\n"
        "## How to get to it\n\nRun alpha.\n\n"
        "## Driving it\n\nCall engine.\n\n"
        "## Gotchas\n\nNone.\n",
        encoding="utf-8",
    )
    (sidecar / "docs" / "orphan-note.md").write_text(
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-12\n---\n\n"
        "# Orphan Note\n\nUnlinked note about alpha.\n",
        encoding="utf-8",
    )
    (sidecar / "docs" / "handoff" / "2026-12-12-120000-sidecar-check.md").write_text(
        "---\nstatus: active\nscope: sidecar\nworktree: main\nbranch: master\n---\n\n"
        "# Handoff\n\n## Pointers\n\n- `src/engine.py`\n- `docs/features/alpha.md`\n",
        encoding="utf-8",
    )


def _strip_volatile(value: object) -> object:
    if isinstance(value, dict):
        d = cast("dict[str, object]", value)
        return {
            k: _strip_volatile(v) for k, v in d.items() if k not in {"reindexed_at", "duration_ms"}
        }
    if isinstance(value, list):
        return [_strip_volatile(x) for x in cast("list[object]", value)]
    return value


def _call_mcp(server: FastMCP, name: str, args: dict[str, object]) -> object:
    raw: object = asyncio.run(server.call_tool(name, args))
    if isinstance(raw, tuple):
        raw = cast("tuple[object, ...]", raw)[0]
    blocks = cast("Sequence[object]", raw)
    if not blocks:
        return []
    first_text = getattr(blocks[0], "text", None)
    if len(blocks) == 1 and isinstance(first_text, str):
        return json.loads(first_text)
    return [json.loads(str(getattr(b, "text", "null"))) for b in blocks]


def test_cli_and_mcp_parity_across_upstream_sidecar_and_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_SIDECAR", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")
    runner = CliRunner()

    upstream = _init_upstream(tmp_path / "upstream")
    sidecar = tmp_path / "sidecar"
    worktree = tmp_path / "upstream-wt"
    _git(upstream, "worktree", "add", "-q", "-b", "wt-parity", str(worktree))

    # Bootstrap via `agent-practice-docs sidecar init <upstream> <sidecar>`.
    init_res = runner.invoke(app, ["sidecar", "init", str(upstream), str(sidecar)])
    assert init_res.exit_code == 0, init_res.output
    assert (upstream / ".git" / "info" / "agent-practice-sidecar").is_file()
    assert (sidecar / "sidecar.toml").is_file()
    assert (sidecar / "agent-practice-docs.toml").is_file()
    assert _git(upstream, "status", "--porcelain") == ""
    assert _git(worktree, "status", "--porcelain") == ""

    _seed_sidecar_docs(sidecar)

    def run_cli_suite(target: Path) -> dict[str, tuple[int, object]]:
        monkeypatch.chdir(target)
        out: dict[str, tuple[int, object]] = {}
        for key, argv, is_json in [
            ("reindex", ["reindex"], True),
            ("check", ["check", "--json"], True),
            ("search", ["search", "Alpha", "--json"], True),
            ("graph", ["graph", "--format", "json"], True),
            ("neighbors", ["neighbors", "docs/features/alpha.md"], False),
            ("show", ["show", "docs/features/alpha.md", "--body-mode", "headings", "--json"], True),
            ("status", ["status"], True),
            ("context_init", ["context-init"], False),
            ("handoff_list", ["handoff", "list", "--json"], True),
            (
                "handoff_ptrs",
                ["handoff", "check-pointers", "docs/handoff/2026-12-12-120000-sidecar-check.md"],
                False,
            ),
        ]:
            res = runner.invoke(app, argv)
            payload: object = _strip_volatile(json.loads(res.stdout)) if is_json else res.stdout
            out[key] = (res.exit_code, payload)
        return out

    up_cli = run_cli_suite(upstream)
    sc_cli = run_cli_suite(sidecar)
    wt_cli = run_cli_suite(worktree)

    assert up_cli == sc_cli
    assert up_cli == wt_cli
    assert up_cli["check"][0] == 0
    assert "src/engine.py" in str(up_cli["neighbors"][1])
    assert up_cli["handoff_ptrs"][0] == 0

    # MCP parity across upstream, sidecar, and linked git worktree.
    def run_mcp_suite(target: Path) -> dict[str, object]:
        server = build_server(target)
        return {
            "reindex": _strip_volatile(_call_mcp(server, "agent_practice_docs_reindex", {})),
            "check": _strip_volatile(_call_mcp(server, "agent_practice_docs_check", {})),
            "search": _strip_volatile(
                _call_mcp(server, "agent_practice_docs_search", {"query": "Alpha"})
            ),
            "graph": _strip_volatile(_call_mcp(server, "agent_practice_docs_graph", {})),
            "neighbors": _strip_volatile(
                _call_mcp(
                    server, "agent_practice_docs_neighbors", {"path": "docs/features/alpha.md"}
                )
            ),
            "show": _strip_volatile(
                _call_mcp(
                    server,
                    "agent_practice_docs_show",
                    {"path": "docs/features/alpha.md", "body_mode": "headings"},
                )
            ),
            "status": _strip_volatile(_call_mcp(server, "agent_practice_docs_status", {})),
            "context_init": _strip_volatile(
                _call_mcp(server, "agent_practice_docs_context_init", {})
            ),
            "handoff_list": _strip_volatile(
                _call_mcp(server, "agent_practice_docs_handoff_list", {})
            ),
        }

    up_mcp = run_mcp_suite(upstream)
    sc_mcp = run_mcp_suite(sidecar)
    wt_mcp = run_mcp_suite(worktree)

    assert up_mcp == sc_mcp
    assert up_mcp == wt_mcp

    # Zero-pollution guarantees: no writes or state dirs in upstream or worktree.
    assert not (upstream / ".agent-practice-docs").exists()
    assert not (worktree / ".agent-practice-docs").exists()
    assert (sidecar / ".agent-practice-docs" / "index.db").is_file()
    assert _git(upstream, "status", "--porcelain") == ""
    assert _git(worktree, "status", "--porcelain") == ""


def test_context_init_with_sidecar_flag_links_and_keeps_upstream_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_SIDECAR", raising=False)
    runner = CliRunner()
    upstream = _init_upstream(tmp_path / "upstream")
    sidecar = tmp_path / "sidecar-ctx"

    res = runner.invoke(app, ["context-init", "--repo", str(upstream), "--sidecar", str(sidecar)])
    assert res.exit_code == 0, res.output
    assert (upstream / ".git" / "info" / "agent-practice-sidecar").read_text(
        encoding="utf-8"
    ).strip() == str(sidecar.resolve())
    assert (sidecar / "sidecar.toml").is_file()
    assert (sidecar / "AGENTS.md").is_file()
    assert not (upstream / "AGENTS.md").exists()
    assert _git(upstream, "status", "--porcelain") == ""
