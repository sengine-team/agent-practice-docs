"""Fake children, transports and providers shared by the daemon runtime trial tests."""

from __future__ import annotations

import hashlib
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeIs

from agent_practice_docs.semantic.embedding import server as embed_daemon
from scripts.benchmarks.runtime import trial_configuration

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.semantic.provider import ModelIdentity
    from scripts.benchmarks import daemon_runtime_trial


def is_json_object(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


@dataclass(slots=True)
class FakeChild:
    pid: int
    exit_code: int | None = None
    terminate_calls: int = 0

    def poll(self) -> int | None:
        return self.exit_code

    def terminate(self) -> None:
        self.terminate_calls += 1
        self.exit_code = 0

    def kill(self) -> None:
        self.exit_code = -9

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        if self.exit_code is None:
            self.exit_code = 0
        return self.exit_code


@dataclass(slots=True)
class FakeTransport:
    ready_result: bool = True
    ready_results: list[bool] = field(default_factory=list)
    ready_timeouts: list[float] = field(default_factory=list)
    ready_aliases: list[str] = field(default_factory=list)
    responses: list[dict[str, object]] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    request_timeouts: list[float] = field(default_factory=list)

    def ready(self, *, model_alias: str, timeout_sec: float) -> bool:
        self.ready_timeouts.append(timeout_sec)
        self.ready_aliases.append(model_alias)
        if self.ready_results:
            return self.ready_results.pop(0)
        return self.ready_result

    def post(
        self,
        *,
        path: str,
        payload: dict[str, object],
        timeout_sec: float,
    ) -> dict[str, object]:
        self.request_timeouts.append(timeout_sec)
        self.paths.append(path)
        model_alias = payload.get("model")
        if isinstance(model_alias, str):
            self.ready_aliases.append(model_alias)
        return self.responses.pop(0)


@dataclass(slots=True)
class FakeProvider:
    identity: ModelIdentity
    load_delay_sec: float = 0.0
    loads: int = 0
    unloads: int = 0
    embed_query_calls: int = 0
    embed_documents_calls: int = 0
    rerank_calls: int = 0
    # When set, a load waits until the test sets this event, so "still loading" does not
    # depend on how fast the machine is.
    load_gate: threading.Event | None = None
    load_started: threading.Event | None = None
    unloaded: threading.Event = field(default_factory=threading.Event)

    def ensure_loaded(self) -> bool:
        self.loads += 1
        if self.load_started is not None:
            self.load_started.set()
        if self.load_delay_sec:
            time.sleep(self.load_delay_sec)
        if self.load_gate is not None:
            _ = self.load_gate.wait(timeout=10.0)
        return True

    def embed_query(self, text: str) -> list[float] | None:
        del text
        self.embed_query_calls += 1
        return [1.0] * self.identity.dimensions

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        self.embed_documents_calls += 1
        return [[1.0] * self.identity.dimensions for _ in texts]

    def rerank(self, query: str, documents: list[str]) -> list[float] | None:
        del query
        self.rerank_calls += 1
        return [float(index) for index, _document in enumerate(documents)]

    def unload(self) -> None:
        self.unloads += 1
        self.unloaded.set()

    def model_device(self) -> str | None:
        return "cpu"

    def model_revision(self) -> str:
        return self.identity.revision

    def last_error(self) -> str | None:
        return None

    def degraded_reason(self) -> str | None:
        return None


@dataclass(slots=True)
class RunningDaemon:
    socket_path: Path
    nonce: str
    thread: threading.Thread

    def request(self, payload: dict[str, object]) -> dict[str, object]:
        request = {"nonce": self.nonce, **payload}
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.connect(str(self.socket_path))
            client.sendall(json.dumps(request).encode("utf-8") + b"\n")
            raw: object = json.loads(client.recv(65536).decode("utf-8"))
        finally:
            client.close()
        if not is_json_object(raw):
            raise AssertionError("daemon response was not an object")
        return raw

    def close(self) -> None:
        if self.thread.is_alive():
            self.request({"op": "shutdown"})
            self.thread.join(timeout=1.0)


def write_artifact(tmp_path: Path) -> tuple[Path, str]:
    artifact = tmp_path / "candidate.gguf"
    artifact.write_bytes(b"synthetic GGUF artifact")
    return artifact, hashlib.sha256(artifact.read_bytes()).hexdigest()


def make_configuration(
    tmp_path: Path,
    *,
    port: int = 19137,
    request_timeout_sec: float = 1800.0,
    context_size: int = 32768,
    operation: trial_configuration.TrialOperation = "embedding",
    pooling: trial_configuration.PoolingMode = "last",
) -> trial_configuration.TrialConfiguration:
    artifact, digest = write_artifact(tmp_path)
    return trial_configuration.TrialConfiguration(
        model=trial_configuration.CandidateModel(
            model_id="Qwen/Qwen3-Embedding-0.6B-GGUF",
            revision="candidate-revision-1",
            artifact_sha256=digest,
            artifact_format="GGUF-Q8_0",
            dimensions=3,
            preprocessing="instruct: retrieval; normalize=true",
        ),
        llama_server=tmp_path / "llama-server",
        artifact=artifact,
        port=port,
        threads=2,
        request_timeout_sec=request_timeout_sec,
        context_size=context_size,
        operation=operation,
        pooling=pooling,
    )


def start_trial_daemon(
    tmp_path: Path,
    provider: FakeProvider | daemon_runtime_trial.LlamaCppTrialProvider,
    *,
    configuration: trial_configuration.TrialConfiguration,
) -> RunningDaemon:
    socket_path = tmp_path / "trial.sock"
    nonce = "trial-nonce"
    ready = threading.Event()
    thread = threading.Thread(
        target=embed_daemon.serve,
        kwargs={
            "path": socket_path,
            "idle_ttl_sec": 30.0,
            "expected_nonce": nonce,
            "provider": provider,
            "configuration": configuration.daemon_configuration(),
            "on_ready": ready.set,
        },
        daemon=True,
    )
    thread.start()
    assert ready.wait(timeout=5.0), "trial daemon did not become ready"
    assert thread.is_alive(), "trial daemon exited before listening"
    daemon = RunningDaemon(socket_path, nonce, thread)
    response = daemon.request({"op": "status"})
    assert response.get("ok") is True, f"trial daemon returned unexpected status: {response!r}"
    return daemon
