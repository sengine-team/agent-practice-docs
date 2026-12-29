"""Embed daemon readiness: connect-only mode, ensure_ready and embed calls routed to the daemon."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import os
import socket
import threading
import time
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.daemon_client import control, readiness, startup
from agent_practice_docs.semantic.embedding import model_loading

if TYPE_CHECKING:
    from pathlib import Path


def test_embed_availability_uses_daemon_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    calls: list[tuple[str, dict[str, object]]] = []

    def fake_request(op: str, payload: dict[str, object]) -> object:
        calls.append((op, payload))
        return {"available": True, "model_revision": "test-rev", "device": "cuda:0"}

    def fail_inproc_load() -> bool:
        raise AssertionError("caller process must not load the model in daemon mode")

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(control, "request", fake_request)
    monkeypatch.setattr(embed, "_load", fail_inproc_load)
    monkeypatch.setattr(embed, "_STATE", model_loading.EmbedState())
    embed._STATE.available = False
    embed._STATE.model_revision = "unknown"

    assert embed.is_available(load=True) is True
    assert embed.model_revision() == "test-rev"
    assert embed.model_device() == "cuda:0"
    assert calls == [("ensure", {}), ("status", {})]


def test_embed_query_uses_daemon_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.embedding import embed

    calls: list[tuple[str, dict[str, object]]] = []

    def fake_request(op: str, payload: dict[str, object]) -> object:
        calls.append((op, payload))
        return [0.5] * embed.DIM

    def fail_inproc_load() -> bool:
        raise AssertionError("caller process must not load the model in daemon mode")

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(control, "request", fake_request)
    monkeypatch.setattr(embed, "_load", fail_inproc_load)
    monkeypatch.setattr(embed, "_STATE", model_loading.EmbedState())
    embed._STATE.available = False
    embed._STATE.model_revision = "unknown"

    assert embed.embed_query("hello") == [0.5] * embed.DIM
    assert calls == [("embed_query", {"text": "hello"})]


def _semantic_inproc_available() -> bool:
    """Detect whether the in-process semantic stack can load (requires --extra semantic)."""
    old_mode = os.environ.get("AGENT_PRACTICE_DOCS_SEMANTIC_MODE")
    os.environ["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = "inproc"
    try:
        from agent_practice_docs.semantic.embedding import embed

        return embed.is_available(load=True)
    finally:
        if old_mode is None:
            os.environ.pop("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", None)
        else:
            os.environ["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = old_mode


@pytest.mark.skipif(
    not _semantic_inproc_available()
    and os.environ.get("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC") != "1",
    reason="semantic extra not installed",
)
def test_build_index_semantic_recovers_via_daemon_shared_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow first load must WAIT on the daemon's one shared model, not fall to lexical."""

    from agent_practice_docs.core.config import load_config
    from agent_practice_docs.index.indexer import (
        BuildOptions,
        build_index,
    )
    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.daemon_client import control
    from agent_practice_docs.semantic.embedding import embed
    from tests.conftest import make_git_repo, short_af_unix_directory

    # A short AF_UNIX runtime dir: deep pytest tmp paths exceed the ~108-char socket limit.
    with short_af_unix_directory() as runtime:
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(runtime))
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", raising=False)
        monkeypatch.setattr(embed._STATE, "fell_back_in_process", False)

        repo_root = tmp_path / "repo"
        repo_root.mkdir()
        repo = make_git_repo(repo_root, {"docs/a.md": "# Alpha\n\nshared model body\n"})
        cfg = load_config(repo)
        db = repo / ".agent-practice-docs" / "index.db"
        db.parent.mkdir(exist_ok=True)

        try:
            idx = build_index(repo, cfg, db, BuildOptions(semantic=True))
            assert isinstance(idx.backend, HybridBackend), (
                "semantic build must wait for the daemon's shared model and produce HybridBackend"
            )
        finally:
            control.kill_daemon(force=True)


def test_connect_only_ensure_daemon_never_spawns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Connect-only never spawns, writes metadata, or touches pids when the owner is absent."""
    path = tmp_path / "embed.sock"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", raising=False)

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("connect-only must never spawn a daemon")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)

    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        startup.ensure_daemon(path)

    assert not path.exists()
    assert not daemon_names.metadata_file_path(path).exists()


def test_connect_wait_picks_up_socket_appearing_mid_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connect-only client waits up to CONNECT_WAIT_SEC for an owner socket that appears."""
    path = tmp_path / "embed.sock"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "3")

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("connect-only must never spawn a daemon")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    started = threading.Event()

    def bring_up_socket() -> None:
        time.sleep(0.3)
        server.bind(str(path))
        path.chmod(0o600)
        server.listen(1)
        started.set()

    binder = threading.Thread(target=bring_up_socket, daemon=True)
    binder.start()
    try:
        # Returns (does not raise) once the socket appears within the wait budget.
        startup.ensure_daemon(path)
        assert started.is_set()
    finally:
        binder.join(timeout=1.0)
        server.close()
        if path.exists():
            path.unlink()


