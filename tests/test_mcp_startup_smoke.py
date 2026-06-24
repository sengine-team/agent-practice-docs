from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from scripts import mcp_startup_smoke


def test_find_docs_smoke_requires_query_outside_fixture_repo(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["mcp_startup_smoke.py", "--call-find-docs"])

    assert mcp_startup_smoke.main() == 2
    assert "--call-find-docs requires --find-query" in capsys.readouterr().err


def test_expect_path_requires_find_docs_call(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mcp_startup_smoke.py",
            "--find-query",
            "repo-wide doc discovery",
            "--expect-path",
            "docs/self.md",
        ],
    )

    assert mcp_startup_smoke.main() == 2
    assert "--expect-path requires --call-find-docs" in capsys.readouterr().err


def test_find_hit_assertion_uses_configured_expected_path() -> None:
    result: dict[str, object] = {"structuredContent": {"result": [{"path": "docs/self.md"}]}}

    mcp_startup_smoke.assert_find_hits(result, ["docs/self.md"])
    with pytest.raises(RuntimeError, match="docs/missing.md"):
        mcp_startup_smoke.assert_find_hits(result, ["docs/missing.md"])


def test_status_assertion_requires_expected_backend_and_embeddings() -> None:
    hybrid: dict[str, object] = {
        "structuredContent": {"result": {"backend": "hybrid", "embeddings_available": True}}
    }
    lexical: dict[str, object] = {
        "structuredContent": {"result": {"backend": "lexical", "embeddings_available": False}}
    }
    hybrid_without_embeddings: dict[str, object] = {
        "structuredContent": {"result": {"backend": "hybrid", "embeddings_available": False}}
    }

    mcp_startup_smoke.assert_status(hybrid, "hybrid")
    with pytest.raises(RuntimeError, match="expected backend 'hybrid'"):
        mcp_startup_smoke.assert_status(lexical, "hybrid")
    with pytest.raises(RuntimeError, match="embeddings_available=true"):
        mcp_startup_smoke.assert_status(hybrid_without_embeddings, "hybrid")


def test_load_mcp_command_reads_startup_and_tool_timeouts(tmp_path: Path) -> None:
    manifest = tmp_path / "plugin.json"
    manifest.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": "uvx",
                        "args": ["--from", "docgraph-mcp[semantic]", "docgraph-mcp"],
                        "startup_timeout_sec": 180,
                        "tool_timeout_sec": 600,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    command = mcp_startup_smoke.load_mcp_command(manifest)

    assert command.command == "uvx"
    assert command.args == ["--from", "docgraph-mcp[semantic]", "docgraph-mcp"]
    assert command.startup_timeout_sec == 180
    assert command.tool_timeout_sec == 600
