"""MCP semantic daemon lifecycle tools and status configuration."""

from __future__ import annotations

import sys
import unittest.mock as mock
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.interfaces.mcp.state import build_tools
from tests.conftest import json_object
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_mcp_daemon_lifecycle_tools_delegate_without_repo_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))
    calls: list[str] = []

    def fake_status() -> dict[str, object]:
        calls.append("status")
        return {"running": False}

    def fake_stop() -> dict[str, object]:
        calls.append("stop")
        return {"ok": True, "stopped": True}

    def fake_kill(*, force: bool = False) -> dict[str, object]:
        calls.append(f"kill:{force}")
        return {"ok": True, "killed": True, "signal": "SIGKILL" if force else "SIGTERM"}

    monkeypatch.setattr(control, "daemon_status", fake_status)
    monkeypatch.setattr(control, "stop_daemon", fake_stop)
    monkeypatch.setattr(control, "kill_daemon", fake_kill)

    assert tools.agent_practice_docs_semantic_daemon_status() == {"running": False}
    assert tools.agent_practice_docs_semantic_daemon_stop() == {"ok": True, "stopped": True}
    assert tools.agent_practice_docs_semantic_daemon_kill(force=True)["signal"] == "SIGKILL"
    assert calls == ["status", "stop", "kill:True"]


def test_mcp_daemon_lifecycle_registered_tools_do_not_build_repo_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[str] = []

    def fake_status() -> dict[str, object]:
        calls.append("status")
        return {"running": False}

    def fake_stop() -> dict[str, object]:
        calls.append("stop")
        return {"ok": True, "stopped": True}

    def fake_kill(*, force: bool = False) -> dict[str, object]:
        calls.append(f"kill:{force}")
        return {"ok": True, "killed": True, "signal": "SIGKILL" if force else "SIGTERM"}

    monkeypatch.setattr(control, "daemon_status", fake_status)
    monkeypatch.setattr(control, "stop_daemon", fake_stop)
    monkeypatch.setattr(control, "kill_daemon", fake_kill)
    monkeypatch.setattr(
        _srv_state, "build_tools", mock.Mock(side_effect=AssertionError("no index"))
    )

    mcp = _srv.build_server(_repo(tmp_path))
    status_result = asyncio.run(mcp.call_tool("agent_practice_docs_semantic_daemon_status", {}))
    stop_result = asyncio.run(mcp.call_tool("agent_practice_docs_semantic_daemon_stop", {}))
    kill_result = asyncio.run(
        mcp.call_tool("agent_practice_docs_semantic_daemon_kill", {"force": True})
    )

    status_payload = json_object(cast("tuple[object, dict[str, object]]", status_result)[1])
    stop_payload = json_object(cast("tuple[object, dict[str, object]]", stop_result)[1])
    kill_payload = json_object(cast("tuple[object, dict[str, object]]", kill_result)[1])
    assert json_object(status_payload["result"])["running"] is False
    assert json_object(stop_payload["result"])["stopped"] is True
    assert json_object(kill_payload["result"])["signal"] == "SIGKILL"
    assert calls == ["status", "stop", "kill:True"]


def test_mcp_daemon_ensure_returns_status_dict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))
    calls: list[float] = []

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        calls.append(timeout_sec)
        return {
            "state": "ready",
            "resident": True,
            "device": "cuda:0",
            "device_policy": "auto",
            "degraded_reason": None,
            "error": None,
        }

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)

    payload = tools.agent_practice_docs_semantic_daemon_ensure()
    assert payload["state"] == "ready"
    assert payload["resident"] is True
    assert calls == [300.0]


def test_mcp_daemon_ensure_registered_tool_returns_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[float] = []

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        calls.append(timeout_sec)
        return {"state": "unavailable", "resident": False, "error": "no socket"}

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(
        _srv_state, "build_tools", mock.Mock(side_effect=AssertionError("no index"))
    )

    mcp = _srv.build_server(_repo(tmp_path))
    ensure_result = asyncio.run(
        mcp.call_tool("agent_practice_docs_semantic_daemon_ensure", {"timeout_sec": 12.5})
    )
    ensure_payload = json_object(cast("tuple[object, dict[str, object]]", ensure_result)[1])
    assert json_object(ensure_payload["result"])["state"] == "unavailable"
    assert calls == [12.5]


