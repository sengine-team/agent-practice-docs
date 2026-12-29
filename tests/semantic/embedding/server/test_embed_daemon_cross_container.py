"""End-to-end proof of the cross-container embed-daemon contract.

Same-host stand-in for several containers sharing one daemon: a real ``serve()``
loop over a real Unix socket, driven through the public ``request``/``ensure_ready``
client path. Torch is never imported — the ``embed`` contract is stubbed so the
loader, idle-unload, and status paths run without a model. Proves: one shared
model load across an owner and a connect-only client, idle-unload then transparent
reload, and honest CPU-fallback reporting through ``status``.
"""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import threading
import time
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.semantic import daemon_connect, daemon_files, daemon_framing, daemon_names
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.daemon_client import control, readiness, startup
from agent_practice_docs.semantic.embedding import embed
from agent_practice_docs.semantic.embedding import server as daemon

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

NONCE = "secret"


def _assert_vector(value: object) -> None:
    assert isinstance(value, list)
    assert len(cast("list[object]", value)) == embed.DIM


def _assert_vectors(value: object, count: int) -> None:
    assert isinstance(value, list)
    assert len(cast("list[object]", value)) == count


@pytest.fixture
def loader_reset() -> Iterator[None]:
    """Reset the module-level loader/model state around each cross-container test."""

    def _reset() -> None:
        daemon._loader_thread = None
        daemon._loader_state = "idle"
        daemon._loader_error = None
        daemon._loader_degraded_reason = None
        daemon._last_embed_monotonic = None

    _reset()
    try:
        yield
    finally:
        _reset()


def _stub_embed(
    monkeypatch: pytest.MonkeyPatch,
    *,
    device: str = "cpu",
    degraded: str | None = None,
) -> dict[str, list[object]]:
    """Stub the embed contract so the daemon serves deterministic vectors torch-free."""
    calls: dict[str, list[object]] = {"load": [], "unload": [], "documents": []}
    vector = [0.125] * embed.DIM

    def fake_ensure_loaded() -> bool:
        calls["load"].append(True)
        return True

    def fake_unload() -> None:
        calls["unload"].append(True)

    def fake_embed_query(text: str) -> list[float]:
        return list(vector)

    def fake_embed_documents(texts: list[str]) -> list[list[float]]:
        calls["documents"].append(list(texts))
        return [list(vector) for _ in texts]

    monkeypatch.setattr(embed, "ensure_loaded", fake_ensure_loaded)
    monkeypatch.setattr(embed, "unload", fake_unload, raising=False)
    monkeypatch.setattr(embed, "embed_query", fake_embed_query)
    monkeypatch.setattr(embed, "embed_documents", fake_embed_documents)
    monkeypatch.setattr(embed, "model_device", lambda: device)
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-fake")
    monkeypatch.setattr(embed, "last_degraded_reason", lambda: degraded, raising=False)
    monkeypatch.setattr(embed, "last_semantic_error", lambda: None)
    return calls


