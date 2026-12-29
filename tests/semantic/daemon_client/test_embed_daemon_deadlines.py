"""Embed daemon client deadlines: interactive search budgets, busy replies and retry backoff."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import socket
import subprocess
import threading
import time
from typing import TYPE_CHECKING, NoReturn

import pytest

from agent_practice_docs.core.search_budget import (
    SearchBudget,
    SearchDeadlineExceeded,
    use_search_budget,
)
from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_files,
    daemon_framing,
    daemon_names,
    daemon_ownership,
)
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.daemon_client import control, startup, timeouts
from agent_practice_docs.semantic.embedding import requests
from agent_practice_docs.semantic.embedding import server as daemon
from tests.semantic.daemon_support import (
    _forbidden_call,
    _never_can_connect,
    _no_ensure,
    _ok,
    _secret_metadata_reader,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.semantic.conftest import MakeHost


def test_interactive_budget_caps_a_silent_socket_read() -> None:
    reader, writer = socket.socketpair()
    budget = SearchBudget(time.monotonic() + 0.03, threading.Event())
    started = time.monotonic()
    try:
        with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded):
            daemon_framing.read_line_limited(reader, max_bytes=1024, timeout_sec=0.2)
        assert time.monotonic() - started < 0.15
    finally:
        reader.close()
        writer.close()


def test_interactive_cancellation_interrupts_a_silent_socket_read() -> None:
    reader, writer = socket.socketpair()
    cancelled = threading.Event()
    budget = SearchBudget(time.monotonic() + 60.0, cancelled)
    timer = threading.Timer(0.03, cancelled.set)
    started = time.monotonic()
    timer.start()
    try:
        with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded, match="cancel"):
            daemon_framing.read_line_limited(reader, max_bytes=1024, timeout_sec=30.0)
        assert time.monotonic() - started < 1.0
    finally:
        timer.cancel()
        timer.join()
        reader.close()
        writer.close()


def test_interactive_budget_caps_busy_document_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def always_busy(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client.RequestOutcome:
        return embed_client.RequestOutcome(ok=False, busy=True, retry_after_sec=0.1)

    def retry_sleep(_attempt: int, _retry_after_sec: float | None) -> float:
        return 0.1

    monkeypatch.setattr(embed_client, "request_once", always_busy)
    monkeypatch.setattr(timeouts, "busy_retry_sleep_sec", retry_sleep)
    budget = SearchBudget(time.monotonic() + 0.03, threading.Event())
    started = time.monotonic()
    with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded):
        embed_client.send_embed_frame(
            tmp_path / "daemon.sock",
            {"op": "embed_documents", "texts": ["test"]},
            nonce="test",
            timeout_sec=1.0,
            budget=timeouts.RetryBudget(0.2, started),
        )
    assert time.monotonic() - started < 0.15


def test_interactive_budget_caps_connect_only_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "0.2")
    budget = SearchBudget(time.monotonic() + 0.03, threading.Event())
    started = time.monotonic()
    with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded):
        startup.require_running_daemon(tmp_path / "absent.sock")
    assert time.monotonic() - started < 0.15


def test_interactive_budget_rejects_an_embedding_returned_after_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]

    def late_result(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client.RequestOutcome:
        clock[0] = 2.0
        return embed_client.RequestOutcome(ok=True, result=[0.1])

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(embed_client, "request_once", late_result)
    with (
        use_search_budget(SearchBudget(1.0, threading.Event())),
        pytest.raises(SearchDeadlineExceeded),
    ):
        embed_client.send_embed_frame(
            tmp_path / "daemon.sock",
            {"op": "embed_query", "text": "test"},
            nonce="test",
            timeout_sec=30.0,
            budget=timeouts.RetryBudget(60.0, 0.0),
        )


def test_interactive_budget_caps_daemon_startup_lock_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    target = tmp_path / "daemon.sock"
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", raising=False)
    monkeypatch.setattr(daemon_connect, "can_connect", _never_can_connect)
    monkeypatch.setattr(subprocess, "Popen", _forbidden_call("spawn after budget expiry"))
    with daemon_ownership.open_private_lock(target.with_suffix(".lock")) as held_lock:
        fcntl.flock(held_lock.fileno(), fcntl.LOCK_EX)

        def release() -> None:
            fcntl.flock(held_lock.fileno(), fcntl.LOCK_UN)

        timer = threading.Timer(0.3, release)
        timer.start()
        try:
            with (
                use_search_budget(SearchBudget(time.monotonic() + 0.03, threading.Event())),
                pytest.raises(SearchDeadlineExceeded),
            ):
                startup.ensure_daemon(target)
        finally:
            timer.cancel()
            timer.join()
            release()


def _busy(*, state: str = "loading", retry_after_sec: float = 0.01) -> embed_client.RequestOutcome:
    """A ``request_once`` stand-in for a ``{"ok": false, "busy": true, ...}`` reply."""
    return embed_client.RequestOutcome(
        ok=False, busy=True, retry_after_sec=retry_after_sec, state=state
    )


def test_embed_query_returns_busy_within_server_busy_wait_sec_when_loader_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """A loader that has not finished within ``SERVER_BUSY_WAIT_SEC`` yields an honest busy
    envelope instead of holding the connection open for the full ``EMBED_LOADER_WAIT_SEC`` —
    the production failure this feature fixes.
    """
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(daemon_framing, "SERVER_BUSY_WAIT_SEC", 0.05)
    release = threading.Event()

    def blocking_load() -> bool:
        release.wait(5.0)
        return True

    def fail_embed_query(_text: str) -> NoReturn:
        raise AssertionError("must never encode without a ready model")

    monkeypatch.setattr(embed, "ensure_loaded", blocking_load)
    monkeypatch.setattr(embed, "embed_query", fail_embed_query)

    host = make_host()
    try:
        started = time.monotonic()
        response = requests.answer({"op": "embed_query", "text": "hi"}, host)
        elapsed = time.monotonic() - started

        assert response == {
            "ok": False,
            "busy": True,
            "state": "loading",
            "retry_after_sec": 0.05,
        }
        assert elapsed < 1.0, "busy reply must return well inside a client's timeout"
    finally:
        release.set()


def test_request_retries_busy_reply_until_loader_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``request`` treats a busy reply as transient: it retries with backoff and succeeds once
    the loader finishes, rather than surfacing ``DaemonBusyError`` on the first busy reply.
    """
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(daemon_files, "read_metadata", _secret_metadata_reader(path))

    outcomes = iter([_busy(), _busy(), _ok([0.5, 0.5])])
    attempts: list[None] = []

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        attempts.append(None)
        return next(outcomes)

    monkeypatch.setattr(embed_client, "request_once", fake_request_once)

    result = control.request("embed_query", {"text": "hello"})

    assert result == [0.5, 0.5]
    assert len(attempts) == 3


