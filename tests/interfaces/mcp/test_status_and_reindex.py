"""MCP status, index health and reindex: baselines, backends and settings source."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest.mock as mock
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from agent_practice_docs.index.indexer import BuildOptions
from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
from agent_practice_docs.semantic.embedding import embed
from tests.conftest import json_object, make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)
from tests.interfaces.mcp.server_support import (
    seed_vectors as _seed_vectors,
)
from tests.semantic.embedding.embed_support import isolate_embed_state

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.indexer import Index


def _docs_db(path: Path, rows: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE VIRTUAL TABLE docs "
            "USING fts5(path UNINDEXED, status UNINDEXED, title, terms, body)"
        )
        con.executemany(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?, '', '', '', '')",
            [(row,) for row in rows],
        )
        con.commit()
    finally:
        con.close()


def test_status_autoreindexes_on_change(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    with mock.patch.object(embed, "is_available", return_value=False):
        tools = build_tools(repo)
        assert tools.status()["node_count"] == 1

        (repo / "docs" / "b.md").write_text("# Beta\n\nnew status-visible doc\n")
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "b"],
            cwd=repo,
            check=True,
            capture_output=True,
        )

        assert tools.status()["node_count"] == 2


def test_agent_practice_docs_index_health_uses_db_baseline_before_building_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/present.md": "# Present\n",
        },
    )
    subprocess.run(
        ["git", "rm", "-q", "docs/missing.md"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "remove"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _docs_db(repo / ".agent-practice-docs" / "index.db", ["docs/missing.md", "docs/present.md"])

    monkeypatch.setattr(
        _srv_state,
        "build_index",
        mock.Mock(side_effect=AssertionError("build_index must not run before health")),
    )

    mcp = _srv.build_server(repo)
    report = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_index_health", {"repo": str(repo)}))
    )

    assert json_object(report["counts"])["missing_from_files"] == 1


def test_agent_practice_docs_index_health_on_cold_repo_does_not_create_agent_practice_docs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    agent_practice_docs_dir = repo / ".agent-practice-docs"
    assert not agent_practice_docs_dir.exists()
    monkeypatch.setattr(
        _srv_state,
        "build_index",
        mock.Mock(side_effect=AssertionError("index health must be read-only")),
    )

    mcp = _srv.build_server(repo)
    report = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_index_health", {"repo": str(repo)}))
    )
    baseline = json_object(report["db_baseline"])

    assert baseline["available"] is False
    assert baseline["reason"] == "missing_db"
    assert not agent_practice_docs_dir.exists()


def test_agent_practice_docs_reindex_health_captures_baseline_before_rebuild(
    tmp_path: Path,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/present.md": "# Present\n",
        },
    )
    subprocess.run(
        ["git", "rm", "-q", "docs/missing.md"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "remove"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    db_path = repo / ".agent-practice-docs" / "index.db"
    _docs_db(db_path, ["docs/missing.md", "docs/present.md"])

    original = _srv_state.build_index
    baseline_seen_by_build: list[bool] = []

    def wrapped_build_index(
        repo_root: Path, config: Config, db: Path, options: BuildOptions | None = None
    ) -> Index:
        con = sqlite3.connect(db)
        try:
            paths = {row[0] for row in con.execute("SELECT path FROM docs")}
        finally:
            con.close()
        baseline_seen_by_build.append("docs/missing.md" in paths)
        return original(repo_root, config, db, options or BuildOptions())

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        result = _mcp_object(
            asyncio.run(
                mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo), "health": True})
            )
        )

    health = json_object(result["health"])
    assert json_object(health["counts"])["missing_from_files"] == 1
    assert baseline_seen_by_build[0] is True


def test_agent_practice_docs_reindex_reloads_include_in_the_same_server(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.cli import app
    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {
            "agent-practice-docs.toml": 'include = ["docs/a.md"]\n',
            "docs/a.md": "# Alpha\n",
            "docs/b.md": "# Beta\n",
        },
    )
    mcp = build_server(repo)
    first = _mcp_object(asyncio.run(mcp.call_tool("agent_practice_docs_reindex", {})))
    assert first["nodes"] == 1

    (repo / "agent-practice-docs.toml").write_text('include = ["docs/*.md"]\n', encoding="utf-8")
    refreshed = _mcp_object(asyncio.run(mcp.call_tool("agent_practice_docs_reindex", {})))
    status = _mcp_object(asyncio.run(mcp.call_tool("agent_practice_docs_status", {})))
    cli = CliRunner().invoke(app, ["reindex", "--repo", str(repo)])
    assert cli.exit_code == 0, cli.output
    assert json_object(json.loads(cli.output))["nodes"] == 2
    assert refreshed["nodes"] == 2
    assert status["node_count"] == 2


def test_agent_practice_docs_reindex_is_lexical_by_default(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped_build_index(
        repo_root: Path, config: Config, db_path: Path, options: BuildOptions | None = None
    ) -> Index:
        options = options or BuildOptions()
        calls.append(options.semantic)
        return original(repo_root, config, db_path, options)

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        asyncio.run(mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo)}))

    assert calls == [False, False]


def test_agent_practice_docs_status_stays_lexical_after_semantic_reindex(tmp_path: Path) -> None:
    """After reindex(semantic=True) then status() on an unchanged corpus, no trailing rebuild."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped_build_index(
        repo_root: Path, config: Config, db_path: Path, options: BuildOptions | None = None
    ) -> Index:
        options = options or BuildOptions()
        calls.append(options.semantic)
        return original(repo_root, config, db_path, options)

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        asyncio.run(
            mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo), "semantic": True})
        )
        count_after_reindex = len(calls)
        status = _mcp_object(
            asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
        )

    # status() on an unchanged corpus must not trigger another build_index call
    assert len(calls) == count_after_reindex
    # semantic_error key is always present in the status payload
    assert "semantic_error" in status