def test_connect_only_absent_socket_raises_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no owner and a short wait, connect-only raises DaemonUnavailableError."""
    path = tmp_path / "embed.sock"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "0.2")

    start = time.monotonic()
    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        startup.ensure_daemon(path)
    assert time.monotonic() - start >= 0.15


def test_ensure_ready_spawn_true_returns_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ensure_ready(spawn=True) kicks the loader via ``ensure`` then polls ``status`` to ready."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: target)

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    monkeypatch.setattr(startup, "ensure_daemon", _no_ensure)

    ops: list[str] = []

    def fake_request(op: str, _payload: dict[str, object]) -> object:
        ops.append(op)
        if len(ops) < 2:
            return {"state": "loading", "available": False, "resident": False}
        return {
            "state": "ready",
            "available": True,
            "resident": True,
            "device": "cpu",
            "device_policy": "auto",
            "degraded_reason": None,
        }

    monkeypatch.setattr(control, "request", fake_request)

    result = readiness.ensure_ready(5.0, spawn=True)
    assert result["state"] == "ready"
    assert result["resident"] is True
    # The loader is kicked once via ``ensure`` before the pure ``status`` polls.
    assert ops[0] == "ensure"
    assert ops[1:] == ["status"]
    assert "ensure" not in ops[1:]


def test_ensure_ready_returns_loading_within_tight_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A still-loading daemon returns its loading status when the tight budget elapses."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: target)

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    def _loading_request(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "loading", "available": False, "resident": False}

    monkeypatch.setattr(startup, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(control, "request", _loading_request)

    start = time.monotonic()
    result = readiness.ensure_ready(0.15, spawn=True)
    elapsed = time.monotonic() - start
    assert result["state"] == "loading"
    assert elapsed < 1.0


def test_ensure_ready_connect_only_never_spawns_and_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ensure_ready under connect-only resolves spawn=False and never spawns; reports unavailable."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: target)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "0")

    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("connect-only must never spawn a daemon")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)

    def fail_request(_op: str, _payload: dict[str, object]) -> object:
        raise AssertionError("connect-only ensure_ready must not poll an absent daemon")

    monkeypatch.setattr(control, "request", fail_request)

    result = readiness.ensure_ready(0.2)
    assert result["state"] == "unavailable"
    assert result["resident"] is False
    assert not target.exists()


def test_ensure_ready_connect_only_polls_ready_when_socket_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ensure_ready(spawn=False) waits for the socket then polls to ready — without spawning."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: target)

    def _no_connect_only(_target: Path) -> None:
        return None

    def _ready_request(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "ready", "available": True, "resident": True}

    monkeypatch.setattr(startup, "require_running_daemon", _no_connect_only)
    monkeypatch.setattr(control, "request", _ready_request)

    result = readiness.ensure_ready(1.0, spawn=False)
    assert result["state"] == "ready"
    assert result["resident"] is True


def test_ensure_ready_warns_on_device_policy_mismatch_but_proceeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A shared daemon whose device policy differs from the client's request warns, then serves."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: target)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    def _cuda_status(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "ready", "resident": True, "device_policy": "cuda"}

    monkeypatch.setattr(startup, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(control, "request", _cuda_status)

    with caplog.at_level("WARNING"):
        result = readiness.ensure_ready(1.0, spawn=True)

    assert result["state"] == "ready"
    assert any("device policy" in record.getMessage() for record in caplog.records)


def test_ensure_ready_no_warning_when_device_policy_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No mismatch warning when the daemon's policy equals the client's requested policy."""
    target = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: target)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    def _no_ensure(_path: Path | None = None) -> None:
        return None

    def _auto_status(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "ready", "resident": True, "device_policy": "auto"}

    monkeypatch.setattr(startup, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(control, "request", _auto_status)

    with caplog.at_level("WARNING"):
        readiness.ensure_ready(1.0, spawn=True)

    assert not any("device policy" in record.getMessage() for record in caplog.records)
