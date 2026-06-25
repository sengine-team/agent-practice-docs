from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from scripts import mcp_startup_smoke

ROOT_SRC = Path(__file__).resolve().parents[1] / "src"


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


def test_tool_call_payloads_include_explicit_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"

    assert "docgraph_search" in mcp_startup_smoke.EXPECTED_TOOLS
    assert "find_docs" not in mcp_startup_smoke.EXPECTED_TOOLS
    assert mcp_startup_smoke.find_docs_tool_args("needle", 5, repo) == {
        "query": "needle",
        "limit": 5,
        "repo": str(repo),
    }
    assert mcp_startup_smoke.status_tool_args(repo) == {"repo": str(repo)}


def test_tool_call_payloads_omit_repo_when_not_configured() -> None:
    assert mcp_startup_smoke.find_docs_tool_args("needle", 5, None) == {
        "query": "needle",
        "limit": 5,
    }
    assert mcp_startup_smoke.status_tool_args(None) == {}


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


def test_mcp_startup_smoke_accepts_repo_and_runs_in_non_git_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from tests.conftest import make_git_repo

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(
        repo_root,
        {
            "docs/a.md": "# Alpha\n\nboundary smoke token\n",
        },
    )
    host = tmp_path / "host"
    host.mkdir()
    manifest = tmp_path / "plugin.json"
    manifest.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": sys.executable,
                        "args": [
                            "-c",
                            "from docgraph.server import main; main()",
                        ],
                        "startup_timeout_sec": 30,
                        "tool_timeout_sec": 30,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    pythonpath = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv(
        "PYTHONPATH", str(ROOT_SRC) + (os.pathsep + pythonpath if pythonpath else "")
    )
    monkeypatch.chdir(host)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mcp_startup_smoke.py",
            "--manifest",
            str(manifest),
            "--repo",
            str(repo),
            "--disable-semantic",
            "--timeout-sec",
            "20",
            "--cwd",
            str(host),
        ],
    )

    assert mcp_startup_smoke.main() == 0
    assert "MCP startup smoke passed" in capsys.readouterr().out


def test_mcp_startup_smoke_missing_repo_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    manifest = tmp_path / "plugin.json"
    manifest.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "docgraph": {
                        "command": sys.executable,
                        "args": [
                            "-c",
                            "from docgraph.server import main; main()",
                        ],
                        "startup_timeout_sec": 30,
                        "tool_timeout_sec": 30,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    host = tmp_path / "host"
    host.mkdir()

    pythonpath = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv(
        "PYTHONPATH", str(ROOT_SRC) + (os.pathsep + pythonpath if pythonpath else "")
    )
    monkeypatch.setenv("DOCGRAPH_DISABLE_SEMANTIC", "1")
    monkeypatch.delenv("DOCGRAPH_REPO", raising=False)
    monkeypatch.chdir(host)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mcp_startup_smoke.py",
            "--manifest",
            str(manifest),
            "--call-find-docs",
            "--find-query",
            "boundary",
            "--disable-semantic",
            "--timeout-sec",
            "20",
            "--cwd",
            str(host),
        ],
    )

    assert mcp_startup_smoke.main() == 1
    assert "MCP startup smoke failed" in capsys.readouterr().err


def test_exception_group_failure_reports_nested_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_run(*_args: object, **_kwargs: object) -> None:
        raise ExceptionGroup(
            "unhandled errors in a TaskGroup",
            [RuntimeError("expected backend 'hybrid'; got 'lexical'")],
        )

    def fake_load_mcp_command(_manifest: Path) -> mcp_startup_smoke.McpCommand:
        return mcp_startup_smoke.McpCommand("cmd", [], 30, 30)

    monkeypatch.setattr(
        mcp_startup_smoke,
        "load_mcp_command",
        fake_load_mcp_command,
    )
    monkeypatch.setattr(mcp_startup_smoke.anyio, "run", fake_run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mcp_startup_smoke.py",
            "--manifest",
            "dummy.json",
            "--cwd",
            ".",
        ],
    )

    assert mcp_startup_smoke.main() == 1
    err = capsys.readouterr().err
    assert "MCP startup smoke failed" in err
    assert "expected backend 'hybrid'; got 'lexical'" in err


def test_base_exception_group_failure_reports_nested_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class SmokeBaseError(BaseException):
        pass

    def fake_run(*_args: object, **_kwargs: object) -> None:
        raise BaseExceptionGroup(
            "unhandled base errors in a TaskGroup",
            [RuntimeError("expected backend 'hybrid'; got 'lexical'"), SmokeBaseError("stop")],
        )

    def fake_load_mcp_command(_manifest: Path) -> mcp_startup_smoke.McpCommand:
        return mcp_startup_smoke.McpCommand("cmd", [], 30, 30)

    monkeypatch.setattr(
        mcp_startup_smoke,
        "load_mcp_command",
        fake_load_mcp_command,
    )
    monkeypatch.setattr(mcp_startup_smoke.anyio, "run", fake_run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mcp_startup_smoke.py",
            "--manifest",
            "dummy.json",
            "--cwd",
            ".",
        ],
    )

    assert mcp_startup_smoke.main() == 1
    err = capsys.readouterr().err
    assert "MCP startup smoke failed" in err
    assert "expected backend 'hybrid'; got 'lexical'" in err
    assert "SmokeBaseError: stop" in err
