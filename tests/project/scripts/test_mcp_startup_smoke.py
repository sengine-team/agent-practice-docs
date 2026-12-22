from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from scripts import mcp_startup_smoke

ROOT_SRC = Path(__file__).resolve().parents[3] / "src"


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
    result: dict[str, object] = {
        "structuredContent": {
            "result": {
                "retrieval": {"backend": "lexical", "degraded": False},
                "results": [{"path": "docs/self.md"}],
            }
        }
    }

    mcp_startup_smoke.assert_find_hits(result, ["docs/self.md"])
    with pytest.raises(RuntimeError, match=r"docs/missing\.md"):
        mcp_startup_smoke.assert_find_hits(result, ["docs/missing.md"])


@pytest.mark.parametrize(
    "retrieval",
    [
        {"degraded": False},
        {"backend": "lexical", "degraded_reason": None},
        {"backend": "lexical", "degraded": False, "degraded_reason": "unexpected"},
        {"backend": "lexical", "degraded": True},
        {"backend": "lexical", "degraded": True, "degraded_reason": ""},
    ],
)
def test_find_hit_assertion_rejects_ambiguous_retrieval_metadata(
    retrieval: dict[str, object],
) -> None:
    result: dict[str, object] = {
        "structuredContent": {"result": {"retrieval": retrieval, "results": []}}
    }

    with pytest.raises((RuntimeError, TypeError), match=r"backend|degraded|healthy"):
        mcp_startup_smoke.assert_find_hits(result, [])


def test_find_hit_assertion_accepts_concrete_degradation_reason() -> None:
    result: dict[str, object] = {
        "structuredContent": {
            "result": {
                "retrieval": {
                    "backend": "lexical",
                    "degraded": True,
                    "degraded_reason": "shared daemon unreachable",
                },
                "results": [],
            }
        }
    }

    mcp_startup_smoke.assert_find_hits(result, [])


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

    assert "agent_practice_docs_search" in mcp_startup_smoke.EXPECTED_TOOLS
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
                    "agent-practice-docs": {
                        "command": "uvx",
                        "args": [
                            "--from",
                            "agent-practice-docs[semantic]",
                            "agent-practice-docs",
                            "mcp",
                        ],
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
    assert command.args == ["--from", "agent-practice-docs[semantic]", "agent-practice-docs", "mcp"]
    assert command.startup_timeout_sec == 180
    assert command.tool_timeout_sec == 600


def test_load_mcp_command_reads_manifest_env(tmp_path: Path) -> None:
    manifest = tmp_path / "plugin.json"
    manifest.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "uvx",
                        "args": ["agent-practice-docs", "mcp"],
                        "startup_timeout_sec": 180,
                        "tool_timeout_sec": 600,
                        "env": {
                            "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
                            "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    command = mcp_startup_smoke.load_mcp_command(manifest)

    assert command.env == {
        "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
        "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
    }


def test_load_mcp_command_defaults_env_to_empty_when_absent(tmp_path: Path) -> None:
    manifest = tmp_path / "plugin.json"
    manifest.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "uvx",
                        "args": ["agent-practice-docs", "mcp"],
                        "startup_timeout_sec": 180,
                        "tool_timeout_sec": 600,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    command = mcp_startup_smoke.load_mcp_command(manifest)

    assert command.env == {}


def test_load_mcp_command_rejects_non_string_env_values(tmp_path: Path) -> None:
    manifest = tmp_path / "plugin.json"
    manifest.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "agent-practice-docs": {
                        "command": "uvx",
                        "args": ["agent-practice-docs", "mcp"],
                        "startup_timeout_sec": 180,
                        "tool_timeout_sec": 600,
                        "env": {"AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC": 30},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(TypeError, match="env must be a string"):
        mcp_startup_smoke.load_mcp_command(manifest)


def test_merge_env_layers_manifest_over_ambient_and_manifest_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "local")
    monkeypatch.setenv("AMBIENT_ONLY", "keep-me")

    merged = mcp_startup_smoke.merge_env(
        {
            "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
            "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
        },
        disable_semantic=False,
    )

    # Ambient values survive when the manifest does not override them.
    assert merged["AMBIENT_ONLY"] == "keep-me"
    # Manifest values WIN over the ambient os.environ.
    assert merged["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] == "daemon"
    assert merged["AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY"] == "1"
    assert "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC" not in merged


def test_merge_env_disable_semantic_overrides_manifest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)

    merged = mcp_startup_smoke.merge_env(
        {"AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "0"},
        disable_semantic=True,
    )

    assert merged["AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC"] == "1"


def test_manifest_env_reaches_built_stdio_server_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mcp.client.stdio import StdioServerParameters

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "local")

    command = mcp_startup_smoke.McpCommand(
        command="uvx",
        args=["agent-practice-docs", "mcp"],
        startup_timeout_sec=30,
        tool_timeout_sec=30,
        env={
            "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
            "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
        },
    )

    # Build the env the same way _smoke does, then hand it to StdioServerParameters.
    env = mcp_startup_smoke.merge_env(command.env, disable_semantic=False)
    params = StdioServerParameters(command=command.command, args=command.args, env=env)

    assert params.env is not None
    # Manifest env reaches the built server parameters and wins over os.environ.
    assert params.env["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] == "daemon"
    assert params.env["AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY"] == "1"


def test_status_backend_extracts_backend_and_embeddings_flag() -> None:
    hybrid: dict[str, object] = {
        "structuredContent": {"result": {"backend": "hybrid", "embeddings_available": True}}
    }
    lexical: dict[str, object] = {
        "structuredContent": {"result": {"backend": "lexical", "embeddings_available": False}}
    }

    assert mcp_startup_smoke.status_backend(hybrid) == ("hybrid", True)
    assert mcp_startup_smoke.status_backend(lexical) == ("lexical", False)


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
                    "agent-practice-docs": {
                        "command": sys.executable,
                        "args": [
                            "-c",
                            "from agent_practice_docs.interfaces.cli import app; app()",
                            "mcp",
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
                    "agent-practice-docs": {
                        "command": sys.executable,
                        "args": [
                            "-c",
                            "from agent_practice_docs.interfaces.cli import app; app()",
                            "mcp",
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
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)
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
