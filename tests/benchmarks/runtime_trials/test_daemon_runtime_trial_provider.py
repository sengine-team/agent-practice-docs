"""The trial provider's llama-server child: launch, readiness, artifact checks and cleanup."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from scripts.benchmarks import daemon_runtime_trial
from scripts.benchmarks.runtime import llama_http, llama_responses, trial_child
from tests.benchmarks.runtime_trials.daemon_runtime_trial_support import (
    FakeChild,
    FakeTransport,
    make_configuration,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


def test_trial_provider_uses_only_its_recorded_child_and_checks_artifact(tmp_path: Path) -> None:
    configuration = make_configuration(tmp_path)
    child = FakeChild(pid=701)
    unrelated_child = FakeChild(pid=702)
    transport = FakeTransport(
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
    monkeypatch.setattr(sys, "platform", "darwin")

    with pytest.raises(llama_responses.DaemonRuntimeTrialError, match="requires Linux"):
        trial_child.launch_owned_child(["harmless-child"])


def _listen_child_socket(sock_path: Path) -> socket.socket:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(1)
    server.settimeout(2.0)
    return server


def _accept_child_pid(server: socket.socket) -> tuple[socket.socket, int]:
    conn, _ = server.accept()
    conn.settimeout(2.0)
    raw = conn.recv(64).decode("utf-8").strip()
    assert raw, "invented child closed socket without sending pid"
    return conn, int(raw)


def _wait_for_socket_eof(conn: socket.socket, pid: int) -> None:
    conn.settimeout(2.0)
    while conn.recv(64):
        pass
    # Kernel exit closes fds slightly before /proc/<pid>/stat flips to Z.
    deadline = time.monotonic() + 2.0
    while not _process_has_exited(pid) and time.monotonic() < deadline:
        os.sched_yield()


@pytest.mark.skipif(sys.platform != "linux", reason="parent-death cleanup is Linux-specific")
def test_default_child_launcher_survives_creating_thread_exit(tmp_path: Path) -> None:
    """A successful loader thread ending must not terminate its running candidate child."""
    child_sock = tmp_path / "child.sock"
    child_code = (
        "import os, socket, sys, time\n"
        "s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
        "s.connect(sys.argv[1])\n"
        "s.sendall(f'{os.getpid()}\\n'.encode('utf-8'))\n"
        "time.sleep(30)\n"
    )
    launched: list[subprocess.Popen[bytes]] = []
    server = _listen_child_socket(child_sock)
    conn: socket.socket | None = None
    try:

        def launch_from_loader_thread() -> None:
            launched.append(
                trial_child.launch_owned_child([sys.executable, "-c", child_code, str(child_sock)])
            )

        loader = threading.Thread(target=launch_from_loader_thread)
        loader.start()
        loader.join(timeout=2.0)
        assert not loader.is_alive()
        assert len(launched) == 1
        child_pid: int | None = None
        supervisor = launched[0]
        try:
            conn, child_pid = _accept_child_pid(server)
            assert not _process_has_exited(child_pid)

            supervisor.terminate()
            supervisor.wait(timeout=3.0)
            _wait_for_socket_eof(conn, child_pid)

            assert _process_has_exited(child_pid)
        finally:
            if supervisor.poll() is None:
                supervisor.kill()
                supervisor.wait(timeout=2.0)
            if child_pid is not None and not _process_has_exited(child_pid):
                os.kill(child_pid, signal.SIGKILL)
    finally:
        if conn is not None:
            conn.close()
        server.close()


def _process_has_exited(pid: int) -> bool:
    """Treat a reparented zombie as exited while init waits to reap it."""
    status = Path(f"/proc/{pid}/stat")
    try:
        fields = status.read_text(encoding="utf-8").split()
    except (FileNotFoundError, ProcessLookupError):
        return True
    return len(fields) > 2 and fields[2] == "Z"


def _parent_death_signals() -> list[signal.Signals]:
    """Signals used to stop a parent. Windows has no SIGKILL, so skip that value."""
    signals: list[signal.Signals] = []
    for name in ("SIGTERM", "SIGKILL"):
        value = getattr(signal, name, None)
        if isinstance(value, signal.Signals):
            signals.append(value)
    return signals


@pytest.mark.skipif(sys.platform != "linux", reason="parent-death cleanup is Linux-specific")
@pytest.mark.parametrize("parent_signal", _parent_death_signals())
def test_default_child_launcher_stops_invented_child_when_owner_dies(
    tmp_path: Path, parent_signal: signal.Signals
) -> None:
    """The Linux exec helper carries parent death through the target exec boundary."""
    child_sock = tmp_path / "child.sock"
    child_code = (
        "import os, socket, sys, time\n"
        "s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
        "s.connect(sys.argv[1])\n"
        "s.sendall(f'{os.getpid()}\\n'.encode('utf-8'))\n"
        "time.sleep(30)\n"
    )
    parent_code = (
        "from pathlib import Path\n"
        "import sys\n"
        "import time\n"
        "from scripts.benchmarks.runtime.trial_child import launch_owned_child\n"
        f"child = launch_owned_child([sys.executable, '-c', {child_code!r}, sys.argv[1]])\n"
        "Path(sys.argv[2]).write_text(str(child.pid), encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    server = _listen_child_socket(child_sock)
    conn: socket.socket | None = None
    try:
        parent = subprocess.Popen(
            [sys.executable, "-c", parent_code, str(child_sock), str(tmp_path / "owner.pid")],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        child_pid: int | None = None
        try:
            conn, child_pid = _accept_child_pid(server)

            parent.send_signal(parent_signal)
            parent.wait(timeout=2.0)
            _wait_for_socket_eof(conn, child_pid)

            assert _process_has_exited(child_pid)
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=2.0)
            if child_pid is not None and not _process_has_exited(child_pid):
                os.kill(child_pid, signal.SIGKILL)
    finally:
        if conn is not None:
            conn.close()
        server.close()


def test_reranking_provider_starts_only_a_rank_pooling_reranker(tmp_path: Path) -> None:
    configuration = make_configuration(tmp_path, operation="reranking", pooling="rank")
    child = FakeChild(pid=702)
    transport = FakeTransport(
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
    configuration = make_configuration(tmp_path)
    child = FakeChild(pid=705)
    transport = FakeTransport(ready_results=[False, False, True])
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
    configuration = make_configuration(tmp_path)
    child = FakeChild(pid=706)
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=FakeTransport(ready_result=False),
        launcher=lambda _command: child,
    )

    assert provider.ensure_loaded() is False
    assert child.terminate_calls == 1
    error = provider.last_error()
    assert error is not None
    assert "startup deadline" in error


def test_trial_provider_fails_when_its_child_exits_before_readiness(tmp_path: Path) -> None:
    configuration = make_configuration(tmp_path)
    child = FakeChild(pid=707, exit_code=1)
    transport = FakeTransport()
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=transport,
        launcher=lambda _command: child,
    )

    assert provider.ensure_loaded() is False
    assert transport.ready_timeouts == []
    assert provider.last_error() == "candidate child exited before ready with status 1"


def _serve_foreign_endpoint(
    listener: socket.socket, stop: threading.Event, requests: list[bytes]
) -> None:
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

    thread = threading.Thread(
        target=_serve_foreign_endpoint, args=(listener, stop, requests), daemon=True
    )
    thread.start()
    port = listener.getsockname()[1]
    configuration = make_configuration(tmp_path, port=port)
    child = FakeChild(pid=708)
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=llama_http.LoopbackLlamaTransport(port),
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
    configuration = make_configuration(tmp_path)
    configuration.artifact.write_bytes(b"swapped bytes")
    launched: list[Sequence[str]] = []
    provider = daemon_runtime_trial.LlamaCppTrialProvider(
        configuration=configuration,
        transport=FakeTransport(),
        launcher=lambda command: launched.append(command) or FakeChild(pid=701),
    )

    assert provider.ensure_loaded() is False
    assert launched == []
    assert provider.last_error() is not None
