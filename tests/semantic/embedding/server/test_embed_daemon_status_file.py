"""Embed daemon status file: loader transitions, atomic writes, heartbeat and shutdown cleanup."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import os
import stat
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.core import version
from agent_practice_docs.semantic import daemon_files, daemon_names
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.embedding import housekeeping, requests, server_status
from agent_practice_docs.semantic.embedding import server as daemon

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.provider import DaemonConfiguration
    from tests.semantic.conftest import MakeHost

# The liveness fields the status file adds on top of the shared status snapshot; excluded when
# comparing the file body against the ``status`` op response. ``last_embed_age_sec`` is also
# excluded from exact comparison since it advances between the file write and the op call.
_STATUS_LIVENESS_KEYS = {
    "schema_version",
    "pid",
    "protocol",
    "socket",
    "written_at",
    "written_at_iso",
}


def _status_snapshot_fields(body: dict[str, object]) -> dict[str, object]:
    """Reduce a file body (or op result) to the stable, shared snapshot fields for comparison."""
    return {
        key: value
        for key, value in body.items()
        if key not in _STATUS_LIVENESS_KEYS and key != "last_embed_age_sec"
    }


def _read_status(status_path: Path) -> dict[str, object]:
    return cast("dict[str, object]", json.loads(status_path.read_text(encoding="utf-8")))


def _watch_status_writes(monkeypatch: pytest.MonkeyPatch) -> threading.Condition:
    """Notify a condition after every real ``persist_status_file`` write."""
    written = threading.Condition()
    real_persist = server_status.persist_status_file

    def tracked_persist(
        path: Path,
        *,
        configuration: DaemonConfiguration,
        snapshot: Callable[[], JsonObject],
    ) -> None:
        real_persist(path, configuration=configuration, snapshot=snapshot)
        with written:
            written.notify_all()

    monkeypatch.setattr(server_status, "persist_status_file", tracked_persist)
    return written


def _wait_status(
    cond: threading.Condition,
    status_path: Path,
    predicate: Callable[[dict[str, object]], bool],
    *,
    timeout: float,
    failure: str,
) -> dict[str, object]:
    body: dict[str, object] = {}

    def matched() -> bool:
        nonlocal body
        if not status_path.exists():
            return False
        body = _read_status(status_path)
        return predicate(body)

    with cond:
        assert cond.wait_for(matched, timeout=timeout), failure
    return body


def _start_status_daemon(
    path: Path, *, host: object | None = None
) -> tuple[threading.Thread, Path]:
    daemon_files.write_metadata(path, nonce="secret", pid=None, command=None)
    ready = threading.Event()

    def run_server() -> int:
        if host is None:
            return daemon.serve(
                path, idle_ttl_sec=30.0, expected_nonce="secret", on_ready=ready.set
            )
        return daemon.serve_host(
            cast("daemon.ModelHost", host),
            path,
            idle_ttl_sec=30.0,
            expected_nonce="secret",
            on_ready=ready.set,
        )

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    assert ready.wait(2.0), "status file never appeared"
    return thread, daemon_names.status_file_path(path)


def test_status_file_tracks_loader_transitions_and_matches_status_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """The status file appears at ``idle`` and follows loading -> ready -> unloaded, and its
    state fields equal the ``status`` op's at every point (one producer, C3)."""
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    release = threading.Event()

    def blocking_load() -> bool:
        release.wait(5.0)
        return True

    monkeypatch.setattr(embed, "ensure_loaded", blocking_load)
    monkeypatch.setattr(embed, "unload", lambda: None, raising=False)
    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-fake")
    monkeypatch.setattr(embed, "degraded_reason", lambda: None, raising=False)
    monkeypatch.setattr(embed, "last_error", lambda: "unavailable")

    status_path = daemon_names.status_file_path()
    status_written = _watch_status_writes(monkeypatch)
    host = make_host()

    def op_result() -> dict[str, object]:
        result = requests.answer({"op": "status"}, host)["result"]
        assert isinstance(result, dict)
        return cast("dict[str, object]", result)

    def wait_for_state(state: str) -> dict[str, object]:
        return _wait_status(
            status_written,
            status_path,
            lambda body: body["state"] == state,
            timeout=3.0,
            failure=f"status file never reached {state!r}",
        )

    # Initial ``idle`` (serve writes this right after listen; simulate that first write here).
    host.publish_status()
    idle = _read_status(status_path)
    assert idle["state"] == "idle"
    assert idle["resident"] is False
    assert _status_snapshot_fields(idle) == _status_snapshot_fields(op_result())
    # Liveness fields the observer relies on.
    assert idle["schema_version"] == 1
    # The daemon reports its own release so a client can tell it runs older code.
    assert idle["version"] == version.__version__
    assert idle["protocol"] == daemon_names.PROTOCOL_VERSION
    assert idle["pid"] == os.getpid()
    assert idle["socket"] == str(daemon_names.socket_path())
    assert isinstance(idle["written_at"], float)
    assert isinstance(idle["written_at_iso"], str)

    # loading: the transition write fires from start_loading after the loader lock is released.
    host.start_loading()
    loading = wait_for_state("loading")
    assert loading["resident"] is False
    assert _status_snapshot_fields(loading) == _status_snapshot_fields(op_result())

    # ready: _run_loader publishes the file once the (blocked) load completes.
    release.set()
    ready = wait_for_state("ready")
    assert ready["resident"] is True
    assert ready["device"] == "cpu"
    assert ready["model_revision"] == "rev-fake"
    assert _status_snapshot_fields(ready) == _status_snapshot_fields(op_result())

    # unloaded: the model-idle reaper publishes the file from _mark_unloaded.
    host._last_embed = time.monotonic() - 100.0
    assert host.unload_if_idle(1.0) is True
    unloaded = wait_for_state("unloaded")
    assert unloaded["resident"] is False
    assert unloaded["device"] is None
    assert _status_snapshot_fields(unloaded) == _status_snapshot_fields(op_result())


