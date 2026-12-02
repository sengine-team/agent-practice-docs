from __future__ import annotations

import contextlib
import json
import os
import socket
import sqlite3
import stat
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from typer.testing import CliRunner

from agent_practice_docs.core.config import Config
from agent_practice_docs.index.indexer import Index
from agent_practice_docs.interfaces.cli import app, common, workflow_commands
from tests.conftest import json_list, json_object, json_string, make_git_repo

if TYPE_CHECKING:
    from collections.abc import Generator

runner = CliRunner()
ROOT_SRC = Path(__file__).resolve().parents[1] / "src"


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def _seed_vectors(db_path: Path, model_id: str, count: int) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE IF NOT EXISTS vec_meta (model_id TEXT, revision TEXT, dim INTEGER)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS chunk_meta ("
        " chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_path TEXT NOT NULL,"
        " heading TEXT, body_hash TEXT NOT NULL)"
    )
    con.execute(
        "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
        (model_id, "rev-x", 1024),
    )
    for i in range(count):
        con.execute(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
            (f"d{i}.md", None, "h"),
        )
    con.commit()
    con.close()


_PARITY_FILES = {
    "docs/a.md": (
        "# Alpha\n\n"
        "## Agent Index\n\n"
        "- **Kind:** spec\n"
        "- **Status:** active\n\n"
        "## Open Questions\n\n"
        "Q1 reader state\n"
        "Q2 reader state\n\n"
        "## Next Steps\n\n"
        "do things\n"
    ),
    "docs/b.md": "# Beta\n\nreader state body\n",
}


def _strip_stamp(rows: object) -> object:
    """Recursively drop the build-time reindexed_at so structural parity can be asserted.

    Recursive because the search envelope nests rows (each carrying its own
    ``reindexed_at``) under ``results``, alongside a ``retrieval`` object that carries
    none at all — unlike the flat row lists and single-``get_doc``-payload shapes this
    also compares, which only ever needed a shallow strip.
    """
    if isinstance(rows, list):
        return [_strip_stamp(r) for r in cast(list[object], rows)]
    if isinstance(rows, dict):
        return {
            k: _strip_stamp(v)
            for k, v in cast(dict[str, object], rows).items()
            if k != "reindexed_at"
        }
    return rows


def test_search_json_parity_with_mcp_tool(tmp_path: Path):
    from agent_practice_docs.interfaces.mcp.state import build_tools

    repo = _repo(tmp_path, _PARITY_FILES)
    result = runner.invoke(
        app, ["search", "reader state", "--json", "--view", "compact", "--repo", str(repo)]
    )
    assert result.exit_code == 0, result.output
    cli_rows = json.loads(result.output)

    mcp_rows = build_tools(repo).find_docs("reader state", view="compact")

    assert _strip_stamp(cli_rows) == _strip_stamp(mcp_rows)


def test_lifecycle_caution_is_shared_by_cli_search_show_and_mcp(tmp_path: Path) -> None:
    """An inferred live status carries the checker's qualification at every retrieval entrypoint."""
    from agent_practice_docs.index.lifecycle import LEGACY_UNVERIFIED_DETAIL
    from agent_practice_docs.interfaces.mcp.state import build_tools

    repo = _repo(
        tmp_path,
        {
            "agent-practice-docs.toml": (
                'roots = ["docs"]\n\n'
                "[infer]\n"
                '"specs/**" = { kind = "spec", status = "active" }\n\n'
                "[workflow]\n"
                "enabled = true\n"
                "legacy_unverified = true\n"
            ),
            "docs/specs/inferred.md": "# Inferred\n\nneeds lifecycle review\n",
            "docs/specs/declared.md": (
                "# Declared\n\n## Agent Index\n\n- **Status:** active\n\ndeclared lifecycle state\n"
            ),
        },
    )
    tools = build_tools(repo)

    plain_search = runner.invoke(app, ["search", "inferred", "--repo", str(repo)])
    assert plain_search.exit_code == 0, plain_search.output
    assert LEGACY_UNVERIFIED_DETAIL in plain_search.output

    cli_search = runner.invoke(
        app,
        ["search", "inferred", "--view", "compact", "--json", "--repo", str(repo)],
    )
    assert cli_search.exit_code == 0, cli_search.output
    cli_result = json_object(json.loads(cli_search.output))
    cli_row = json_object(json_list(cli_result["results"])[0])
    assert cli_row["status"] == "active"
    assert cli_row["caution"] == LEGACY_UNVERIFIED_DETAIL

    mcp_result = tools.find_docs("inferred", view="compact")
    mcp_row = json_object(json_list(mcp_result["results"])[0])
    assert mcp_row["status"] == "active"
    assert mcp_row["caution"] == LEGACY_UNVERIFIED_DETAIL

    cli_show = runner.invoke(app, ["show", "docs/specs/inferred.md", "--json", "--repo", str(repo)])
    assert cli_show.exit_code == 0, cli_show.output
    cli_node = json_object(json_object(json.loads(cli_show.output))["node"])
    assert cli_node["caution"] == LEGACY_UNVERIFIED_DETAIL

    plain_show = runner.invoke(app, ["show", "docs/specs/inferred.md", "--repo", str(repo)])
    assert plain_show.exit_code == 0, plain_show.output
    assert LEGACY_UNVERIFIED_DETAIL in plain_show.output

    mcp_node = json_object(tools.get_doc("docs/specs/inferred.md")["node"])
    assert mcp_node["caution"] == LEGACY_UNVERIFIED_DETAIL

    declared_result = tools.find_docs("declared", view="compact")
    declared_row = json_object(json_list(declared_result["results"])[0])
    assert declared_row["status"] == "active"
    assert declared_row["caution"] is None


def test_search_audience_flag_filters(tmp_path: Path):
    repo = _repo(
        tmp_path,
        {
            "docs/a.md": (
                "# Alpha\n\n## Agent Index\n\n"
                "- **Kind:** spec\n- **Audience:** reference\n\nreader state\n"
            ),
            "docs/b.md": (
                "# Beta\n\n## Agent Index\n\n"
                "- **Kind:** spec\n- **Audience:** how-to\n\nreader state\n"
            ),
        },
    )
    result = runner.invoke(
        app,
        ["search", "reader state", "--audience", "reference", "--json", "--repo", str(repo)],
    )
    assert result.exit_code == 0, result.output
    rows = json_object(json.loads(result.output))["results"]
    assert isinstance(rows, list)
    paths = {json_string(json_object(row)["path"]) for row in rows}
    assert paths == {"docs/a.md"}