def test_request_raises_daemon_busy_error_after_deadline_with_elapsed_and_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Busy-retry exhaustion raises ``DaemonBusyError`` carrying the elapsed seconds and the
    number of busy responses seen, once the query deadline is exceeded.
    """
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", _no_ensure)
    monkeypatch.setattr(daemon_files, "read_metadata", _secret_metadata_reader(path))
    monkeypatch.setattr(timeouts, "EMBED_QUERY_DEADLINE_SEC", 0.05)

    def always_busy(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        return _busy(retry_after_sec=0.01)

    monkeypatch.setattr(embed_client, "request_once", always_busy)

    started = time.monotonic()
    with pytest.raises(
        embed_client.DaemonBusyError,
        match=r"\d+\.\d+s elapsed across \d+ busy responses",
    ):
        control.request("embed_query", {"text": "hello"})
    assert time.monotonic() - started < 0.5


def test_send_embed_frame_does_not_start_a_request_after_its_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[float] = []

    def record_request(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client.RequestOutcome:
        del nonce
        calls.append(timeout_sec)
        return _ok("unexpected")

    monkeypatch.setattr(daemon.time, "monotonic", lambda: 11.0)
    monkeypatch.setattr(embed_client, "request_once", record_request)

    with pytest.raises(embed_client.DaemonBusyError, match="across 0 busy responses"):
        embed_client.send_embed_frame(
            tmp_path / "embed.sock",
            {"op": "embed_query", "text": "query"},
            nonce="nonce",
            timeout_sec=30.0,
            budget=timeouts.RetryBudget(0.5, 10.0),
        )

    assert calls == []


def test_send_embed_frame_caps_each_request_timeout_to_remaining_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_timeouts: list[float] = []

    def record_request(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None,
        timeout_sec: float,
    ) -> embed_client.RequestOutcome:
        del nonce
        request_timeouts.append(timeout_sec)
        return _ok("completed")

    monkeypatch.setattr(daemon.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(embed_client, "request_once", record_request)

    result = embed_client.send_embed_frame(
        tmp_path / "embed.sock",
        {"op": "embed_query", "text": "query"},
        nonce="nonce",
        timeout_sec=30.0,
        budget=timeouts.RetryBudget(1.0, 9.5),
    )

    assert result == "completed"
    assert request_timeouts == [0.5]


def test_embed_client_timeout_scales_above_flat_timeout_for_a_near_max_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A frame near ``MAX_REQUEST_BYTES`` computes a budget above ``CLIENT_REQUEST_TIMEOUT_SEC``
    — asserted on the computed value only, never by timing a real call.
    """
    del monkeypatch
    frame_bytes = daemon_framing.MAX_REQUEST_BYTES - 64

    budget = timeouts.embed_request_timeout_sec(frame_bytes)

    scaled = timeouts.EMBED_REQUEST_BASE_SEC + frame_bytes / timeouts.EMBED_REQUEST_BYTES_PER_SEC
    expected = min(max(scaled, timeouts.EMBED_REQUEST_MIN_SEC), timeouts.EMBED_REQUEST_MAX_SEC)
    assert budget == expected
    assert budget > timeouts.CLIENT_REQUEST_TIMEOUT_SEC


