"""CLI embed-daemon and warm commands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.interfaces.cli import app
from tests.interfaces.cli.cli_support import (
    ROOT_SRC,
    runner,
)

if TYPE_CHECKING:
    from pathlib import Path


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
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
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
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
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