def test_daemon_ensure_probes_when_ready_and_preserves_state_on_probe_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ready-but-unable-to-embed daemon reports the probe failure without downgrading state."""
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        return {
            "state": "ready",
            "resident": True,
            "device": "cuda:0",
            "device_policy": "auto",
            "degraded_reason": None,
            "error": None,
        }

    def fake_probe_embedding(timeout_sec: float) -> dict[str, object]:
        return {"ok": False, "duration_ms": 5.0, "error": "embedding daemon is busy"}

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(control, "probe_embedding", fake_probe_embedding, raising=False)

    payload = tools.agent_practice_docs_semantic_daemon_ensure()

    assert payload["state"] == "ready"
    probe = json_object(payload["probe"])
    assert probe["ok"] is False
    assert probe["error"] == "embedding daemon is busy"


def test_daemon_ensure_probe_is_null_when_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        return {"state": "unavailable", "resident": False, "error": "no socket"}

    def forbidden_probe(timeout_sec: float) -> dict[str, object]:
        raise AssertionError("probe must not run when the daemon is not ready")

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(control, "probe_embedding", forbidden_probe, raising=False)

    payload = tools.agent_practice_docs_semantic_daemon_ensure()

    assert payload["state"] == "unavailable"
    assert payload["probe"] is None


def test_agent_practice_docs_status_does_not_invoke_ensure_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control
    from agent_practice_docs.semantic.embedding import embed

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("status must not probe or load semantic runtime state")

    monkeypatch.setattr(control, "daemon_status", forbidden)
    monkeypatch.setattr(control, "loader_status", forbidden)
    monkeypatch.setattr(control, "ensure_ready", forbidden)
    monkeypatch.setattr(embed, "ensure_loaded", forbidden)
    monkeypatch.setattr(embed, "is_available", forbidden)
    monkeypatch.setattr(embed, "_semantic_mode", forbidden)
    monkeypatch.setitem(sys.modules, "torch", None)  # any `import torch` now raises

    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.status())  # must not raise
    assert set(out) >= {"backend", "embeddings_available", "vector_count", "semantic_error"}
    assert out["semantic_search_backend"] == "hybrid"
    assert out["semantic_mode"] == "auto"
    assert out["semantic_device_policy"] == "auto"


@pytest.mark.parametrize(
    ("runtime_state", "marker_error"),
    [
        pytest.param(None, None, id="absent"),
        pytest.param("unloaded", None, id="unloaded"),
        pytest.param("loading", None, id="loading"),
        pytest.param("ready", None, id="ready"),
        pytest.param("error", "semantic daemon failed", id="error"),
    ],
)
def test_registered_mcp_status_configuration_ignores_runtime_health(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime_state: str | None,
    marker_error: str | None,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server
    from agent_practice_docs.semantic import daemon_files
    from agent_practice_docs.semantic.daemon_client import control
    from agent_practice_docs.semantic.embedding import embed
    from agent_practice_docs.semantic.embedding import server as daemon

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    if runtime_state is None:
        monkeypatch.delattr(daemon, "_loader_state", raising=False)
    else:
        monkeypatch.setattr(daemon, "_loader_state", runtime_state)

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("status must not probe or load semantic runtime state")

    monkeypatch.setattr(daemon_files, "read_semantic_error", lambda: marker_error)
    monkeypatch.setattr(control, "daemon_status", forbidden)
    monkeypatch.setattr(control, "loader_status", forbidden)
    monkeypatch.setattr(control, "ensure_ready", forbidden)
    monkeypatch.setattr(embed, "ensure_loaded", forbidden)
    monkeypatch.setattr(embed, "is_available", forbidden)
    monkeypatch.setattr(embed, "_semantic_mode", forbidden)

    repo = _repo(tmp_path)
    status = _mcp_object(
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    assert status["semantic_error"] == marker_error
    assert {
        key: status[key]
        for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )
    } == {
        "semantic_search_configured": True,
        "semantic_search_backend": "hybrid",
        "semantic_mode": "daemon",
        "semantic_connect_only": True,
        "semantic_device_policy": "auto",
    }