def _serve_in_thread(path: Path, monkeypatch: pytest.MonkeyPatch) -> threading.Thread:
    """Start a real daemon on ``path`` and point the client path at it."""
    daemon_files.write_metadata(path, nonce=NONCE, pid=None, command=None)
    monkeypatch.setattr(daemon_names, "socket_path", lambda: path)
    thread = threading.Thread(
        target=lambda: daemon.serve(path, idle_ttl_sec=30.0, expected_nonce=NONCE),
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 2.0
    while not daemon_connect.can_connect(path):
        assert time.monotonic() < deadline, "daemon socket never became connectable"
        time.sleep(0.01)
    return thread


def _shutdown(path: Path, thread: threading.Thread) -> None:
    if thread.is_alive() and path.exists():
        control.stop_daemon(path, timeout_sec=1.0)
    thread.join(timeout=2.0)


def test_shared_daemon_single_load_across_owner_and_connect_only_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """One owner + one connect-only client share exactly one model load over the socket."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", raising=False)
    calls = _stub_embed(monkeypatch)
    path = tmp_path / "embed.sock"
    thread = _serve_in_thread(path, monkeypatch)

    # A spawn attempt in this window would be a bug — fail loudly if anything spawns.
    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("no client should spawn a daemon while one is up")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)

    try:
        # Owner: may spawn, but the socket is already up so it just connects + waits.
        owner = readiness.ensure_ready(5.0, spawn=True)
        assert owner["state"] == "ready"
        assert owner["resident"] is True

        # Connect-only client: never spawns; connects to the shared daemon.
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", "2")
        client = readiness.ensure_ready(5.0)
        assert client["state"] == "ready"

        # Both routes serve real-shaped vectors from the one shared model. The client request
        # limit permits one text per frame but not the aggregate, so this proves the
        # connect-only route frames document requests without starting another owner.
        _assert_vector(control.request("embed_query", {"text": "hello"}))
        texts = ["a" * 30, "b" * 30, "c" * 30]
        one_text_frame = embed_client.encode_request(
            {"op": "embed_documents", "texts": [texts[0]]}, nonce=NONCE
        )
        monkeypatch.setattr(daemon_framing, "MAX_REQUEST_BYTES", len(one_text_frame))
        _assert_vectors(control.request_document_embeddings(texts), len(texts))
        assert calls["documents"] == [[text] for text in texts]

        # The point of the whole design: a single shared load, not one per client.
        assert len(calls["load"]) == 1
        assert calls["unload"] == []
    finally:
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", raising=False)
        _shutdown(path, thread)


def test_shared_daemon_idle_unload_then_reload_serves_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """The shared model unloads when idle, then transparently reloads on the next embed."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    calls = _stub_embed(monkeypatch)
    path = tmp_path / "embed.sock"
    thread = _serve_in_thread(path, monkeypatch)

    try:
        _assert_vector(control.request("embed_query", {"text": "warm"}))
        assert len(calls["load"]) == 1

        # Backdate the last embed so the idle budget is exceeded, then unload.
        daemon._last_embed_monotonic = time.monotonic() - 100.0
        assert daemon._maybe_unload_idle_model(1.0) is True
        assert daemon._loader_snapshot()[0] == "unloaded"
        assert len(calls["unload"]) == 1

        # Next embed reloads the one shared model and still returns a valid vector.
        _assert_vector(control.request("embed_query", {"text": "again"}))
        assert len(calls["load"]) == 2
    finally:
        _shutdown(path, thread)


def test_shared_daemon_status_reports_cpu_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loader_reset: None
) -> None:
    """Under auto policy, a CUDA-load failure that fell back to CPU is visible in status.

    Also exercises the current protocol wire shape end-to-end: ``ensure_ready`` kicks the loader with
    an ``ensure`` op then polls the pure ``status`` op to ready over a real socket, and the
    snapshot carries the full field set (``available`` alias, ``last_embed_age_sec``, and no
    ``resident_vram_bytes`` off CUDA).
    """
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    reason = "cuda load failed: out of memory; running on CPU"
    _stub_embed(monkeypatch, device="cpu", degraded=reason)
    path = tmp_path / "embed.sock"
    thread = _serve_in_thread(path, monkeypatch)

    try:
        status = readiness.ensure_ready(5.0, spawn=True)
        assert status["state"] == "ready"
        assert status["resident"] is True
        # ``available`` is retained as a derived alias of ``resident``.
        assert status["available"] is True
        assert status["available"] == status["resident"]
        assert status["device"] == "cpu"
        assert status["device_policy"] == "auto"
        assert status["model_revision"] == "rev-fake"
        assert status["degraded_reason"] == reason
        # Resident model => a real (non-null) idle age; CPU device => no VRAM field.
        age = status["last_embed_age_sec"]
        assert isinstance(age, float)
        assert age >= 0.0
        assert "resident_vram_bytes" not in status

        # A pure ``status`` poll round-trips the same snapshot without loading anything.
        polled = control.request("status", {})
        assert isinstance(polled, dict)
        assert polled["state"] == "ready"
        assert polled["available"] is True
    finally:
        _shutdown(path, thread)
