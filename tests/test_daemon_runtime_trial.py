from __future__ import annotations

import hashlib
import json
import math
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, TypeIs

import pytest

from agent_practice_docs.semantic import daemon_files
from agent_practice_docs.semantic.embedding import server as embed_daemon
from agent_practice_docs.semantic.provider import ModelIdentity
from scripts.benchmarks import daemon_runtime_trial

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


def _is_json_object(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


@dataclass(slots=True)
class _Child:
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
class _Transport:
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


@dataclass(slots=True)
class _Provider:
    identity: ModelIdentity
    load_delay_sec: float = 0.0
    loads: int = 0
    unloads: int = 0
    embed_query_calls: int = 0
    embed_documents_calls: int = 0
    rerank_calls: int = 0

    def ensure_loaded(self) -> bool:
        self.loads += 1
        if self.load_delay_sec:
            time.sleep(self.load_delay_sec)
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

    def model_device(self) -> str | None:
        return "cpu"

    def model_revision(self) -> str:
        return self.identity.revision

    def last_error(self) -> str | None:
        return None

    def degraded_reason(self) -> str | None:
        return None


@dataclass(slots=True)
class _RunningDaemon:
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
        if not _is_json_object(raw):
            raise AssertionError("daemon response was not an object")
        return raw

    def close(self) -> None:
        if self.thread.is_alive():
            self.request({"op": "shutdown"})
            self.thread.join(timeout=1.0)


def _artifact(tmp_path: Path) -> tuple[Path, str]:
    artifact = tmp_path / "candidate.gguf"
    artifact.write_bytes(b"synthetic GGUF artifact")
    return artifact, hashlib.sha256(artifact.read_bytes()).hexdigest()


def _configuration(
    tmp_path: Path,
    *,
    port: int = 19137,
    request_timeout_sec: float = 1800.0,
    context_size: int = 32768,
    operation: daemon_runtime_trial.TrialOperation = "embedding",
    pooling: daemon_runtime_trial.PoolingMode = "last",
) -> daemon_runtime_trial.TrialConfiguration:
    artifact, digest = _artifact(tmp_path)
    return daemon_runtime_trial.TrialConfiguration(
        model=daemon_runtime_trial.CandidateModel(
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


def _start_daemon(
    tmp_path: Path,
    provider: _Provider | daemon_runtime_trial.LlamaCppTrialProvider,
    *,
    configuration: daemon_runtime_trial.TrialConfiguration,
) -> _RunningDaemon:
    socket_path = tmp_path / "trial.sock"
    nonce = "trial-nonce"
    thread = threading.Thread(
        target=embed_daemon.serve,
        kwargs={
            "path": socket_path,
            "idle_ttl_sec": 30.0,
            "expected_nonce": nonce,
            "provider": provider,
            "configuration": configuration.daemon_configuration(),
        },
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 1.0
    while not socket_path.exists():
        assert time.monotonic() < deadline, "trial daemon did not bind its socket"
        time.sleep(0.01)
    return _RunningDaemon(socket_path, nonce, thread)


@pytest.fixture
def running_candidate(tmp_path: Path) -> Iterator[tuple[_RunningDaemon, _Provider]]:
    configuration = _configuration(tmp_path)
    provider = _Provider(configuration.model.identity)
    daemon = _start_daemon(tmp_path, provider, configuration=configuration)
    try:
        yield daemon, provider
    finally:
        daemon.close()


def test_candidate_configuration_partitions_identity_socket_and_entrypoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    configuration = _configuration(tmp_path)
    daemon_configuration = configuration.daemon_configuration()

    command = daemon_configuration.command_for(tmp_path / "candidate.sock", 9.0, "nonce")

    assert (
        daemon_configuration.protocol_version == daemon_runtime_trial.EXPERIMENTAL_PROTOCOL_VERSION
    )
    assert daemon_configuration.identity.artifact_sha256 == configuration.model.artifact_sha256
    assert daemon_configuration.identity.preprocessing == configuration.model.preprocessing
    assert daemon_configuration.identity.dimensions == 3
    assert daemon_configuration.supports_embeddings is True
    assert daemon_configuration.supports_rerank is False
    assert "scripts.benchmarks.daemon_runtime_trial" in command
    assert "agent_practice_docs.semantic.daemon" not in command
    assert command[command.index("--request-timeout-sec") + 1] == "1800.0"
    assert command[command.index("--context-size") + 1] == "32768"
    assert command[command.index("--operation") + 1] == "embedding"
    assert command[command.index("--pooling") + 1] == "last"
    assert daemon_files.socket_path(daemon_configuration) != daemon_files.socket_path()
    other_context_configuration = _configuration(tmp_path, context_size=16384)
    assert daemon_files.socket_path(daemon_configuration) != daemon_files.socket_path(
        other_context_configuration.daemon_configuration()
    )


@pytest.mark.parametrize("timeout", [0.0, -1.0, math.inf, math.nan])
def test_candidate_configuration_rejects_invalid_request_timeout(
    tmp_path: Path, timeout: float
) -> None:
    with pytest.raises(ValueError, match="request_timeout_sec"):
        _configuration(tmp_path, request_timeout_sec=timeout)


@pytest.mark.parametrize("context_size", [0, -1])
def test_candidate_configuration_rejects_invalid_context_size(
    tmp_path: Path, context_size: int
) -> None:
    with pytest.raises(ValueError, match="context_size"):
        _configuration(tmp_path, context_size=context_size)


@pytest.mark.parametrize(
    ("operation", "pooling", "message"),
    [
        ("embedding", "rank", "embedding trials"),
        ("reranking", "last", "reranking trials"),
    ],
)
def test_candidate_configuration_rejects_incompatible_operation_and_pooling(
    tmp_path: Path,
    operation: daemon_runtime_trial.TrialOperation,
    pooling: daemon_runtime_trial.PoolingMode,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _configuration(tmp_path, operation=operation, pooling=pooling)


@pytest.mark.parametrize("pooling", ["last", "mean"])
def test_embedding_configuration_accepts_explicit_vector_pooling(
    tmp_path: Path, pooling: daemon_runtime_trial.PoolingMode
) -> None:
    configuration = _configuration(tmp_path, pooling=pooling)

    assert configuration.operation == "embedding"
    assert configuration.pooling == pooling


def test_reranking_configuration_advertises_only_reranking_capabilities(tmp_path: Path) -> None:
    configuration = _configuration(tmp_path, operation="reranking", pooling="rank")
    daemon_configuration = configuration.daemon_configuration()

    assert daemon_configuration.supports_embeddings is False
    assert daemon_configuration.supports_rerank is True


def test_trial_cli_requires_and_parses_explicit_runtime_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = _configuration(tmp_path)
    captured: list[daemon_runtime_trial.TrialConfiguration] = []

    def capture_trial(
        trial_configuration: daemon_runtime_trial.TrialConfiguration,
        *,
        socket_path: Path,
        idle_ttl_sec: float,
        nonce: str,
    ) -> int:
        del socket_path, idle_ttl_sec, nonce
        captured.append(trial_configuration)
        return 0

    monkeypatch.setattr(daemon_runtime_trial, "serve_trial", capture_trial)

    assert (
        daemon_runtime_trial.main(
            [
                "serve",
                "--socket",
                str(tmp_path / "trial.sock"),
                "--idle-ttl-sec",
                "30",
                "--nonce",
                "nonce",
                "--llama-server",
                str(configuration.llama_server),
                "--artifact",
                str(configuration.artifact),
                "--model-id",
                configuration.model.model_id,
                "--revision",
                configuration.model.revision,
                "--artifact-sha256",
                configuration.model.artifact_sha256,
                "--artifact-format",
                configuration.model.artifact_format,
                "--dimensions",
                str(configuration.model.dimensions),
                "--preprocessing",
                configuration.model.preprocessing,
                "--port",
                str(configuration.port),
                "--threads",
                str(configuration.threads),
                "--request-timeout-sec",
                "1800",
                "--context-size",
                "32768",
                "--operation",
                "embedding",
                "--pooling",
                "last",
            ]
        )
        == 0
    )

    assert captured[0].request_timeout_sec == 1800.0
    assert captured[0].context_size == 32768
    assert captured[0].operation == "embedding"
    assert captured[0].pooling == "last"


def test_candidate_status_is_side_effect_free(
    running_candidate: tuple[_RunningDaemon, _Provider],
) -> None:
    daemon, provider = running_candidate

    response = daemon.request({"op": "status"})

    assert response["ok"] is True
    assert provider.loads == 0


def test_candidate_concurrent_ensure_loads_one_shared_provider(
    running_candidate: tuple[_RunningDaemon, _Provider],
) -> None:
    daemon, provider = running_candidate
    provider.load_delay_sec = 0.03
    responses: list[dict[str, object]] = []
    threads = [
        threading.Thread(target=lambda: responses.append(daemon.request({"op": "ensure"})))
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    deadline = time.monotonic() + 1.0
    while True:
        response = daemon.request({"op": "status"})
        result = response["result"]
        assert isinstance(result, dict)
        if result["state"] == "ready":
            break
        assert time.monotonic() < deadline, "candidate did not become ready"
        time.sleep(0.01)

    assert len(responses) == 4
    assert provider.loads == 1


def test_candidate_busy_response_is_bounded_by_existing_daemon_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = _configuration(tmp_path)
    provider = _Provider(configuration.model.identity, load_delay_sec=0.2)
    monkeypatch.setattr(daemon_files, "SERVER_BUSY_WAIT_SEC", 0.02)
    daemon = _start_daemon(tmp_path, provider, configuration=configuration)
    try:
        daemon.request({"op": "ensure"})
        started = time.monotonic()
        response = daemon.request({"op": "embed_query", "text": "query"})
        elapsed = time.monotonic() - started
    finally:
        daemon.close()

    assert response["busy"] is True
    assert response["state"] == "loading"
    assert elapsed < 0.1


def test_candidate_unload_reloads_through_existing_idle_reaper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0.05")
    configuration = _configuration(tmp_path)
    provider = _Provider(configuration.model.identity)
    daemon = _start_daemon(tmp_path, provider, configuration=configuration)
    try:
        daemon.request({"op": "ensure"})
        deadline = time.monotonic() + 1.0
        while provider.unloads == 0:
            assert time.monotonic() < deadline, "candidate did not unload"
            time.sleep(0.01)
        response = daemon.request({"op": "embed_query", "text": "reload"})
    finally:
        daemon.close()

    assert response["ok"] is True
    assert provider.unloads >= 1
    assert provider.loads == 2


def test_trial_provider_uses_only_its_recorded_child_and_checks_artifact(tmp_path: Path) -> None:
    configuration = _configuration(tmp_path)
    child = _Child(pid=701)
    unrelated_child = _Child(pid=702)
    transport = _Transport(
        responses=[
            {"data": [{"index": 0, "embedding": [1.0, 2.0, 3.0]}]},
        ]
    )
    launched: list[Sequence[str]] = []
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=transport,
        launcher=lambda command: launched.append(command) or child,
    )

    assert provider.ensure_loaded() is True
    assert provider.embed_query("question") == [1.0, 2.0, 3.0]
    provider.unload()

    assert transport.paths == ["/v1/embeddings"]
    assert transport.request_timeouts == [1800.0]
    assert launched[0][launched[0].index("--n-gpu-layers") + 1] == "0"
    assert launched[0][launched[0].index("--ctx-size") + 1] == "32768"
    assert "--embeddings" in launched[0]
    assert "--reranking" not in launched[0]
    assert launched[0][launched[0].index("--pooling") + 1] == "last"
    assert len(set(transport.ready_aliases)) == 1
    launch_alias_position = launched[0].index("--alias") + 1
    assert launched[0][launch_alias_position] == transport.ready_aliases[0]
    assert transport.ready_aliases[0].startswith("agent-practice-docs-trial-")
    assert child.terminate_calls == 1
    assert unrelated_child.terminate_calls == 0


def test_default_child_launcher_rejects_non_linux_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(daemon_runtime_trial.sys, "platform", "darwin")

    with pytest.raises(daemon_runtime_trial.DaemonRuntimeTrialError, match="requires Linux"):
        daemon_runtime_trial.launch_owned_child(["harmless-child"])


@pytest.mark.skipif(sys.platform != "linux", reason="parent-death cleanup is Linux-specific")
def test_default_child_launcher_survives_creating_thread_exit(tmp_path: Path) -> None:
    """A successful loader thread ending must not terminate its running candidate child."""
    child_pid_file = tmp_path / "child.pid"
    child_code = (
        "from pathlib import Path\n"
        "import os\n"
        "import sys\n"
        "import time\n"
        "Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    launched: list[subprocess.Popen[bytes]] = []

    def launch_from_loader_thread() -> None:
        launched.append(
            daemon_runtime_trial.launch_owned_child(
                [sys.executable, "-c", child_code, str(child_pid_file)]
            )
        )

    loader = threading.Thread(target=launch_from_loader_thread)
    loader.start()
    loader.join(timeout=2.0)
    assert not loader.is_alive()
    assert len(launched) == 1
    child_pid: int | None = None
    supervisor = launched[0]
    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and child_pid is None:
            if child_pid_file.exists():
                child_pid = int(child_pid_file.read_text(encoding="utf-8"))
            else:
                time.sleep(0.01)
        assert child_pid is not None, "invented child did not start"
        assert not _process_has_exited(child_pid)

        supervisor.terminate()
        supervisor.wait(timeout=3.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not _process_has_exited(child_pid):
            time.sleep(0.01)
        assert _process_has_exited(child_pid)
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait(timeout=2.0)
        if child_pid is not None and not _process_has_exited(child_pid):
            os.kill(child_pid, signal.SIGKILL)


def _process_has_exited(pid: int) -> bool:
    """Treat a reparented zombie as exited while init waits to reap it."""
    status = Path(f"/proc/{pid}/stat")
    try:
        fields = status.read_text(encoding="utf-8").split()
    except (FileNotFoundError, ProcessLookupError):
        return True
    return len(fields) > 2 and fields[2] == "Z"


@pytest.mark.skipif(sys.platform != "linux", reason="parent-death cleanup is Linux-specific")
@pytest.mark.parametrize("parent_signal", [signal.SIGTERM, signal.SIGKILL])
def test_default_child_launcher_stops_invented_child_when_owner_dies(
    tmp_path: Path, parent_signal: signal.Signals
) -> None:
    """The Linux exec helper carries parent death through the target exec boundary."""
    child_pid_file = tmp_path / "child.pid"
    child_code = (
        "from pathlib import Path\n"
        "import os\n"
        "import sys\n"
        "import time\n"
        "Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    parent_code = (
        "from pathlib import Path\n"
        "import sys\n"
        "import time\n"
        "from scripts.benchmarks.daemon_runtime_trial import launch_owned_child\n"
        f"child = launch_owned_child([sys.executable, '-c', {child_code!r}, sys.argv[1]])\n"
        "Path(sys.argv[2]).write_text(str(child.pid), encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code, str(child_pid_file), str(tmp_path / "owner.pid")],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    child_pid: int | None = None
    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and child_pid is None:
            if child_pid_file.exists():
                child_pid = int(child_pid_file.read_text(encoding="utf-8"))
            else:
                time.sleep(0.01)
        assert child_pid is not None, "invented child did not start"

        parent.send_signal(parent_signal)
        parent.wait(timeout=2.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not _process_has_exited(child_pid):
            time.sleep(0.01)

        assert _process_has_exited(child_pid)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=2.0)
        if child_pid is not None and not _process_has_exited(child_pid):
            os.kill(child_pid, signal.SIGKILL)


def test_reranking_provider_starts_only_a_rank_pooling_reranker(tmp_path: Path) -> None:
    configuration = _configuration(tmp_path, operation="reranking", pooling="rank")
    child = _Child(pid=702)
    transport = _Transport(
        responses=[
            {
                "results": [
                    {"index": 1, "relevance_score": 0.5},
                    {"index": 0, "relevance_score": 0.75},
                ]
            }
        ]
    )
    launched: list[Sequence[str]] = []
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=transport,
        launcher=lambda command: launched.append(command) or child,
    )

    assert provider.ensure_loaded() is True
    assert provider.rerank("question", ["one", "two"]) == [0.75, 0.5]
    provider.unload()

    assert transport.paths == ["/v1/rerank"]
    assert "--reranking" in launched[0]
    assert "--embeddings" not in launched[0]
    assert launched[0][launched[0].index("--pooling") + 1] == "rank"
    assert child.terminate_calls == 1


def test_trial_provider_polls_not_ready_health_until_its_child_is_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_POLL_INTERVAL_SEC", 0.0)
    configuration = _configuration(tmp_path)
    child = _Child(pid=705)
    transport = _Transport(ready_results=[False, False, True])
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=transport,
        launcher=lambda _command: child,
    )

    assert provider.ensure_loaded() is True
    assert transport.ready_timeouts == [1.0, 1.0, 1.0]
    assert child.terminate_calls == 0


def test_trial_provider_cleans_up_after_startup_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_TIMEOUT_SEC", 0.02)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_PROBE_TIMEOUT_SEC", 0.005)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_POLL_INTERVAL_SEC", 0.0)
    configuration = _configuration(tmp_path)
    child = _Child(pid=706)
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=_Transport(ready_result=False),
        launcher=lambda _command: child,
    )

    assert provider.ensure_loaded() is False
    assert child.terminate_calls == 1
    error = provider.last_error()
    assert error is not None
    assert "startup deadline" in error


def test_trial_provider_fails_when_its_child_exits_before_readiness(tmp_path: Path) -> None:
    configuration = _configuration(tmp_path)
    child = _Child(pid=707, exit_code=1)
    transport = _Transport()
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=transport,
        launcher=lambda _command: child,
    )

    assert provider.ensure_loaded() is False
    assert transport.ready_timeouts == []
    assert provider.last_error() == "candidate child exited before ready with status 1"


def test_trial_provider_does_not_accept_foreign_loopback_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_TIMEOUT_SEC", 0.03)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_PROBE_TIMEOUT_SEC", 0.005)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_POLL_INTERVAL_SEC", 0.0)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.01)
    stop = threading.Event()
    requests: list[bytes] = []

    def serve_foreign_endpoint() -> None:
        while not stop.is_set():
            try:
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                if stop.is_set():
                    return
                raise
            with connection:
                request = connection.recv(4096)
                requests.append(request)
                if b"GET /health HTTP/1.1" in request:
                    body = b"{}"
                    response = (
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2"
                        b"\r\nConnection: close\r\n\r\n" + body
                    )
                else:
                    body = b'{"data":[{"id":"foreign-model"}]}'
                    response = (
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                        + str(len(body)).encode("ascii")
                        + b"\r\nConnection: close\r\n\r\n"
                        + body
                    )
                connection.sendall(response)

    thread = threading.Thread(target=serve_foreign_endpoint, daemon=True)
    thread.start()
    port = listener.getsockname()[1]
    configuration = _configuration(tmp_path, port=port)
    child = _Child(pid=708)
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=daemon_runtime_trial.LoopbackLlamaTransport(port),
        launcher=lambda _command: child,
    )
    try:
        assert provider.ensure_loaded() is False
    finally:
        stop.set()
        listener.close()
        thread.join(timeout=1.0)

    assert not thread.is_alive()
    assert child.terminate_calls == 1
    assert any(b"GET /health HTTP/1.1" in request for request in requests)
    assert any(b"GET /v1/models HTTP/1.1" in request for request in requests)


def test_trial_provider_rejects_changed_artifact_before_starting_child(tmp_path: Path) -> None:
    configuration = _configuration(tmp_path)
    configuration.artifact.write_bytes(b"swapped bytes")
    launched: list[Sequence[str]] = []
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=_Transport(),
        launcher=lambda command: launched.append(command) or _Child(pid=701),
    )

    assert provider.ensure_loaded() is False
    assert launched == []
    assert provider.last_error() is not None