def test_status_file_is_atomic_and_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """A concurrent reader never parses a partial file, and the file mode is 0o600."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))

    host = make_host()
    host.publish_status()
    status_path = daemon_names.status_file_path()
    assert stat.S_IMODE(status_path.stat().st_mode) == 0o600

    stop = threading.Event()
    enough = threading.Event()
    barrier = threading.Barrier(4)
    lock = threading.Lock()
    parse_errors: list[Exception] = []
    counts = {"writes": 0, "reads": 0}

    def bump(key: str) -> None:
        with lock:
            counts[key] += 1
            if counts["writes"] >= 30 and counts["reads"] >= 60:
                enough.set()

    def writer() -> None:
        barrier.wait(timeout=2.0)
        while not stop.is_set():
            host.publish_status()
            bump("writes")

    def reader() -> None:
        barrier.wait(timeout=2.0)
        while not stop.is_set():
            try:
                text = status_path.read_text(encoding="utf-8")
            except FileNotFoundError:  # pragma: no cover - replace keeps the path present
                continue
            if not text:
                continue
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:  # pragma: no cover - would prove non-atomicity
                parse_errors.append(exc)
            else:
                bump("reads")

    threads = [threading.Thread(target=fn) for fn in (writer, writer, reader, reader)]
    for thread in threads:
        thread.start()
    try:
        assert enough.wait(timeout=5.0), f"expected concurrent writes/reads, got {counts}"
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=2.0)

    assert parse_errors == []
    assert counts["reads"] >= 60
    assert counts["writes"] >= 30
    assert stat.S_IMODE(status_path.stat().st_mode) == 0o600


def _drive_heartbeat_advance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, model_idle_sec: str | None
) -> tuple[float, float, object, bool]:
    """Run a live daemon until its heartbeat advances ``written_at`` and return the readings."""
    monkeypatch.setattr(housekeeping, "HEARTBEAT_INTERVAL_SEC", 0.02)
    status_written = _watch_status_writes(monkeypatch)
    if model_idle_sec is None:
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", raising=False)
    else:
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", model_idle_sec)

    path = tmp_path / "heartbeat.sock"
    thread, status_path = _start_status_daemon(path)
    try:
        first = _read_status(status_path)
        assert first["state"] == "idle"
        w0 = first["written_at"]
        assert isinstance(w0, float)
        updated = _wait_status(
            status_written,
            status_path,
            lambda cur: isinstance(cur["written_at"], float) and cur["written_at"] > w0,
            timeout=2.0,
            failure="heartbeat did not advance written_at",
        )
        written = updated["written_at"]
        assert isinstance(written, float)
    finally:
        embed_client.request_once(path, {"op": "shutdown"}, nonce="secret", timeout_sec=1.0)
        thread.join(timeout=2.0)
    return w0, written, updated["state"], thread.is_alive()


@pytest.mark.parametrize(
    "model_idle_sec",
    [
        pytest.param(None, id="idle_unload_on"),
        pytest.param("0", id="idle_unload_off"),
    ],
)
def test_heartbeat_advances_written_at(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_host: MakeHost,
    model_idle_sec: str | None,
) -> None:
    """Heartbeat refreshes ``written_at`` with state unchanged whether or not the reaper runs."""
    first_written, updated_written, updated_state, still_alive = _drive_heartbeat_advance(
        tmp_path, monkeypatch, model_idle_sec=model_idle_sec
    )
    assert updated_written > first_written
    assert updated_state == "idle"
    assert not still_alive


def test_heartbeat_is_not_stalled_by_model_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """A long operation holding ``_model_lock`` must not stall the heartbeat into staleness."""
    monkeypatch.setattr(housekeeping, "HEARTBEAT_INTERVAL_SEC", 0.02)
    status_written = _watch_status_writes(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")

    path = tmp_path / "locked.sock"
    host = make_host(path)
    thread, status_path = _start_status_daemon(path, host=host)
    try:
        with host.model_lock:
            w0 = _read_status(status_path)["written_at"]
            assert isinstance(w0, float)
            _wait_status(
                status_written,
                status_path,
                lambda cur: isinstance(cur["written_at"], float) and cur["written_at"] > w0,
                timeout=0.5,
                failure="heartbeat stalled behind a _model_lock holder (false staleness)",
            )
    finally:
        embed_client.request_once(path, {"op": "shutdown"}, nonce="secret", timeout_sec=1.0)
        thread.join(timeout=2.0)
    assert not thread.is_alive()


def test_status_file_goes_stale_when_writes_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """With no further writes, ``now - written_at`` crosses STATUS_STALE_SEC once the clock moves."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    now = [1_700_000_000.0]
    monkeypatch.setattr(server_status, "time", SimpleNamespace(time=lambda: now[0]))

    host = make_host()
    host.publish_status()
    status_path = daemon_names.status_file_path()
    written_at = _read_status(status_path)["written_at"]
    assert isinstance(written_at, float)
    assert written_at == now[0]
    assert now[0] - written_at < server_status.STATUS_STALE_SEC

    now[0] += server_status.STATUS_STALE_SEC + 0.1
    assert _read_status(status_path)["written_at"] == written_at
    assert now[0] - written_at > server_status.STATUS_STALE_SEC

    host.publish_status()
    refreshed_at = _read_status(status_path)["written_at"]
    assert isinstance(refreshed_at, float)
    assert now[0] - refreshed_at < server_status.STATUS_STALE_SEC


def test_clean_shutdown_unlinks_status_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """A clean daemon shutdown removes the status file next to the socket."""
    path = tmp_path / "shutdown-status.sock"
    thread, status_path = _start_status_daemon(path)
    assert status_path.exists()

    embed_client.request_once(path, {"op": "shutdown"}, nonce="secret", timeout_sec=1.0)
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert not status_path.exists()
    assert not path.exists()


def test_status_file_not_resurrected_after_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """A loader thread completing during/after teardown must not recreate the status file once
    serve() has begun shutdown — the _status_shutdown latch suppresses late writes (regression)."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    host = make_host()
    host.publish_status()
    status_path = daemon_names.status_file_path()
    assert status_path.exists()

    # Teardown begins exactly as serve()'s finally does: latch first, then unlink.
    host.closing.set()
    status_path.unlink()

    # A loader thread finishing now (e.g. a blocked load that just completed) must NOT resurrect it.
    host._state = "ready"
    host.publish_status()
    assert not status_path.exists()
