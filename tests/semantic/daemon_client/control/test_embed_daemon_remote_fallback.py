"""Tests for remote-first daemon routing and automatic local Unix fallback."""

from __future__ import annotations

import socket
import threading
import time
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.daemon_client import (
    client,
    control,
    daemon_state,
    recovery,
    remote_daemon,
    report,
    startup,
)
from agent_practice_docs.semantic.embedding import server as daemon

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.semantic.provider import ModelIdentity


class _LabeledProvider:
    def __init__(self, marker: float) -> None:
        self._marker = marker
        self._loaded = False

    @property
    def identity(self) -> ModelIdentity:
        return daemon_names.production_identity()

    def ensure_loaded(self) -> bool:
        self._loaded = True
        return True

    def embed_query(self, text: str) -> list[float] | None:
        return [self._marker, float(len(text))]

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        return [[self._marker, float(len(t))] for t in texts]

    def unload(self) -> None:
        self._loaded = False

    def model_device(self) -> str | None:
        return "cuda:0" if self._loaded else None

    def model_revision(self) -> str:
        return f"rev-{self._marker}"

    def last_error(self) -> str | None:
        return None

    def degraded_reason(self) -> str | None:
        return None


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _configure_remote(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    url: str,
    *,
    fallback: str = "local",
    token: str = "shared-tok",
    cooldown_sec: str = "0",
) -> None:
    tok_file = tmp_path / "remote.token"
    tok_file.write_text(f"{token}\n", encoding="utf-8")
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'[semantic]\nendpoint = "{url}"\ntoken_file = "{tok_file}"\nfallback = "{fallback}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(cfg))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_REMOTE_CONNECT_TIMEOUT_SEC", "0.2")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_REMOTE_COOLDOWN_SEC", cooldown_sec)
    remote_daemon.clear_remote_cooldown()


def test_remote_first_uses_server_without_spawning_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")
    bound: list[int] = []
    ready = threading.Event()

    def _on_bound(addr: tuple[str, int]) -> None:
        bound.append(addr[1])
        ready.set()

    def _forbid_spawn(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("no spawn")

    thread = threading.Thread(
        target=daemon.serve_tcp,
        args=(("127.0.0.1", 0),),
        kwargs={
            "idle_ttl_sec": 0.4,
            "expected_nonce": "shared-tok",
            "provider": _LabeledProvider(99.0),
            "on_bound": _on_bound,
        },
        daemon=True,
    )
    thread.start()
    assert ready.wait(timeout=5.0)
    _configure_remote(monkeypatch, tmp_path, f"tcp://127.0.0.1:{bound[0]}")
    monkeypatch.setattr(startup.subprocess, "Popen", _forbid_spawn)
    try:
        startup.ensure_daemon()
        assert control.request("embed_query", {"text": "abc"}) == [99.0, 3.0]
        assert control.request_document_embeddings(["a", "bc"]) == [[99.0, 1.0], [99.0, 2.0]]
        status = daemon_state.daemon_status()
        assert status["remote_reachable"] is True
        assert status["running"] is True
        cfg_report = report.settings_report()
        assert cfg_report["reachable"] is True
        assert cfg_report["endpoint"] == f"tcp://127.0.0.1:{bound[0]}"
    finally:
        thread.join(timeout=3.0)


def test_unreachable_remote_falls_back_to_local_and_respects_lexical_and_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead_port = _unused_port()
    _configure_remote(monkeypatch, tmp_path, f"tcp://127.0.0.1:{dead_port}", fallback="local")
    local_calls: list[tuple[str, object]] = []

    def _local_request(_transport: object, op: str, payload: dict[str, object]) -> list[float]:
        local_calls.append((op, payload))
        return [1.0, 2.0]

    def _local_docs(_transport: object, texts: Sequence[str]) -> list[list[float]]:
        local_calls.append(("docs", list(texts)))
        return [[1.0, 2.0] for _ in texts]

    def _busy_remote(*_args: object, **_kwargs: object) -> object:
        raise client.DaemonBusyError("remote busy")

    monkeypatch.setattr(recovery, "request", _local_request)
    monkeypatch.setattr(recovery, "request_document_embeddings", _local_docs)

    assert control.request("embed_query", {"text": "hi"}) == [1.0, 2.0]
    assert control.request_document_embeddings(["doc1"]) == [[1.0, 2.0]]
    assert len(local_calls) == 2

    # fallback = "lexical" must NOT fall back to local daemon.
    _configure_remote(monkeypatch, tmp_path, f"tcp://127.0.0.1:{dead_port}", fallback="lexical")
    with pytest.raises(client.DaemonUnavailableError, match="unreachable"):
        control.request("embed_query", {"text": "hi"})
    assert len(local_calls) == 2

    # DaemonBusyError from a live remote must NOT trigger local fallback (avoid double-loading).
    _configure_remote(monkeypatch, tmp_path, f"tcp://127.0.0.1:{dead_port}", fallback="local")
    monkeypatch.setattr(client, "send_remote_frame", _busy_remote)
    with pytest.raises(client.DaemonBusyError, match="remote busy"):
        control.request("embed_query", {"text": "hi"})
    assert len(local_calls) == 2

    # Missing token file raises DaemonUnavailableError directly without classifying as busy.
    (tmp_path / "remote.token").unlink()
    with pytest.raises(client.DaemonUnavailableError, match="token unavailable"):
        control.request("embed_query", {"text": "hi"})
    assert len(local_calls) == 2


def test_remote_cooldown_skips_reprobe_then_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead_port = _unused_port()
    _configure_remote(
        monkeypatch, tmp_path, f"http://127.0.0.1:{dead_port}", fallback="local", cooldown_sec="60"
    )
    remote_attempts = 0

    def flaky_remote(*_args: object, **_kwargs: object) -> object:
        nonlocal remote_attempts
        remote_attempts += 1
        if remote_attempts == 1:
            raise client.RemoteConnectError("server asleep")
        return [88.0, 1.0]

    def local_fallback(*_args: object, **_kwargs: object) -> list[float]:
        return [11.0, 1.0]

    monkeypatch.setattr(client, "send_remote_frame", flaky_remote)
    monkeypatch.setattr(recovery, "request", local_fallback)

    assert control.request("embed_query", {"text": "first"}) == [11.0, 1.0]
    assert control.request("embed_query", {"text": "second"}) == [11.0, 1.0]
    assert remote_attempts == 1  # second call skipped remote during cooldown

    remote_daemon.clear_remote_cooldown()
    assert control.request("embed_query", {"text": "third"}) == [88.0, 1.0]
    assert remote_attempts == 2  # recovered to remote automatically
    assert time.monotonic() > 0