def test_reranking_candidate_rejects_embedding_before_provider_work(tmp_path: Path) -> None:
    configuration = _configuration(tmp_path, operation="reranking", pooling="rank")
    provider = _Provider(configuration.model.identity)
    daemon = _start_daemon(tmp_path, provider, configuration=configuration)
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
    configuration = _configuration(tmp_path).daemon_configuration()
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
            provider=_Provider(wrong_identity),
            configuration=configuration,
        )


def test_owner_stop_unloads_the_owned_trial_child(tmp_path: Path) -> None:
    configuration = _configuration(tmp_path)
    child = _Child(pid=703)
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=_Transport(),
        launcher=lambda _command: child,
    )
    assert provider.ensure_loaded() is True
    daemon = _start_daemon(tmp_path, provider, configuration=configuration)
    daemon.close()

    assert not daemon.thread.is_alive()
    assert child.terminate_calls == 1


def test_owner_stop_is_bounded_while_trial_readiness_is_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_TIMEOUT_SEC", 0.05)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_PROBE_TIMEOUT_SEC", 0.01)
    monkeypatch.setattr(daemon_runtime_trial, "_STARTUP_POLL_INTERVAL_SEC", 0.0)
    configuration = _configuration(tmp_path)
    child = _Child(pid=704)
    started = threading.Event()
    release = threading.Event()
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=_BlockingTransport(started, release),
        launcher=lambda _command: child,
    )
    daemon = _start_daemon(tmp_path, provider, configuration=configuration)
    daemon.request({"op": "ensure"})
    assert started.wait(timeout=1.0)

    started_at = time.monotonic()
    daemon.close()
    elapsed = time.monotonic() - started_at

    assert not daemon.thread.is_alive()
    assert elapsed < 0.2
    assert child.terminate_calls == 1