def test_socket_path_differs_between_protocol_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The protocol bump changes the socket digest so an old client never meets a new daemon."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))

    monkeypatch.setattr(daemon_names, "PROTOCOL_VERSION", "3")
    path_v3 = daemon_names.socket_path()
    monkeypatch.setattr(daemon_names, "PROTOCOL_VERSION", "4")
    path_v4 = daemon_names.socket_path()

    assert path_v3 != path_v4


def test_query_busy_deadline_is_shorter_than_the_document_deadline() -> None:
    """A query must not wait the document budget: it sits on the interactive search path.

    Waiting ten minutes for a busy daemon is worse there than returning the BM25 result the
    caller already has, so ``embed_query`` gets its own, much shorter busy-retry budget.
    """
    query_deadline = timeouts.client_deadline_sec("embed_query")
    document_deadline = timeouts.client_deadline_sec("embed_documents")

    assert query_deadline == timeouts.EMBED_QUERY_DEADLINE_SEC
    assert document_deadline == timeouts.EMBED_REQUEST_DEADLINE_SEC
    assert query_deadline < document_deadline


def test_query_busy_deadline_honors_its_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_QUERY_DEADLINE_SEC", "5")
    assert timeouts.client_deadline_sec("embed_query") == 5.0

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_QUERY_DEADLINE_SEC", "not-a-number")
    assert timeouts.client_deadline_sec("embed_query") == timeouts.EMBED_QUERY_DEADLINE_SEC


def test_busy_retry_backoff_is_capped_so_one_sleep_cannot_outlast_the_deadline() -> None:
    """Unbounded doubling reaches ~17 minutes by the tenth attempt.

    A single sleep that long would overshoot the very deadline the retry loop exists to
    respect, so the backoff is capped before jitter is applied.
    """
    ceiling = timeouts.BUSY_RETRY_MAX_SLEEP_SEC * 1.5  # cap plus the maximum jitter

    for attempt in range(1, 21):
        assert timeouts.busy_retry_sleep_sec(attempt, None) <= ceiling

    assert timeouts.busy_retry_sleep_sec(20, 2.0) <= ceiling