def test_cli_and_mcp_status_share_semantic_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.cli import app
    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    cli_result = CliRunner().invoke(app, ["status", "--repo", str(repo)])
    assert cli_result.exit_code == 0, cli_result.output
    cli_status = json_object(json.loads(cli_result.output))

    mcp = build_server(repo)
    mcp_status = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    expected = {
        "semantic_search_configured": True,
        "semantic_search_backend": "hybrid",
        "semantic_mode": "daemon",
        "semantic_connect_only": True,
        "semantic_device_policy": "auto",
    }
    fields = set(expected)
    assert {key: cli_status[key] for key in fields} == expected
    assert {key: mcp_status[key] for key in fields} == expected


def test_mcp_status_reports_configured_lexical_when_semantic_is_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")

    status = _mcp_object(
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    assert status["semantic_search_configured"] is False
    assert status["semantic_search_backend"] == "lexical"
    assert status["semantic_mode"] == "disabled"


def test_repeated_agent_practice_docs_status_calls_do_not_rebuild_unchanged_repo(
    tmp_path: Path,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped_build_index(
        repo_root: Path, config: Config, db_path: Path, options: BuildOptions | None = None
    ) -> Index:
        options = options or BuildOptions()
        calls.append(options.semantic)
        return original(repo_root, config, db_path, options)

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))

    assert calls == [False]


def test_status_does_not_tear_down_hybrid_on_unchanged_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_practice_docs.interfaces.mcp.state as build_index_module_state

    pytest.importorskip("sqlite_vec")
    from agent_practice_docs.index.store.hybrid import HybridBackend

    tools = build_tools(_repo(tmp_path))
    tools.index.backend = HybridBackend(tools.db)
    tools.semantic = True
    bound = tools.index.backend
    calls: list[bool] = []
    real_build = build_index_module_state.build_index

    def spy_build(
        repo_root: Path, config: Config, db_path: Path, options: BuildOptions | None = None
    ) -> Index:
        calls.append(True)
        return real_build(repo_root, config, db_path, options or BuildOptions())

    monkeypatch.setattr("agent_practice_docs.interfaces.mcp.state.build_index", spy_build)
    out = json_object(tools.status())
    assert tools.index.backend is bound  # not rebuilt
    assert tools.semantic is True  # not downgraded
    assert calls == []  # build_index never called
    assert out["backend"] == "hybrid"


def test_status_reports_disk_embeddings_even_when_backend_is_lexical(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))  # cold = lexical
    _seed_vectors(tools.db, 283)
    out = json_object(tools.status())
    assert out["backend"] == "lexical"
    assert out["embeddings_available"] is True
    assert out["vector_count"] == 283


def test_status_is_torch_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "torch", None)  # any `import torch` now raises
    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.status())  # must not raise
    assert set(out) >= {"backend", "embeddings_available", "vector_count", "semantic_error"}


def test_status_last_query_backend_none_then_reports_served_backend(tmp_path: Path) -> None:
    """``last_query_backend`` starts ``None`` and then reflects what a search actually did."""
    tools = build_tools(_repo(tmp_path))
    before = json_object(tools.status())
    assert "last_query_backend" in before
    assert before["last_query_backend"] is None

    envelope = tools.find_docs("reader state")
    retrieval = json_object(envelope["retrieval"])

    after = json_object(tools.status())
    assert after["last_query_backend"] == retrieval["backend"]


def test_mcp_status_tool_reports_last_query_backend(tmp_path: Path) -> None:
    """Compares against the search's own reported backend rather than assuming lexical:

    whether a real search resolves to ``"lexical"`` or ``"hybrid"`` depends on what
    semantic runtime is actually available in the environment running this test.
    """
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)

    before = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert before["last_query_backend"] is None

    search_result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_search", {"query": "reader state", "repo": str(repo)}
            )
        )
    )
    retrieval = json_object(search_result["retrieval"])

    after = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert after["last_query_backend"] == retrieval["backend"]


def test_reindex_reports_selected_backend(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.reindex(semantic=False))
    assert out["semantic_backend"] == "lexical"
    assert out["semantic_warning"] is None


def test_reindex_clears_stale_serving_fallback(tmp_path: Path) -> None:
    from agent_practice_docs.semantic.embedding import embed as _embed

    tools = build_tools(_repo(tmp_path))
    _embed.record_serving_fallback("prior search failure")  # stale from an earlier search
    out = json_object(tools.reindex(semantic=False))
    assert out["semantic_warning"] is None  # this build had no semantic issue


def test_mcp_status_reports_settings_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    path = tmp_path / "machine-settings.toml"
    path.write_text('[semantic]\ndevice = "cpu"\n', encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))

    status = _mcp_object(
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    assert status["semantic_settings_source"] == str(path)
    assert status["semantic_device_policy"] == "cpu"


def test_mcp_status_with_invalid_settings_file_reports_the_error_and_lexical_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    path = tmp_path / "machine-settings.toml"
    path.write_text('[semantic]\nmode = "everywhere"\n', encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    isolate_embed_state(monkeypatch)

    status = _mcp_object(
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    assert status["semantic_mode"] == "disabled"
    error = status["semantic_settings_error"]
    assert isinstance(error, str)
    assert str(path) in error
    assert "semantic.mode" in error

    tools = build_tools(repo)
    assert json_object(tools.reindex(semantic=False))["semantic_warning"] is None
    found = json_object(tools.find_docs("reader state"))
    assert json_object(found["retrieval"])["backend"] == "lexical"
    assert found["results"], "lexical search must still answer with an invalid settings file"
