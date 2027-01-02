"""The candidate model served through the existing embed daemon: status, loads, unloads and owner stop."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import daemon_framing
from agent_practice_docs.semantic.embedding import server as embed_daemon
from agent_practice_docs.semantic.provider import ModelIdentity
from scripts.benchmarks import daemon_runtime_trial
from tests.benchmarks.runtime_trials.daemon_runtime_trial_support import (
    FakeChild,
    FakeProvider,
    FakeTransport,
    RunningDaemon,
    make_configuration,
    start_trial_daemon,
)

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(slots=True)
class _BlockingTransport:
    started: threading.Event
    release: threading.Event

    def ready(self, *, model_alias: str, timeout_sec: float) -> bool:
        del model_alias
        self.started.set()
        return self.release.wait(timeout=timeout_sec)

    def post(
        self,
        *,
        path: str,
        payload: dict[str, object],
        timeout_sec: float,
    ) -> dict[str, object]:
        del path, payload, timeout_sec
        raise AssertionError("no encode request is expected while testing shutdown")


def test_candidate_status_is_side_effect_free(
    running_candidate: tuple[RunningDaemon, FakeProvider],
) -> None:
    daemon, provider = running_candidate

    response = daemon.request({"op": "status"})

    assert response["ok"] is True
    assert provider.loads == 0


def test_candidate_concurrent_ensure_loads_one_shared_provider(
    running_candidate: tuple[RunningDaemon, FakeProvider],
) -> None:
    daemon, provider = running_candidate
    load_started = threading.Event()
    load_gate = threading.Event()
    provider.load_started = load_started
    provider.load_gate = load_gate
    barrier = threading.Barrier(4)
    responses: list[dict[str, object]] = []

    def send_ensure() -> None:
        barrier.wait(timeout=5.0)
        responses.append(daemon.request({"op": "ensure"}))

    threads = [threading.Thread(target=send_ensure) for _ in range(4)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5.0)
        assert load_started.wait(timeout=2.0), "candidate loader did not start"
    finally:
        load_gate.set()

    embed_response = daemon.request({"op": "embed_query", "text": "ready"})
    assert embed_response["ok"] is True
    status = daemon.request({"op": "status"})
    result = status["result"]
    assert isinstance(result, dict)
    assert result["state"] == "ready"
    assert len(responses) == 4
    assert provider.loads == 1


def test_candidate_busy_response_is_bounded_by_existing_daemon_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = make_configuration(tmp_path)
    load_gate = threading.Event()
    provider = FakeProvider(configuration.model.identity, load_gate=load_gate)
    monkeypatch.setattr(daemon_framing, "SERVER_BUSY_WAIT_SEC", 0.02)
    daemon = start_trial_daemon(tmp_path, provider, configuration=configuration)
    try:
        daemon.request({"op": "ensure"})
        started = time.monotonic()
        response = daemon.request({"op": "embed_query", "text": "query"})
        elapsed = time.monotonic() - started
    finally:
        load_gate.set()
        daemon.close()

    assert response["busy"] is True
    assert response["state"] == "loading"
    assert elapsed < 0.1


def test_candidate_unload_reloads_through_existing_idle_reaper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0.05")
    configuration = make_configuration(tmp_path)
    provider = FakeProvider(configuration.model.identity)
    daemon = start_trial_daemon(tmp_path, provider, configuration=configuration)
    try:
        daemon.request({"op": "ensure"})
        assert provider.unloaded.wait(timeout=2.0), "candidate did not unload"
        response = daemon.request({"op": "embed_query", "text": "reload"})
    finally:
        daemon.close()

    assert response["ok"] is True
    assert provider.unloads >= 1
    assert provider.loads == 2


def test_reranking_candidate_rejects_embedding_before_provider_work(tmp_path: Path) -> None:
    configuration = make_configuration(tmp_path, operation="reranking", pooling="rank")
    provider = FakeProvider(configuration.model.identity)
    daemon = start_trial_daemon(tmp_path, provider, configuration=configuration)
    try:
        rejected = daemon.request({"op": "embed_query", "text": "q"})
        rejected_documents = daemon.request({"op": "embed_documents", "texts": ["document"]})
        result = daemon.request({"op": "rerank", "query": "q", "documents": ["a", "b"]})
    finally:
        daemon.close()

    assert rejected == {
        "ok": False,
        "error": "embedding operations are unavailable for this daemon configuration",
    }
    assert rejected_documents == rejected
    assert provider.embed_query_calls == 0
    assert provider.embed_documents_calls == 0
    assert result == {"ok": True, "result": [0.0, 1.0]}
    assert provider.rerank_calls == 1


def test_serve_rejects_provider_configuration_identity_mismatch(tmp_path: Path) -> None:
    configuration = make_configuration(tmp_path).daemon_configuration()
    wrong_identity = ModelIdentity(
        model_id="example/wrong",
        revision="revision",
        artifact_sha256="a" * 64,
        artifact_format="GGUF-Q8_0",
        dimensions=3,
        preprocessing="explicit",
    )

    with pytest.raises(ValueError, match="identity does not match"):
        embed_daemon.serve(
            tmp_path / "candidate.sock",
            provider=FakeProvider(wrong_identity),
            configuration=configuration,
        )


def test_owner_stop_unloads_the_owned_trial_child(tmp_path: Path) -> None:
    configuration = make_configuration(tmp_path)
    child = FakeChild(pid=703)
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=FakeTransport(),
        launcher=lambda _command: child,
    )
    assert provider.ensure_loaded() is True
    daemon = start_trial_daemon(tmp_path, provider, configuration=configuration)
    daemon.close()

    assert not daemon.thread.is_alive()
    assert child.terminate_calls == 1


def test_owner_stop_is_bounded_while_trial_readiness_is_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_TIMEOUT_SEC", 0.05)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_PROBE_TIMEOUT_SEC", 0.01)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_POLL_INTERVAL_SEC", 0.0)
    configuration = make_configuration(tmp_path)
    child = FakeChild(pid=704)
    started = threading.Event()
    release = threading.Event()
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=_BlockingTransport(started, release),
        launcher=lambda _command: child,
    )
    daemon = start_trial_daemon(tmp_path, provider, configuration=configuration)
    daemon.request({"op": "ensure"})
    assert started.wait(timeout=1.0)

    started_at = time.monotonic()
    daemon.close()
    elapsed = time.monotonic() - started_at

    assert not daemon.thread.is_alive()
    assert elapsed < 0.2
    assert child.terminate_calls == 1