def test_search_json_parity_default_snippet_view(tmp_path: Path):
    from agent_practice_docs.interfaces.mcp.state import build_tools

    repo = _repo(tmp_path, _PARITY_FILES)
    result = runner.invoke(app, ["search", "reader state", "--json", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    cli_rows = json.loads(result.output)

    mcp_rows = build_tools(repo).find_docs("reader state")  # default snippet view

    assert _strip_stamp(cli_rows) == _strip_stamp(mcp_rows)


def test_show_json_parity_with_mcp_tool(tmp_path: Path):
    from agent_practice_docs.interfaces.mcp.state import build_tools

    repo = _repo(tmp_path, _PARITY_FILES)
    args = ["docs/a.md", "--section", "Open Questions", "--max-chars", "12"]
    result = runner.invoke(app, ["show", *args, "--json", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    cli_payload = json.loads(result.output)

    mcp_payload = build_tools(repo).get_doc(
        "docs/a.md", body_mode="section", heading="Open Questions", max_chars=12
    )

    assert _strip_stamp(cli_payload) == _strip_stamp(mcp_payload)


def test_show_json_parity_full_body(tmp_path: Path):
    from agent_practice_docs.interfaces.mcp.state import build_tools

    repo = _repo(tmp_path, _PARITY_FILES)
    result = runner.invoke(
        app, ["show", "docs/a.md", "--body-mode", "full", "--json", "--repo", str(repo)]
    )
    assert result.exit_code == 0, result.output
    cli_payload = json.loads(result.output)

    mcp_payload = build_tools(repo).get_doc("docs/a.md", body_mode="full")

    assert _strip_stamp(cli_payload) == _strip_stamp(mcp_payload)


def test_show_body_mode_full_emits_body(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nthe body text here\n"})
    result = runner.invoke(app, ["show", "docs/a.md", "--body-mode", "full", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert "the body text here" in result.output  # body now emitted (gap closed)


def test_show_section_missing_lists_available_headings(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n## Real Section\n\nx\n"})
    result = runner.invoke(
        app, ["show", "docs/a.md", "--section", "Nope", "--json", "--repo", str(repo)]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["error"] == "heading_not_found"
    slugs = {h["slug"] for h in payload["available_headings"]}
    assert "real-section" in slugs
    assert "body" not in payload


def test_show_range_with_max_chars_json(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nline three here\nline four here\n"})
    result = runner.invoke(
        app,
        ["show", "docs/a.md", "--range", "3:4", "--max-chars", "5", "--json", "--repo", str(repo)],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["truncated"] is True
    assert payload["returned_chars"] == 5
    assert payload["start_line"] == 3 and payload["end_line"] == 4
    assert len(payload["body"]) == 5


@pytest.mark.parametrize(
    "args",
    [
        ["show", "docs/a.md", "--range", "5:2"],  # invalid range (start > end)
        ["show", "docs/a.md", "--range", "1:2", "--max-chars", "-1"],  # negative max-chars
        ["show", "docs/a.md", "--body-mode", "bogus"],  # unknown body-mode
        ["show", "docs/a.md", "--section", "X", "--range", "1:2"],  # conflicting selectors
        ["search", "q", "--view", "bogus"],  # unknown view
    ],
)
def test_summary_mode_bad_flags_exit_nonzero(tmp_path: Path, args: list[str]):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, [*args, "--repo", str(repo)])
    assert result.exit_code != 0, result.output


def test_check_strict_fails_on_dangling(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--strict", "--repo", str(tmp_path)])
    assert result.exit_code == 1


def test_read_only_graph_commands_do_not_request_semantic_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    calls: list[bool] = []
    original = common.build_index

    def wrapped(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        calls.append(semantic)
        return original(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    monkeypatch.setattr(common, "build_index", wrapped)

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
    from agent_practice_docs.index.graph import Graph
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    calls: list[bool] = []

    def fake_build_index(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        del cache  # accepted for interface compatibility; not used in this stub
        calls.append(semantic)
        return Index(
            graph=Graph([], []),
            backend=SqliteFtsBackend(db_path),
            config=config,
            repo_root=repo_root,
            bodies={},
            mtimes={},
            reindexed_at="test",
            reference_edges=reference_edges,
        )

    monkeypatch.setattr(common, "build_index", fake_build_index)

    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nreader\n"})
    result = CliRunner().invoke(app, ["search", "reader", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    assert calls == [True]


def test_embed_daemon_status_command_reports_json(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.setattr(
        control,
        "daemon_status",
        lambda: {"running": False, "socket": "/tmp/agent-practice-docs.sock"},
    )

    result = runner.invoke(app, ["embed-daemon", "status"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["running"] is False
    assert payload["socket"] == "/tmp/agent-practice-docs.sock"


def test_embed_daemon_start_spawns_socket_and_reports_without_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`start` brings the socket up via ensure_daemon and reports status; it never loads
    the model (no embed.ensure_loaded / no status op that kicks the loader)."""
    from agent_practice_docs.semantic.daemon_client import control
    from agent_practice_docs.semantic.embedding import embed

    calls = {"ensure": 0}

    def fake_ensure(path: object = None) -> None:
        calls["ensure"] += 1

    def fail_load() -> bool:
        raise AssertionError("start must not load the model")

    monkeypatch.setattr(control, "ensure_daemon", fake_ensure)
    monkeypatch.setattr(embed, "ensure_loaded", fail_load)
    monkeypatch.setattr(
        control,
        "daemon_status",
        lambda: {"running": True, "connectable": True, "socket": "/tmp/agent-practice-docs.sock"},
    )

    result = runner.invoke(app, ["embed-daemon", "start"])

    assert result.exit_code == 0, result.output
    assert calls["ensure"] == 1
    payload = json.loads(result.output)
    assert payload["running"] is True
    assert payload["connectable"] is True


def test_embed_daemon_start_exits_nonzero_when_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs.semantic.daemon_client import client, control

    def boom(path: object = None) -> None:
        raise client.DaemonUnavailableError("connect-only: daemon not reachable")

    monkeypatch.setattr(control, "ensure_daemon", boom)

    result = runner.invoke(app, ["embed-daemon", "start"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert "not reachable" in payload["error"]


def test_warm_reports_semantic_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "ensure_loaded", lambda: True)
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-abc")

    result = runner.invoke(app, ["warm"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "semantic_ready": True,
        "model": embed.MODEL_ID,
        "revision": "rev-abc",
    }


def test_warm_degrades_gracefully_when_semantic_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "ensure_loaded", lambda: False)

    result = runner.invoke(app, ["warm"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["semantic_ready"] is False


def test_embed_daemon_status_command_does_not_spawn_or_load_model(tmp_path: Path) -> None:
    socket_dir = tmp_path / "runtime"
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )
    code = textwrap.dedent(
        """
        import json
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["embed-daemon", "status"])
        print(result.exit_code)
        print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(socket_dir),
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


@pytest.mark.parametrize("state", ["idle", "loading", "ready", "unloaded", "error"])
def test_embed_daemon_loader_status_command_reports_observed_state(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    payload = {
        "state": state,
        "resident": state == "ready",
        "available": state == "ready",
        "device": "cuda:0" if state == "ready" else None,
        "device_policy": "auto",
        "model_revision": "rev-abc" if state == "ready" else "unknown",
        "last_embed_age_sec": None,
        "degraded_reason": "boom" if state == "error" else None,
    }
    monkeypatch.setattr(control, "loader_status", lambda: payload)

    result = runner.invoke(app, ["embed-daemon", "loader-status"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == payload


def test_embed_daemon_loader_status_command_exits_nonzero_when_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    payload = {
        "state": "unavailable",
        "available": False,
        "resident": False,
        "device_policy": "auto",
        "degraded_reason": None,
        "device": None,
        "error": "embedding daemon socket is not connectable",
    }
    monkeypatch.setattr(control, "loader_status", lambda: payload)

    result = runner.invoke(app, ["embed-daemon", "loader-status"])

    assert result.exit_code == 1, result.output
    assert json.loads(result.output) == payload


def test_embed_daemon_loader_status_command_does_not_spawn_or_load_model(
    tmp_path: Path,
) -> None:
    socket_dir = tmp_path / "runtime"
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )
    code = textwrap.dedent(
        """
        import json
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["embed-daemon", "loader-status"])
        print(result.exit_code)
        print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(socket_dir),
    }

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = result.stdout.splitlines()
    assert lines[0].strip() == "1"
    payload = json.loads("\n".join(lines[1:]))
    assert payload["state"] == "unavailable"
    assert not import_marker.exists()
    assert not list(socket_dir.glob("*.sock"))
    assert not list(socket_dir.glob("*.meta"))


def test_embed_daemon_stop_command_reports_json(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    def fake_stop(_path: Path | None = None) -> dict[str, object]:
        return {"ok": True, "stopped": True}

    monkeypatch.setattr(control, "stop_daemon", fake_stop)

    result = runner.invoke(app, ["embed-daemon", "stop"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload == {"ok": True, "stopped": True}


def test_embed_daemon_stop_command_exits_nonzero_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    def fake_stop(_path: Path | None = None) -> dict[str, object]:
        return {"ok": False, "stopped": False, "reason": "daemon socket is not connectable"}

    monkeypatch.setattr(control, "stop_daemon", fake_stop)

    result = runner.invoke(app, ["embed-daemon", "stop"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["reason"] == "daemon socket is not connectable"


def test_embed_daemon_kill_command_supports_force(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[bool] = []

    def fake_kill_daemon(_path: Path | None = None, *, force: bool = False) -> dict[str, object]:
        calls.append(force)
        return {"ok": True, "killed": True, "signal": "SIGKILL" if force else "SIGTERM"}

    monkeypatch.setattr(control, "kill_daemon", fake_kill_daemon)

    result = runner.invoke(app, ["embed-daemon", "kill", "--force"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["signal"] == "SIGKILL"
    assert calls == [True]


def test_embed_daemon_kill_command_exits_nonzero_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    def fake_kill(_path: Path | None = None, *, force: bool = False) -> dict[str, object]:
        del force
        return {"ok": False, "killed": False, "reason": "recorded daemon command mismatch"}

    monkeypatch.setattr(control, "kill_daemon", fake_kill)

    result = runner.invoke(app, ["embed-daemon", "kill", "--force"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["reason"] == "recorded daemon command mismatch"


def _ready_status() -> dict[str, object]:
    return {
        "state": "ready",
        "resident": True,
        "device": "cuda:0",
        "device_policy": "auto",
        "degraded_reason": None,
        "error": None,
    }


def test_embed_daemon_up_echoes_status_and_exits_zero_when_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    def _ensure_ready(wait: float, *, spawn: bool | None = None) -> dict[str, object]:
        return _ready_status()

    monkeypatch.setattr(control, "ensure_ready", _ensure_ready, raising=False)

    result = runner.invoke(app, ["embed-daemon", "up"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["state"] == "ready"
    assert payload["resident"] is True


@pytest.mark.parametrize("terminal_state", ["error", "unavailable"])
def test_embed_daemon_up_exits_nonzero_on_terminal_state(
    monkeypatch: pytest.MonkeyPatch, terminal_state: str
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    def _ensure_ready(wait: float, *, spawn: bool | None = None) -> dict[str, object]:
        return {"state": terminal_state, "resident": False, "error": "boom"}

    monkeypatch.setattr(control, "ensure_ready", _ensure_ready, raising=False)

    result = runner.invoke(app, ["embed-daemon", "up"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["state"] == terminal_state
    assert payload["probe"] is None


def test_embed_daemon_up_probes_when_ready_and_preserves_state_on_probe_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ready-but-unable-to-embed daemon reports the probe failure without downgrading state."""
    from agent_practice_docs.semantic.daemon_client import control

    def fake_ensure_ready(wait: float, *, spawn: object = None) -> dict[str, object]:
        return _ready_status()

    def fake_probe_embedding(timeout_sec: float) -> dict[str, object]:
        return {"ok": False, "duration_ms": 5.0, "error": "embedding daemon is busy"}

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(control, "probe_embedding", fake_probe_embedding, raising=False)

    result = runner.invoke(app, ["embed-daemon", "up"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["state"] == "ready"
    assert payload["probe"] == {
        "ok": False,
        "duration_ms": 5.0,
        "error": "embedding daemon is busy",
    }


def test_embed_daemon_up_probe_is_null_when_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    def fake_ensure_ready(wait: float, *, spawn: object = None) -> dict[str, object]:
        return {"state": "unavailable", "resident": False, "error": "no socket"}

    def forbidden_probe(timeout_sec: float) -> dict[str, object]:
        raise AssertionError("probe must not run when the daemon is not ready")

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(control, "probe_embedding", forbidden_probe, raising=False)

    result = runner.invoke(app, ["embed-daemon", "up"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["state"] == "unavailable"
    assert payload["probe"] is None


def test_embed_daemon_up_passes_wait_and_default_spawn(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[tuple[float, object]] = []

    def fake_ensure_ready(wait: float, *, spawn: object = None) -> dict[str, object]:
        calls.append((wait, spawn))
        return _ready_status()

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)

    result = runner.invoke(app, ["embed-daemon", "up", "--wait", "42"])

    assert result.exit_code == 0, result.output
    assert calls == [(42.0, None)]


def test_embed_daemon_up_no_spawn_passes_spawn_false(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[tuple[float, object]] = []

    def fake_ensure_ready(wait: float, *, spawn: object = None) -> dict[str, object]:
        calls.append((wait, spawn))
        return _ready_status()

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)

    result = runner.invoke(app, ["embed-daemon", "up", "--no-spawn", "-w", "5"])

    assert result.exit_code == 0, result.output
    assert calls == [(5.0, False)]


def test_embed_daemon_warm_waits_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[tuple[float, object]] = []

    def fake_ensure_ready(wait: float, *, spawn: object = None) -> dict[str, object]:
        calls.append((wait, spawn))
        return _ready_status()

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)

    result = runner.invoke(app, ["embed-daemon", "warm"])

    assert result.exit_code == 0, result.output
    assert calls == [(300.0, None)]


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


def test_check_tracked_missing_markdown_reports_preflight_error(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing path.md": "# Missing\n"})
    (repo / "docs" / "missing path.md").unlink()

    result = runner.invoke(app, ["check", "--repo", str(repo)])

    assert result.exit_code == 1
    assert "markdown_state_blocked" in result.stderr
    assert "tracked_missing_from_worktree" in result.stderr
    assert "docs/missing path.md" in result.stderr
    assert "git add -u -- 'docs/missing path.md'" in result.stderr


def test_check_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    result = runner.invoke(app, ["check", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["ok"] is False
    assert data["error"] == "markdown_state_blocked"
    assert "missing.md" in str(data["message"])
    state = json_object(data["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    findings = state["findings"]
    assert isinstance(findings, list)
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def test_doctor_md_json_non_git_default_git_exits_cleanly(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(tmp_path)])

    assert result.exit_code == 2
    assert "error:" in result.stderr
    assert "not a git repository" in result.stderr
    assert "Traceback" not in result.output
    assert "Traceback" not in result.stderr


def test_check_json_non_git_default_git_exits_cleanly(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")

    result = runner.invoke(app, ["check", "--json", "--repo", str(tmp_path)])

    assert result.exit_code == 2
    assert "error:" in result.stderr
    assert "not a git repository" in result.stderr
    assert "Traceback" not in result.output
    assert "Traceback" not in result.stderr


def test_doctor_md_json_reports_misplaced_superpowers_doc(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["ok"] is False
    assert data["indexing_ok"] is True
    findings = data["findings"]
    assert isinstance(findings, list)
    finding = json_object(findings[0])
    assert finding["type"] == "misplaced_superpowers_doc"
    assert finding["path"] == "docs/superpowers/superpowers/plans/foo.md"
    assert finding["proposed_path"] == "docs/plans/foo.md"
    assert finding["blocks_indexing"] is False


def test_doctor_md_advisory_only_exits_zero(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text("index_untracked = false\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    assert "untracked_markdown_not_indexed" in result.output
    assert "git add -- 'docs/new note.md'" in result.output


def test_doctor_md_default_omits_not_indexed_advisory(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert data["ok"] is True
    assert data["indexing_ok"] is True
    assert data["findings"] == []


def test_check_misplaced_superpowers_doc_does_not_block_indexing(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )

    result = runner.invoke(app, ["check", "--json", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert "issues" in data
    assert "markdown_state" not in data
    assert "markdown_state_blocked" not in result.output


def test_doctor_md_text_renders_blocking_before_advisory_and_quotes_paths(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/missing path.md": "# Missing\n",
            "docs/superpowers/superpowers/plans/foo bar.md": "# Foo\n",
        },
    )
    (repo / "docs" / "missing path.md").unlink()
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text("index_untracked = false\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--repo", str(repo)])

    assert result.exit_code == 1
    output = result.output
    blocking_at = output.index("tracked_missing_from_worktree")
    advisory_at = output.index("untracked_markdown_not_indexed")
    doctor_only_at = output.index("misplaced_superpowers_doc")
    assert blocking_at < advisory_at < doctor_only_at
    assert "Stage this deletion" in output
    assert "git add -u -- 'docs/missing path.md'" in output
    assert "Stage authored documentation" in output
    assert "git add -- 'docs/new note.md'" in output
    assert "Move to canonical docs folder" in output
    assert (
        "git mv -- 'docs/superpowers/superpowers/plans/foo bar.md' 'docs/plans/foo bar.md'"
    ) in output


def test_check_json_output_writes_markdown_state_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    output = repo / "check-output.json"

    result = runner.invoke(
        app,
        ["check", "--json", "--output", str(output), "--repo", str(repo)],
    )

    assert result.exit_code == 1
    stdout_data = json_object(json.loads(result.output))
    file_data = json_object(json.loads(output.read_text(encoding="utf-8")))
    assert file_data == stdout_data
    assert file_data["error"] == "markdown_state_blocked"
    state = json_object(file_data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def _tracked_missing_markdown_repo(tmp_path: Path) -> Path:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    return repo


def _assert_markdown_state_blocked_stdout(output: str) -> None:
    data = json_object(json.loads(output))
    assert data["ok"] is False
    assert data["error"] == "markdown_state_blocked"
    assert "docs/missing.md" in str(data["message"])
    state = json_object(data["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    findings = state["findings"]
    assert isinstance(findings, list)
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]


def test_search_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["search", "Missing", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_show_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["show", "docs/missing.md", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_graph_default_json_tracked_missing_markdown_returns_envelope(
    tmp_path: Path,
) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["graph", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_status_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["status", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_reindex_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["reindex", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_reindex_health_tracked_missing_markdown_returns_envelope_without_health(
    tmp_path: Path,
) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["reindex", "--health", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    data = json_object(json.loads(result.output))
    assert "pre_reindex_health" not in data
    assert "reindex" not in data
    assert result.stderr == ""


def test_search_markdown_preflight_reports_error_without_traceback(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()

    result = runner.invoke(app, ["search", "Missing", "--repo", str(repo)])

    assert result.exit_code == 1
    assert "markdown_state_blocked" in result.stderr
    assert "git add -u -- docs/missing.md" in result.stderr
    assert "Traceback" not in result.output


def test_check_baseline_classifies_known_and_new_issues(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".agent-practice-docs/issues-baseline.json"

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
            str(tmp_path / ".agent-practice-docs/missing-baseline.json"),
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "baseline file does not exist" in result.output


def test_check_strict_baseline_fails_when_known_issue_becomes_blocking(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".agent-practice-docs/issues-baseline.json"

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
    baseline = tmp_path / ".agent-practice-docs/issues-baseline.json"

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


def test_reindex_health_reports_pre_reindex_missing_and_final_current_disk(
    tmp_path: Path,
) -> None:
    from agent_practice_docs.core.config import load_config
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    _repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nsome content\n",
            "docs/deleted.md": "# Deleted\n\nremove me\n",
        },
    )
    db_path = tmp_path / ".agent-practice-docs" / "index.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    idx = build_index(tmp_path, load_config(tmp_path), db_path, semantic=False)
    assert isinstance(idx.backend, SqliteFtsBackend)
    idx.backend.con.close()
    (tmp_path / "docs/deleted.md").unlink()
    subprocess.run(["git", "-C", str(tmp_path), "add", "-u"], check=True)

    result = runner.invoke(app, ["reindex", "--health", "--repo", str(tmp_path)])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    missing = [
        finding["path"]
        for finding in payload["pre_reindex_health"]["findings"]
        if finding["type"] == "missing_from_files"
    ]
    assert missing == ["docs/deleted.md"]
    assert payload["reindex"]["nodes"] == 1
    assert payload["reindex"]["edges"] == 0
    assert "reindexed_at" in payload["reindex"]


def test_index_health_json_reports_filtered_findings(tmp_path: Path) -> None:
    from agent_practice_docs.core.config import load_config
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    _repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "docs/deleted.md": "# Deleted\n",
        },
    )
    db_path = tmp_path / ".agent-practice-docs" / "index.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    idx = build_index(tmp_path, load_config(tmp_path), db_path, semantic=False)
    assert isinstance(idx.backend, SqliteFtsBackend)
    idx.backend.con.close()
    (tmp_path / "docs/deleted.md").unlink()

    result = runner.invoke(
        app,
        [
            "index-health",
            "--json",
            "--types",
            "missing_from_files",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["findings"] == [
        {
            "type": "missing_from_files",
            "path": "docs/deleted.md",
            "detail": "indexed in DB baseline but absent from discovered files",
            "severity": "warning",
            "requires_confirmation": False,
            "blocking_reasons": [],
        }
    ]


def test_cleanup_json_dry_run_and_apply_success(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n",
            "docs/ref.md": "See [A](superpowers/plans/a.md).\n",
        },
    )

    dry_run = runner.invoke(app, ["cleanup", "--json", "--repo", str(tmp_path)])

    assert dry_run.exit_code == 0, dry_run.output
    plan = json.loads(dry_run.output)
    assert plan["applied"] is False
    assert plan["proposed_operations"][0]["from_path"] == "docs/superpowers/plans/a.md"
    assert plan["proposed_operations"][0]["to_path"] == "docs/plans/a.md"
    assert (tmp_path / "docs/superpowers/plans/a.md").is_file()

    applied = runner.invoke(
        app,
        [
            "cleanup",
            "--apply",
            "--yes",
            "--plan-id",
            plan["plan_id"],
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert applied.exit_code == 0, applied.output
    result = json.loads(applied.output)
    assert result["applied"] is True
    assert result["plan_id"] == plan["plan_id"]
    assert not (tmp_path / "docs/superpowers/plans/a.md").exists()
    assert (tmp_path / "docs/plans/a.md").is_file()
    assert "](plans/a.md)" in (tmp_path / "docs/ref.md").read_text(encoding="utf-8")


def test_cleanup_apply_without_yes_fails_non_interactive(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = json.loads(runner.invoke(app, ["cleanup", "--json", "--repo", str(tmp_path)]).output)

    result = runner.invoke(
        app,
        [
            "cleanup",
            "--apply",
            "--plan-id",
            plan["plan_id"],
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 2
    assert "requires --yes" in result.output
    assert result.output.count("error:") == 1
    assert (tmp_path / "docs/superpowers/plans/a.md").is_file()
    assert not (tmp_path / "docs/plans/a.md").exists()


@pytest.mark.parametrize("only", ["../x", "/tmp/x"])
def test_cleanup_rejects_unsafe_only_paths(tmp_path: Path, only: str) -> None:
    _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})

    result = runner.invoke(app, ["cleanup", "--only", only, "--json", "--repo", str(tmp_path)])

    assert result.exit_code != 0
    assert "repo-relative path" in result.output


def test_doc_retire_plan_json_and_apply_success(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
        },
    )

    planned = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--only",
            "docs/architecture/old.md",
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert planned.exit_code == 0, planned.output
    plan = json.loads(planned.output)
    assert plan["items"][0]["path"] == "docs/architecture/old.md"
    assert plan["items"][0]["action"] == "retire_keep_file"

    applied = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--only",
            "docs/architecture/old.md",
            "--plan-id",
            plan["plan_id"],
            "--yes",
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert applied.exit_code == 0, applied.output
    result = json.loads(applied.output)
    assert result["plan_id"] == plan["plan_id"]
    assert result["reindexed"] is True
    assert result["strict_checked"] is True
    text = (tmp_path / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in text
    assert plan["plan_id"] in text


def test_migrate_plan_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/ledger.md": (
                "| subsystem | status | kind | date | doc | conf | open | superseded_by |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
                "| migration | implemented | spec | 2026-06-23 | docs/missing.md | high | 0 | |\n"
            ),
        },
    )
    (repo / "docs" / "missing.md").unlink()

    result = runner.invoke(
        app,
        [
            "migrate-docs",
            "plan",
            "--repo",
            str(repo),
            "--ledger",
            str(repo / "docs" / "ledger.md"),
            "--json",
        ],
    )

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["error"] == "markdown_state_blocked"
    state = json_object(data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def test_doc_retire_plan_json_tracked_missing_markdown_returns_envelope(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["error"] == "markdown_state_blocked"
    state = json_object(data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def test_doc_retire_apply_json_tracked_missing_markdown_returns_envelope_before_service_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
            "docs/missing.md": "# Missing\n",
        },
    )
    planned = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--only",
            "docs/architecture/old.md",
            "--json",
            "--repo",
            str(repo),
        ],
    )
    assert planned.exit_code == 0, planned.output
    plan = json_object(json.loads(planned.output))
    (repo / "docs" / "missing.md").unlink()

    def forbidden_doc_retire_service(_repo_root: Path) -> object:
        raise AssertionError("doc-retirer apply reached service work")

    monkeypatch.setattr(workflow_commands, "_doc_retire_service", forbidden_doc_retire_service)

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--only",
            "docs/architecture/old.md",
            "--plan-id",
            str(plan["plan_id"]),
            "--yes",
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["error"] == "markdown_state_blocked"
    state = json_object(data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    assert "reindexed" not in data
    assert result.stderr == ""
    text = (repo / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** superseded" in text
    assert str(plan["plan_id"]) not in text


def test_doc_retire_apply_without_yes_fails_non_interactive(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
        },
    )
    plan = json.loads(
        runner.invoke(
            app,
            [
                "doc-retirer",
                "plan",
                "--only",
                "docs/architecture/old.md",
                "--json",
                "--repo",
                str(tmp_path),
            ],
        ).output
    )

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--only",
            "docs/architecture/old.md",
            "--plan-id",
            plan["plan_id"],
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 2
    assert "requires --yes" in result.output
    assert result.output.count("error:") == 1
    assert "- **Status:** superseded" in (tmp_path / "docs/architecture/old.md").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("only", ["../x", "/tmp/x"])
def test_doc_retire_rejects_unsafe_only_paths(tmp_path: Path, only: str) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})

    result = runner.invoke(
        app,
        ["doc-retirer", "plan", "--only", only, "--json", "--repo", str(tmp_path)],
    )

    assert result.exit_code != 0
    assert "repo-relative path" in result.output


def _write_candidates_file(path: Path, candidates: list[dict[str, object]]) -> Path:
    path.write_text(json.dumps(candidates), encoding="utf-8")
    return path


def test_doc_retire_candidates_file_expresses_full_retirement_request(tmp_path: Path) -> None:
    """Reproduces the 2026-07-01 gap: a keep-in-place retirement with a
    target_status and a decision, on a doc with an inbound reference, driven
    entirely through the CLI (previously only possible via a scratch script
    calling DocRetireService directly)."""
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** active\n"
            ),
            "docs/guides/readme.md": (
                "# Guide\n\nSee [Old Architecture](../architecture/old.md) for background.\n"
            ),
        },
    )
    candidates_file = _write_candidates_file(
        tmp_path / "candidates.json",
        [
            {
                "path": "docs/architecture/old.md",
                "target_status": "retired",
                "decision": "Superseded by the new architecture doc; kept in place for history.",
                "residual_intent": "Historical cross-reference only.",
            }
        ],
    )

    planned = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert planned.exit_code == 0, planned.output
    plan = json.loads(planned.output)
    assert plan["operations"], "expected a non-empty operations list"
    assert plan["items"][0]["path"] == "docs/architecture/old.md"
    assert plan["items"][0]["action"] == "retire_with_decision"
    assert plan["items"][0]["inbound_references"][0]["source_path"] == "docs/guides/readme.md"

    applied = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--candidates-file",
            str(candidates_file),
            "--plan-id",
            plan["plan_id"],
            "--yes",
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert applied.exit_code == 0, applied.output
    result = json.loads(applied.output)
    assert result["plan_id"] == plan["plan_id"]
    assert result["reindexed"] is True
    text = (repo / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in text
    decisions = (repo / "docs/context/decisions.md").read_text(encoding="utf-8")
    assert "Superseded by the new architecture doc" in decisions
    # Keep-in-place retirement: the inbound reference stays untouched.
    readme = (repo / "docs/guides/readme.md").read_text(encoding="utf-8")
    assert "../architecture/old.md" in readme


def test_doc_retire_candidates_file_accepts_stdin(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
        },
    )
    candidates = json.dumps([{"path": "docs/architecture/old.md"}])

    result = runner.invoke(
        app,
        ["doc-retirer", "plan", "--candidates-file", "-", "--json", "--repo", str(repo)],
        input=candidates,
    )

    assert result.exit_code == 0, result.output
    plan = json.loads(result.output)
    assert plan["items"][0]["path"] == "docs/architecture/old.md"


def test_doc_retire_candidates_file_rejects_unknown_field_naming_it(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = _write_candidates_file(
        tmp_path / "candidates.json",
        [{"path": "docs/a.md", "taget_status": "retired"}],
    )

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "taget_status" in result.output


def test_doc_retire_candidates_file_rejects_malformed_json(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = tmp_path / "candidates.json"
    candidates_file.write_text("not json", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "not valid JSON" in result.output


def test_doc_retire_candidates_file_rejects_non_list_json(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = tmp_path / "candidates.json"
    candidates_file.write_text(json.dumps({"path": "docs/a.md"}), encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "JSON list of objects" in result.output


def test_doc_retire_only_and_candidates_file_are_mutually_exclusive(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = _write_candidates_file(tmp_path / "candidates.json", [{"path": "docs/a.md"}])

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--only",
            "docs/a.md",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "mutually exclusive" in result.output


def test_governance_read_paths_do_not_import_semantic_dependencies(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "docs/superpowers/plans/cleanup.md": "# Cleanup\n",
        },
    )
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )
    code = textwrap.dedent(
        """
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app
        import sys

        commands = [
            ["index-health", "--json", "--repo", sys.argv[1]],
            ["cleanup", "--json", "--repo", sys.argv[1]],
            ["doc-retirer", "plan", "--json", "--repo", sys.argv[1]],
            ["check", "--strict", "--repo", sys.argv[1]],
        ]
        for command in commands:
            result = CliRunner().invoke(app, command)
            print(command[0], result.exit_code)
            print("sentence_transformers" in sys.modules)
            print("torch" in sys.modules)
            if result.exit_code != 0:
                print(result.output)
                raise SystemExit(result.exit_code)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
    }

    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "True" not in result.stdout
    assert not import_marker.exists()


def test_check_uses_lexical_backend_not_embedder(tmp_path: Path):
    """check command must use SqliteFtsBackend (semantic=False), not HybridBackend."""
    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})

    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend
    from agent_practice_docs.interfaces.cli import common as _cli

    captured: list[tuple[bool, object]] = []

    def _patched_build_index(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        idx = build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )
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
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )

    code = textwrap.dedent(
        """
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app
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
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": marker,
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


def _write_fake_semantic_modules(fake_modules: Path) -> None:
    fake_modules.mkdir()
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )


def test_status_command_stays_lexical_without_importing_semantic_dependencies(
    tmp_path: Path,
) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    fake_modules = tmp_path / "fake_modules"
    _write_fake_semantic_modules(fake_modules)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import json
        import sys
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["status", "--repo", sys.argv[1]])
        print(result.exit_code)
        payload = json.loads(result.output)
        print(payload["backend"])
        print("semantic_error" in payload)
        print(all(key in payload for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )))
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        if result.exit_code != 0:
            print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "0", result.stdout
    assert lines[1] == "lexical"
    assert lines[2] == "True"  # status exposes a semantic_error field
    assert lines[3] == "True"
    assert lines[4] == "False"
    assert lines[5] == "False"
    assert not import_marker.exists()


def test_status_reports_real_embeddings_health_and_stays_lexical(tmp_path: Path) -> None:
    """Vector fields reflect real on-disk state even though ``backend`` stays lexical."""
    from agent_practice_docs.semantic.embedding.embed import MODEL_ID

    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    _seed_vectors(repo / ".agent-practice-docs" / "index.db", MODEL_ID, 42)

    result = runner.invoke(app, ["status", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["backend"] == "lexical"
    assert data["embeddings_available"] is True
    assert data["vector_count"] == 42
    assert data["model_id"] == MODEL_ID
    assert data["revision"] == "rev-x"


def test_status_omits_last_query_backend(tmp_path: Path) -> None:
    """Each CLI invocation is a fresh process with no prior search, so the field is omitted."""
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["status", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert "last_query_backend" not in data


def test_status_with_vectors_stays_lexical_without_importing_semantic_dependencies(
    tmp_path: Path,
) -> None:
    """The real-embeddings-health read must not pull in torch or build a semantic index."""
    from agent_practice_docs.semantic.embedding.embed import MODEL_ID

    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    _seed_vectors(repo / ".agent-practice-docs" / "index.db", MODEL_ID, 7)
    fake_modules = tmp_path / "fake_modules"
    _write_fake_semantic_modules(fake_modules)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import json
        import sys
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["status", "--repo", sys.argv[1]])
        print(result.exit_code)
        payload = json.loads(result.output)
        print(payload["backend"])
        print(payload["embeddings_available"])
        print(payload["vector_count"])
        print(payload["model_id"])
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        if result.exit_code != 0:
            print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(repo)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "0", result.stdout
    assert lines[1] == "lexical"
    assert lines[2] == "True"
    assert lines[3] == "7"
    assert lines[4] == MODEL_ID
    assert lines[5] == "False"
    assert lines[6] == "False"
    assert not import_marker.exists()


def test_reindex_command_pinned_disabled_does_not_import_torch(tmp_path: Path) -> None:
    # The `reindex` CLI command is lexical-only and, pinned with AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1,
    # must never import the (fake) torch stack or spawn the embedding daemon.
    _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    fake_modules = tmp_path / "fake_modules"
    _write_fake_semantic_modules(fake_modules)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import sys
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["reindex", "--repo", sys.argv[1]])
        print(result.exit_code)
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        if result.exit_code != 0:
            print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "0", result.stdout
    assert lines[1] == "False"
    assert lines[2] == "False"
    assert not import_marker.exists()


# ---------------------------------------------------------------------------
# --blocking-only: reference-scan spy tests
# ---------------------------------------------------------------------------
# All spy tests monkeypatch ``agent_practice_docs.core.references.discover_reference_sources``
# — the module-level attribute the indexer calls via
# ``_references.discover_reference_sources(…)`` — so the spy captures calls
# regardless of whether the function returns an empty list (default config has
# no reference_include patterns, so the real function exits immediately).
# ---------------------------------------------------------------------------


def _make_spy(
    monkeypatch: pytest.MonkeyPatch,
) -> list[bool]:
    """Patch discover_reference_sources with a spy; return the call-log list."""
    import agent_practice_docs.core.references as _refs

    calls: list[bool] = []
    original = _refs.discover_reference_sources

    def spy(
        repo_root: Path,
        mode: str,
        reference_include: list[str],
        reference_exclude: list[str],
        include_untracked: bool = False,
    ) -> list[Path]:
        calls.append(True)
        return original(
            repo_root,
            mode,
            reference_include,
            reference_exclude,
            include_untracked=include_untracked,
        )

    monkeypatch.setattr(_refs, "discover_reference_sources", spy)
    return calls


def test_check_bare_runs_reference_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bare ``agent-practice-docs check`` (no --types / --blocking-only) calls the scan.

    ``want_orphan`` is True when types is None, so ``reference_edges=True`` is
    passed to build_index and ``discover_reference_sources`` is invoked.
    """
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert calls, "discover_reference_sources must have been called for a bare check"


def test_check_blocking_only_skips_reference_scan_and_finds_dangling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--blocking-only`` must NOT call the reference scan and must still find dangling links.

    ``orphan`` is excluded from blocking_capable_types(), so ``want_orphan=False``
    and ``reference_edges=False`` is passed to build_index.  The dangling check is
    in blocking_capable_types(), so it still runs and surfaces the issue.
    """
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--blocking-only", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert not calls, "discover_reference_sources must NOT be called with --blocking-only"
    assert "dangling" in result.output, "dangling issue must still be reported"


def test_check_types_dangling_skips_reference_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--types dangling`` does not include orphan, so the reference scan is skipped."""
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--types", "dangling", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert not calls, "discover_reference_sources must NOT be called for --types dangling"


def test_check_types_orphan_runs_reference_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--types orphan`` includes orphan, so the reference scan must run."""
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--types", "orphan", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert calls, "discover_reference_sources must be called for --types orphan"


def test_check_blocking_only_rejected_with_types(tmp_path: Path) -> None:
    """``--blocking-only --types dangling`` must be rejected (BadParameter)."""
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(
        app, ["check", "--blocking-only", "--types", "dangling", "--repo", str(repo)]
    )
    assert result.exit_code != 0, "expected rejection of --blocking-only --types"


def test_check_blocking_only_rejected_with_advisory(tmp_path: Path) -> None:
    """``--blocking-only --advisory`` must be rejected (BadParameter)."""
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--blocking-only", "--advisory", "--repo", str(repo)])
    assert result.exit_code != 0, "expected rejection of --blocking-only --advisory"


def _settings_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "machine-settings.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_config_show_reports_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _settings_file(tmp_path, '[semantic]\nmode = "inproc"\nunload_after = "5m"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0, result.output
    report = json_object(json.loads(result.output))
    settings = json_object(report["settings"])
    assert report["file"] == str(path)
    assert json_object(settings["mode"]) == {"value": "inproc", "source": "file", "variable": None}
    assert json_object(settings["device"]) == {
        "value": "cpu",
        "source": "environment",
        "variable": "AGENT_PRACTICE_DOCS_EMBED_DEVICE",
    }
    assert json_object(settings["unload_after"])["value"] == 300.0
    assert json_object(settings["start"])["source"] == "default"


def test_config_show_human_output_is_one_line_per_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "mode = shared  (default)" in lines
    assert "device = cuda  (environment: AGENT_PRACTICE_DOCS_EMBED_DEVICE)" in lines
    assert any(line.startswith("socket = ") and "not reachable" in line for line in lines)


def test_config_show_starts_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    socket_dir = tmp_path / "sockets"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(socket_dir))

    result = runner.invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0, result.output
    report = json_object(json.loads(result.output))
    assert report["reachable"] is False
    assert report["daemon_model_idle_sec"] is None
    assert report["other_daemons"] == []
    assert not socket_dir.exists()


def test_config_show_invalid_file_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _settings_file(tmp_path, '[semantic]\ndevice = "tpu"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))

    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 1
    assert str(path) in result.stderr
    assert "semantic.device" in result.stderr
    assert "Traceback" not in result.output


def test_config_show_inproc_warns_per_client_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _settings_file(tmp_path, '[semantic]\nmode = "inproc"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show", "--json"])

    report = json_object(json.loads(result.output))
    warnings = [json_string(item) for item in json_list(report["warnings"])]
    assert any("one copy per client" in item for item in warnings)


def test_config_show_warns_when_environment_overrides_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _settings_file(tmp_path, "[semantic]\n")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    report = json_object(json.loads(runner.invoke(app, ["config", "show", "--json"]).output))

    warnings = [json_string(item) for item in json_list(report["warnings"])]
    assert any("device is set by AGENT_PRACTICE_DOCS_EMBED_DEVICE" in item for item in warnings)


def test_config_show_prints_unload_after_as_a_duration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))
    assert (
        "unload_after = 15m  (default)"
        in runner.invoke(app, ["config", "show"]).output.splitlines()
    )

    path = _settings_file(tmp_path, '[semantic]\nunload_after = "never"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    assert (
        "unload_after = never  (file)" in runner.invoke(app, ["config", "show"]).output.splitlines()
    )


def test_config_show_warns_when_daemon_ipc_is_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic import daemon_files

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))
    monkeypatch.setattr(daemon_files, "daemon_ipc_supported", lambda: False)

    report = json_object(json.loads(runner.invoke(app, ["config", "show", "--json"]).output))

    warnings = [json_string(item) for item in json_list(report["warnings"])]
    assert any(
        "shared mode cannot work on this platform" in item and 'set mode = "inproc"' in item
        for item in warnings
    )

    path = _settings_file(tmp_path, '[semantic]\nmode = "lexical"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    lexical = json_object(json.loads(runner.invoke(app, ["config", "show", "--json"]).output))
    assert not any("platform" in json_string(item) for item in json_list(lexical["warnings"]))


def test_commands_run_when_home_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic import settings as semantic_settings

    for name in ("AGENT_PRACTICE_DOCS_CONFIG", "XDG_CONFIG_HOME", "HOME"):
        monkeypatch.delenv(name, raising=False)

    def no_home() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(semantic_settings.Path, "home", staticmethod(no_home))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0, result.output
    assert json_object(json.loads(result.output))["file"] is None


def test_status_reports_settings_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    path = _settings_file(tmp_path, '[semantic]\ndevice = "cpu"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")

    result = runner.invoke(app, ["status", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert data["semantic_settings_source"] == str(path)
    assert data["semantic_overrides"] == [
        {"key": "start", "variable": "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY"}
    ]


@pytest.mark.parametrize("command", ["status", "search"])
def test_invalid_settings_file_exits_1_with_file_and_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    path = _settings_file(tmp_path, '[semantic]\nstart = "sometimes"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    args = [command, "--repo", str(repo)]
    if command == "search":
        args.insert(1, "body")

    result = runner.invoke(app, args)

    assert result.exit_code == 1, result.output
    assert str(path) in result.stderr
    assert "semantic.start" in result.stderr
    assert "Traceback" not in result.output


@contextlib.contextmanager
def _fake_daemon(path: Path, result: dict[str, object], *, mode: int = 0o600) -> Generator[None]:
    """Serve one fixed ``status`` result on a real AF_UNIX socket, with matching metadata."""
    from agent_practice_docs.semantic import daemon_files

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    path.chmod(mode)
    server.listen()
    server.settimeout(0.1)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(1.0)
                with contextlib.suppress(OSError):
                    conn.makefile("rb").readline()
                    reply = json.dumps({"ok": True, "result": result}) + "\n"
                    conn.sendall(reply.encode())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    daemon_files.write_metadata(path, nonce="n", pid=None)
    try:
        yield
    finally:
        stop.set()
        thread.join()
        server.close()


def _socket_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "s"
    directory.mkdir(mode=0o700)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(directory))
    return directory


def _active_socket() -> Path:
    from agent_practice_docs.semantic import daemon_files

    return daemon_files.socket_path(create_dir=False)


def test_config_show_does_not_chmod_a_world_writable_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _socket_dir(tmp_path, monkeypatch)
    active = _active_socket()
    with _fake_daemon(active, {"state": "ready", "model_idle_sec": 900.0}, mode=0o666):
        result = runner.invoke(app, ["config", "show", "--json"])
        mode = stat.S_IMODE(active.stat().st_mode)

    assert result.exit_code == 0, result.output
    assert json_object(json.loads(result.output))["reachable"] is True
    assert mode == 0o666


def test_config_show_lists_other_daemons_and_warns_on_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    path = _settings_file(tmp_path, '[semantic]\nunload_after = "5m"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    directory = _socket_dir(tmp_path, monkeypatch)
    active = _active_socket()
    other = directory / "embed-other.sock"
    (directory / "embed-note.txt").write_text("not a socket", encoding="utf-8")
    daemon: dict[str, object] = {"state": "ready", "model_idle_sec": 60.0, "device_policy": "cpu"}
    with _fake_daemon(active, daemon), _fake_daemon(other, daemon, mode=0o666):
        result = runner.invoke(app, ["config", "show", "--json"])
        other_mode = stat.S_IMODE(other.stat().st_mode)

    assert result.exit_code == 0, result.output
    report = json_object(json.loads(result.output))
    assert report["reachable"] is True
    assert report["daemon_model_idle_sec"] == 60.0
    others = [json_object(item) for item in json_list(report["other_daemons"])]
    assert [item["socket"] for item in others] == [str(other)]
    assert others[0]["model_idle_sec"] == 60.0
    warnings = " | ".join(json_string(item) for item in json_list(report["warnings"]))
    assert "unloads its model after 60s" in warnings
    assert "daemon uses device cpu" in warnings
    assert other_mode == 0o666
