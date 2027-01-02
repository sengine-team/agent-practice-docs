"""Embed daemon client requests: framing, document batching and recovery after a dead socket."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.semantic import daemon_connect, daemon_files, daemon_framing, daemon_names
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.daemon_client import control, recovery, startup, timeouts
from agent_practice_docs.semantic.embedding import server as daemon
from tests.semantic.daemon_support import (
    always_can_connect,
    forbidden_call,
    loader_metadata,
    never_can_connect,
    ok_outcome,
    secret_metadata_reader,
    skip_ensure,
)

if TYPE_CHECKING:
    from pathlib import Path


def _message_texts(message: dict[str, object]) -> list[str]:
    raw_texts = message["texts"]
    if not isinstance(raw_texts, list):
        raise AssertionError("embed_documents request must contain a text list")
    texts: list[str] = []
    for raw_text in cast("list[object]", raw_texts):
        if not isinstance(raw_text, str):
            raise AssertionError("embed_documents request must contain only strings")
        texts.append(raw_text)
    return texts


def _err(error: str) -> embed_client.RequestOutcome:
    """A ``request_once`` stand-in for a non-busy ``{"ok": false, "error": ...}`` reply."""
    return embed_client.RequestOutcome(ok=False, error=error)


def test_request_round_trips_json_to_existing_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    received: list[dict[str, object]] = []
    ready = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        sock.listen(1)
        ready.set()
        conn, _ = sock.accept()
        with conn, sock:
            line = conn.makefile("rb").readline()
            payload = json.loads(line.decode("utf-8"))
            received.append(payload)
            conn.sendall(json.dumps({"ok": True, "result": [0.25, 0.75]}).encode() + b"\n")

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(timeout=1)

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(startup, "ensure_daemon", no_ensure)

    result = control.request("embed_query", {"text": "hello"})

    thread.join(timeout=1)
    assert received == [{"op": "embed_query", "text": "hello"}]
    assert result == [0.25, 0.75]


def test_request_does_not_replace_live_daemon_on_transport_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    path.write_text("placeholder", encoding="utf-8")
    ensure_calls: list[Path] = []

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)

    def record_ensure(target: Path) -> None:
        ensure_calls.append(target)

    def can_connect(_path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True) -> bool:
        return True

    monkeypatch.setattr(startup, "ensure_daemon", record_ensure)
    monkeypatch.setattr(daemon_connect, "can_connect", can_connect)

    def raise_transport_error(*_args: object, **_kwargs: object) -> object:
        raise OSError("transient transport failure")

    monkeypatch.setattr(embed_client, "request_once", raise_transport_error)

    # A connectable (alive) socket that fails the request is BUSY, not empty:
    # it must be surfaced as DaemonBusyError, never silently collapsed to None.
    with pytest.raises(embed_client.DaemonBusyError):
        control.request("status", {})
    assert ensure_calls == [path]
    assert path.exists()


def test_request_raises_unavailable_when_daemon_cannot_be_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)

    def fail_ensure(_target: Path) -> None:
        raise RuntimeError("embedding daemon did not start")

    monkeypatch.setattr(startup, "ensure_daemon", fail_ensure)

    with pytest.raises(embed_client.DaemonUnavailableError):
        control.request("status", {})


def test_request_raises_busy_when_socket_alive_but_request_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"

    def no_ensure(_target: Path) -> None:
        return None

    def always_connectable(
        _path: Path, *, timeout_sec: float = 0.05, tighten_mode: bool = True
    ) -> bool:
        return True

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", no_ensure)
    monkeypatch.setattr(daemon_connect, "can_connect", always_connectable)

    def raise_timeout(*_args: object, **_kwargs: object) -> object:
        raise TimeoutError("daemon busy loading model")

    monkeypatch.setattr(embed_client, "request_once", raise_timeout)

    with pytest.raises(embed_client.DaemonBusyError):
        control.request("status", {})


def test_encode_request_uses_exact_json_frame_with_nonce() -> None:
    message: dict[str, object] = {"op": "embed_documents", "texts": ['quote"slash\\', "é"]}

    frame = embed_client.encode_request(message, nonce="secret")

    assert frame == json.dumps({**message, "nonce": "secret"}).encode("utf-8") + b"\n"


def test_document_request_batches_respect_configured_count_and_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", "3")
    texts = [f"document {index}" for index in range(7)]

    batches = recovery.document_request_batches(texts, nonce="secret")

    assert [len(batch) for batch in batches] == [3, 3, 1]
    assert [text for batch in batches for text in batch] == texts
    assert all(
        len(embed_client.encode_request({"op": "embed_documents", "texts": batch}, nonce="secret"))
        <= daemon_framing.MAX_REQUEST_BYTES
        for batch in batches
    )


@pytest.mark.parametrize("limit", ["0", "-1", "invalid"])
def test_document_request_batches_reject_invalid_count(
    monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", limit)

    with pytest.raises(ValueError):
        recovery.document_request_batches(["document"], nonce=None)


def test_request_document_embeddings_splits_exact_encoded_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    frames: list[bytes] = []

    def fake_request_once(
        _path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        del timeout_sec
        frame = embed_client.encode_request(message, nonce=nonce)
        frames.append(frame)
        return ok_outcome([[float(ord(text[0]))] for text in _message_texts(message)])

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", skip_ensure)
    monkeypatch.setattr(
        daemon_files,
        "read_metadata",
        secret_metadata_reader(path),
    )
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", 110)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)

    result = control.request_document_embeddings(
        ["plain" * 6, 'quote"slash\\', "é" * 8, "tail" * 6]
    )

    assert result == [[float(ord("p"))], [float(ord("q"))], [float(ord("é"))], [float(ord("t"))]]
    assert len(frames) > 1
    assert all(len(frame) <= daemon_framing.MAX_REQUEST_BYTES for frame in frames)


def test_document_request_batches_accept_an_exact_frame_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message: dict[str, object] = {"op": "embed_documents", "texts": ["boundary"]}
    limit = len(embed_client.encode_request(message, nonce="secret"))
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", limit)

    batches = recovery.document_request_batches(["boundary"], nonce="secret")

    assert batches == [["boundary"]]


def test_request_once_rejects_oversized_frame_before_opening_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    message: dict[str, object] = {"op": "embed_documents", "texts": ["too large"]}
    frame_size = len(embed_client.encode_request(message, nonce="secret"))
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", frame_size - 1)
    monkeypatch.setattr(daemon.socket, "socket", forbidden_call("socket"))

    with pytest.raises(embed_client.DaemonRequestTooLargeError):
        embed_client.request_once(tmp_path / "embed.sock", message, nonce="secret")


def test_request_document_embeddings_reports_oversized_text_position_and_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    text = "é" * 8
    message: dict[str, object] = {"op": "embed_documents", "texts": [text]}
    size = len(embed_client.encode_request(message, nonce="secret"))
    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", skip_ensure)
    monkeypatch.setattr(
        daemon_files,
        "read_metadata",
        secret_metadata_reader(path),
    )
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", size - 1)

    with pytest.raises(
        embed_client.DaemonRequestTooLargeError,
        match=rf"index 0 needs {size} bytes; maximum request is {size - 1} bytes",
    ):
        control.request_document_embeddings([text])


def test_document_request_batches_report_oversized_text_after_a_flushed_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nonce = "secret"
    small_text = "fits"
    oversized_text = "é" * 8
    oversized_message: dict[str, object] = {
        "op": "embed_documents",
        "texts": [oversized_text],
    }
    oversized_size = len(embed_client.encode_request(oversized_message, nonce=nonce))
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", oversized_size - 1)

    with pytest.raises(
        embed_client.DaemonRequestTooLargeError,
        match=rf"index 1 needs {oversized_size} bytes; maximum request is {oversized_size - 1} bytes",
    ):
        recovery.document_request_batches([small_text, oversized_text], nonce=nonce)


def test_request_document_embeddings_replans_remaining_texts_after_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    nonces = iter(["old", "replacement-nonce"])
    ensure_calls: list[Path] = []
    attempts: list[tuple[str | None, list[str]]] = []

    def fake_ensure(target: Path) -> None:
        ensure_calls.append(target)

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return loader_metadata(path, nonce=next(nonces))

    def fake_request_once(
        _path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        del timeout_sec
        request_texts = _message_texts(message)
        attempts.append((nonce, request_texts))
        if nonce == "old" and request_texts[0] == "c" * 10:
            raise OSError("dead socket")
        return ok_outcome([[float(ord(text[0]))] for text in request_texts])

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", fake_ensure)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    monkeypatch.setattr(daemon_connect, "can_connect", never_can_connect)
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", 85)

    result = control.request_document_embeddings(["a" * 10, "b" * 10, "c" * 10, "d" * 10])

    assert result == [[float(ord(letter))] for letter in "abcd"]
    assert ensure_calls == [path, path]
    assert attempts == [
        ("old", ["a" * 10, "b" * 10]),
        ("old", ["c" * 10, "d" * 10]),
        ("replacement-nonce", ["c" * 10]),
        ("replacement-nonce", ["d" * 10]),
    ]


def test_request_document_embeddings_keeps_original_index_after_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    first_text = "a" * 30
    failed_text = "b" * 30
    oversized_text = "é" * 8
    replacement_nonce = "replacement-nonce"
    oversized_message: dict[str, object] = {
        "op": "embed_documents",
        "texts": [oversized_text],
    }
    oversized_size = len(embed_client.encode_request(oversized_message, nonce=replacement_nonce))
    nonces = iter(["old", replacement_nonce])

    def fake_read_metadata(_path: Path) -> daemon_files.DaemonMetadata:
        return loader_metadata(path, nonce=next(nonces))

    def fake_request_once(
        _path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        del timeout_sec
        if nonce == "old" and _message_texts(message) == [failed_text]:
            raise OSError("dead socket")
        return ok_outcome([[1.0] for _text in _message_texts(message)])

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", skip_ensure)
    monkeypatch.setattr(daemon_files, "read_metadata", fake_read_metadata)
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    monkeypatch.setattr(daemon_connect, "can_connect", never_can_connect)
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", oversized_size - 1)

    with pytest.raises(
        embed_client.DaemonRequestTooLargeError,
        match=rf"index 2 needs {oversized_size} bytes; maximum request is {oversized_size - 1} bytes",
    ):
        control.request_document_embeddings([first_text, failed_text, oversized_text])


def test_request_document_embeddings_discards_completed_vectors_after_later_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    results: list[embed_client.RequestOutcome] = [
        ok_outcome([[1.0]]),
        _err("embed_documents failed"),
    ]

    def fake_request_once(
        _path: Path,
        _message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = timeouts.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> embed_client.RequestOutcome:
        del nonce, timeout_sec
        return results.pop(0)

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", skip_ensure)
    monkeypatch.setattr(
        daemon_files,
        "read_metadata",
        secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_client, "request_once", fake_request_once)
    monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", 75)

    assert control.request_document_embeddings(["a" * 10, "b" * 10]) is None


def test_request_document_embeddings_raises_busy_for_a_live_failed_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"

    def fail_request_once(*_args: object, **_kwargs: object) -> object:
        raise OSError("daemon busy")

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", skip_ensure)
    monkeypatch.setattr(
        daemon_files,
        "read_metadata",
        secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_client, "request_once", fail_request_once)
    monkeypatch.setattr(daemon_connect, "can_connect", always_can_connect)

    with pytest.raises(embed_client.DaemonBusyError, match="not responding"):
        control.request_document_embeddings(["one"])


def test_request_document_embeddings_recovers_a_dead_socket_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    ensure_calls: list[Path] = []
    request_attempts: list[object] = []

    def fake_ensure(target: Path) -> None:
        ensure_calls.append(target)

    def fail_request_once(*_args: object, **_kwargs: object) -> object:
        request_attempts.append(object())
        raise OSError("dead socket")

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    monkeypatch.setattr(startup, "ensure_daemon", fake_ensure)
    monkeypatch.setattr(
        daemon_files,
        "read_metadata",
        secret_metadata_reader(path),
    )
    monkeypatch.setattr(embed_client, "request_once", fail_request_once)
    monkeypatch.setattr(daemon_connect, "can_connect", never_can_connect)

    assert control.request_document_embeddings(["one"]) is None
    assert ensure_calls == [path, path]
    assert len(request_attempts) == 2


def test_request_returns_none_for_invalid_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "embed.sock"
    metadata_path = daemon_names.metadata_file_path(path)
    metadata_path.write_text("x" * (daemon_files.MAX_METADATA_BYTES + 1), encoding="utf-8")
    request_calls: list[Path] = []

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(startup, "ensure_daemon", no_ensure)

    def record_request_once(target: Path, *_args: object, **_kwargs: object) -> object:
        request_calls.append(target)
        return "unexpected"

    monkeypatch.setattr(embed_client, "request_once", record_request_once)

    assert control.request("status", {}) is None
    assert request_calls == []


def test_request_returns_none_for_oversized_daemon_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "oversized-response.sock"
    ready = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        sock.listen(1)
        ready.set()
        conn, _ = sock.accept()
        sock.close()
        with conn:
            conn.recv(4096)
            conn.sendall(b"x" * (daemon_framing.MAX_RESPONSE_BYTES + 1))

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(timeout=1)

    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)

    def no_ensure(_path: Path) -> None:
        return None

    monkeypatch.setattr(startup, "ensure_daemon", no_ensure)

    assert control.request("status", {}) is None
    thread.join(timeout=1)


def test_request_once_times_out_when_daemon_does_not_respond(tmp_path: Path) -> None:
    path = tmp_path / "silent.sock"
    ready = threading.Event()
    release = threading.Event()

    def server() -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        sock.listen(1)
        ready.set()
        conn, _ = sock.accept()
        with conn, sock:
            release.wait(timeout=5.0)

    thread = threading.Thread(target=server)
    thread.start()
    assert ready.wait(timeout=1)

    try:
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            embed_client.request_once(path, {"op": "status"}, timeout_sec=0.05)
        elapsed = time.monotonic() - start
    finally:
        release.set()
        thread.join(timeout=1)
    assert elapsed < 0.3
