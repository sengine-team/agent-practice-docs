import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from typer.testing import CliRunner

import docgraph.cli as cli
from docgraph.cli import app
from docgraph.config import Config
from docgraph.indexer import Index
from tests.conftest import make_git_repo

runner = CliRunner()
ROOT_SRC = Path(__file__).resolve().parents[1] / "src"


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def test_check_strict_fails_on_dangling(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--strict", "--repo", str(tmp_path)])
    assert result.exit_code == 1


def test_read_only_graph_commands_do_not_request_semantic_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    calls: list[bool] = []
    original = cli.build_index

    def wrapped(repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True) -> Index:
        calls.append(semantic)
        return original(repo_root, config, db_path, semantic=semantic)

    monkeypatch.setattr(cli, "build_index", wrapped)

    for args in (
        ["show", "docs/a.md", "--repo", str(repo)],
        ["neighbors", "docs/a.md", "--repo", str(repo)],
        ["graph", "--repo", str(repo)],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output

    assert calls == [False, False, False]


def test_search_is_semantic_capable_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph.backend import SqliteFtsBackend
    from docgraph.graph import Graph

    calls: list[bool] = []

    def fake_build_index(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        calls.append(semantic)
        return Index(
            graph=Graph([], []),
            backend=SqliteFtsBackend(db_path),
            config=config,
            repo_root=repo_root,
            bodies={},
            mtimes={},
            reindexed_at="test",
        )

    monkeypatch.setattr(cli, "build_index", fake_build_index)

    result = CliRunner().invoke(cli.app, ["search", "reader", "--repo", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert calls == [True]


def test_embed_daemon_status_command_reports_json(monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed_daemon

    monkeypatch.setattr(
        embed_daemon,
        "daemon_status",
        lambda: {"running": False, "socket": "/tmp/docgraph.sock"},
    )

    result = runner.invoke(app, ["embed-daemon", "status"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["running"] is False
    assert payload["socket"] == "/tmp/docgraph.sock"


def test_embed_daemon_status_command_does_not_spawn_or_load_model(tmp_path: Path) -> None:
    socket_dir = tmp_path / "runtime"
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["DOCGRAPH_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["DOCGRAPH_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )
    code = textwrap.dedent(
        """
        import json
        from typer.testing import CliRunner
        from docgraph.cli import app

        result = CliRunner().invoke(app, ["embed-daemon", "status"])
        print(result.exit_code)
        print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "DOCGRAPH_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "DOCGRAPH_EMBED_SOCKET_DIR": str(socket_dir),
    }

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = result.stdout.splitlines()
    assert lines[0].strip() == "0"
    payload = json.loads("\n".join(lines[1:]))
    assert payload["socket_exists"] is False
    assert payload["connectable"] is False
    assert payload["running"] is False
    assert not import_marker.exists()
    assert not list(socket_dir.glob("*.sock"))
    assert not list(socket_dir.glob("*.meta"))


def test_embed_daemon_stop_command_reports_json(monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed_daemon

    monkeypatch.setattr(
        embed_daemon,
        "stop_daemon",
        lambda: {"ok": True, "stopped": True},
    )

    result = runner.invoke(app, ["embed-daemon", "stop"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload == {"ok": True, "stopped": True}


def test_embed_daemon_stop_command_exits_nonzero_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docgraph import embed_daemon

    monkeypatch.setattr(
        embed_daemon,
        "stop_daemon",
        lambda: {
            "ok": False,
            "stopped": False,
            "reason": "daemon socket is not connectable",
        },
    )

    result = runner.invoke(app, ["embed-daemon", "stop"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["reason"] == "daemon socket is not connectable"


def test_embed_daemon_kill_command_supports_force(monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed_daemon

    calls: list[bool] = []

    def fake_kill_daemon(*, force: bool = False) -> dict[str, object]:
        calls.append(force)
        return {"ok": True, "killed": True, "signal": "SIGKILL" if force else "SIGTERM"}

    monkeypatch.setattr(embed_daemon, "kill_daemon", fake_kill_daemon)

    result = runner.invoke(app, ["embed-daemon", "kill", "--force"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["signal"] == "SIGKILL"
    assert calls == [True]


def test_embed_daemon_kill_command_exits_nonzero_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docgraph import embed_daemon

    monkeypatch.setattr(
        embed_daemon,
        "kill_daemon",
        lambda *, force=False: {
            "ok": False,
            "killed": False,
            "reason": "recorded daemon command mismatch",
        },
    )

    result = runner.invoke(app, ["embed-daemon", "kill", "--force"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["reason"] == "recorded daemon command mismatch"


def test_check_advisory_passes(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--advisory", "--repo", str(tmp_path)])
    assert result.exit_code == 0


def test_check_json_reports_structured_issues(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--json", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)

    assert data["summary"]["by_type"]["dangling"] == 1
    assert data["summary"]["would_block_strict"] is True

    issue = data["issues"][0]
    assert issue["type"] == "dangling"
    assert issue["severity"] == "error"
    assert issue["rule"] == "links.dangling"
    assert issue["id"]


def test_check_baseline_classifies_known_and_new_issues(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".docgraph/issues-baseline.json"

    create_baseline = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--update-baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert create_baseline.exit_code == 0, create_baseline.output

    (tmp_path / "docs/b.md").write_text("# B\n\n[y](missing-b.md)\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "docs/b.md"], check=True)
    result = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)

    summary = data["summary"]["baseline"]
    assert summary["known"] == 1
    assert summary["new"] == 1
    assert summary["resolved"] == 0


def test_check_summary_text_prints_counts(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})

    result = runner.invoke(app, ["check", "--summary", "--repo", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "total=" in result.output
    assert "dangling=1" in result.output
    assert "ERROR dangling" not in result.output


def test_check_baseline_missing_file_errors(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})

    result = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--baseline",
            str(tmp_path / ".docgraph/missing-baseline.json"),
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "baseline file does not exist" in result.output


def test_check_strict_baseline_fails_when_known_issue_becomes_blocking(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".docgraph/issues-baseline.json"

    current = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--repo",
            str(tmp_path),
        ],
    )
    assert current.exit_code == 0, current.output
    issue = json.loads(current.output)["issues"][0]
    baseline.parent.mkdir(exist_ok=True)
    baseline.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "issues": [
                    {
                        "id": issue["id"],
                        "type": issue["type"],
                        "path": issue["path"],
                        "detail": issue["detail"],
                        "severity": "warning",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--strict",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 1, result.output
    checked_issue = json.loads(result.output)["issues"][0]
    assert checked_issue["known"] is True
    assert checked_issue["blocking_in_this_run"] is True


def test_check_strict_with_baseline_only_fails_on_new_blocking_issues(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".docgraph/issues-baseline.json"

    baseline_run = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--update-baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert baseline_run.exit_code == 0, baseline_run.output

    known_only = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--strict",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert known_only.exit_code == 0, known_only.output

    (tmp_path / "docs/b.md").write_text("# B\n\n[y](missing-b.md)\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "docs/b.md"], check=True)
    new_failure = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--strict",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert new_failure.exit_code == 1, new_failure.output


def test_status_exits_zero_and_has_counts(tmp_path: Path):
    """status command over a small repo → node_count > 0, exit 0 (D-3)."""
    import json

    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    result = runner.invoke(app, ["status", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["node_count"] > 0
    assert "edge_count" in data
    assert "issue_count" in data
    assert "reindexed_at" in data


def test_graph_bad_format_errors(tmp_path: Path):
    """--format xml should fail with a clean error, not a KeyError."""
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    result = runner.invoke(app, ["graph", "--repo", str(tmp_path), "--format", "xml"])
    assert result.exit_code != 0


def test_reindex_exits_zero_and_has_node_count(tmp_path: Path):
    """reindex over a small repo → exits 0, prints nodes + reindexed_at."""
    import json

    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    result = runner.invoke(app, ["reindex", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["nodes"] > 0
    assert "edges" in data
    assert "reindexed_at" in data


def test_check_uses_lexical_backend_not_embedder(tmp_path: Path):
    """check command must use SqliteFtsBackend (semantic=False), not HybridBackend."""
    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})

    import docgraph.cli as _cli
    from docgraph.backend import SqliteFtsBackend
    from docgraph.indexer import build_index

    captured: list[tuple[bool, object]] = []

    def _patched_build_index(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        idx = build_index(repo_root, config, db_path, semantic=semantic)
        captured.append((semantic, idx.backend))
        return idx

    import unittest.mock as mock

    with mock.patch.object(_cli, "build_index", _patched_build_index):
        result = runner.invoke(app, ["check", "--repo", str(tmp_path)])

    assert result.exit_code == 0
    assert len(captured) == 1, "build_index should have been called once"
    semantic_flag, backend = captured[0]
    assert semantic_flag is False, "check must call build_index with semantic=False"
    assert isinstance(backend, SqliteFtsBackend), (
        f"check must produce SqliteFtsBackend, got {type(backend).__name__}"
    )


def test_check_lexical_mode_does_not_load_embedder(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    marker = import_marker.as_posix().replace("\\", "\\\\")
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["DOCGRAPH_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["DOCGRAPH_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )

    code = textwrap.dedent(
        """
        from typer.testing import CliRunner
        from docgraph.cli import app
        import sys

        result = CliRunner().invoke(app, ["check", "--strict", "--repo", sys.argv[1]])
        print(result.exit_code)
        print("sentence_transformers" in __import__("sys").modules)
        print("torch" in __import__("sys").modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "DOCGRAPH_EMBEDDING_IMPORT_MARKER": marker,
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    exit_code_str, had_st, had_torch = [line.strip() for line in result.stdout.splitlines()[:3]]
    assert exit_code_str == "0"
    assert had_st == "False"
    assert had_torch == "False"
    assert not import_marker.exists()
