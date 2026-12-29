"""Embed daemon loader: the five-state loader machine, model idle-unload and status snapshots."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
import threading
import time
from typing import TYPE_CHECKING, cast

from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.embedding import housekeeping, requests
from agent_practice_docs.semantic.provider import DaemonConfiguration
from tests.semantic.daemon_support import _noop_loader_start

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    import pytest

    from tests.semantic.conftest import MakeHost


def _install_fake_loader(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    available: bool = True,
    device: str = "cpu",
    degraded: str | None = None,
    semantic_error: str | None = "semantic embeddings unavailable",
) -> dict[str, list[object]]:
    """Stub the embed contract so the daemon loader runs torch-free; return a call log."""
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    calls: dict[str, list[object]] = {"load": [], "unload": []}

    def fake_ensure_loaded() -> bool:
        calls["load"].append(True)
        return available

    def fake_unload() -> None:
        calls["unload"].append(True)

    monkeypatch.setattr(embed, "ensure_loaded", fake_ensure_loaded)
    monkeypatch.setattr(embed, "unload", fake_unload, raising=False)
    monkeypatch.setattr(embed, "model_device", lambda: device)
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-fake")
    monkeypatch.setattr(embed, "degraded_reason", lambda: degraded, raising=False)
    monkeypatch.setattr(embed, "last_error", lambda: semantic_error)
    return calls


def test_loader_state_machine_full_cycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """idle -> loading -> ready -> unloaded -> loading -> ready with one shared model."""
    calls = _install_fake_loader(monkeypatch, tmp_path, available=True, device="cpu")

    host = make_host()
    assert host.loader_state()[0] == "idle"

    state, error = host.wait_for_loader(5.0)
    assert state == "ready"
    assert error is None
    assert len(calls["load"]) == 1

    # Model-idle unload: backdate the last embed so the idle budget is exceeded.
    host._last_embed = time.monotonic() - 100.0
    assert host.unload_if_idle(1.0) is True
    assert host.loader_state()[0] == "unloaded"
    assert len(calls["unload"]) == 1

    # Re-arm: the next embed op transparently reloads the shared model.
    state, error = host.wait_for_loader(5.0)
    assert state == "ready"
    assert len(calls["load"]) == 2


def test_idle_unload_writes_only_the_actual_custom_socket_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """The reaper keeps a custom server's unload status beside its actual socket."""
    _install_fake_loader(monkeypatch, tmp_path, available=True, device="cpu")
    production = daemon_names.default_configuration()
    experimental = DaemonConfiguration(
        identity=production.identity,
        protocol_version="test-experimental",
        socket_partition="test-experimental",
        device_component="cpu",
        command_builder=production.command_builder,
    )
    served_socket = tmp_path / "served.sock"
    served_status = daemon_names.status_file_path(served_socket, configuration=experimental)
    configured_status = daemon_names.status_file_path(configuration=experimental)
    host = make_host(served_socket, experimental)

    state, error = host.wait_for_loader(5.0)

    assert state == "ready"
    assert error is None
    # The loader publishes "ready" before it stamps the last-embed time; join it so that stamp
    # cannot land after the backdate below.
    loader = host._thread
    assert loader is not None
    loader.join(timeout=5)
    assert served_status.exists()
    assert not configured_status.exists()

    host._last_embed = time.monotonic() - 100.0
    assert host.unload_if_idle(1.0)

    status = json.loads(served_status.read_text(encoding="utf-8"))
    assert status["state"] == "unloaded"
    assert not configured_status.exists()


def test_loader_state_machine_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """A load that reports unavailable lands in the terminal error state."""
    _install_fake_loader(
        monkeypatch, tmp_path, available=False, semantic_error="model load failed: boom"
    )

    host = make_host()
    state, error = host.wait_for_loader(5.0)
    assert state == "error"
    assert error == "model load failed: boom"
    # Error is terminal: a further loader kick does not re-arm.
    host.start_loading()
    assert host.loader_state()[0] == "error"


def test_reaper_unloads_after_short_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """The model-idle reaper unloads a ready model once inactive past the budget."""
    calls = _install_fake_loader(monkeypatch, tmp_path)

    host = make_host()
    host.wait_for_loader(5.0)
    assert host.loader_state()[0] == "ready"

    # A real reaper thread with a tiny idle budget should unload without any embed activity.
    host.model_idle_sec = 0.05
    stop = threading.Event()
    reaper = threading.Thread(target=housekeeping.watch_idle, args=(host, stop), daemon=True)
    reaper.start()
    try:
        deadline = time.monotonic() + 2.0
        while host.loader_state()[0] != "unloaded":
            assert time.monotonic() < deadline, "reaper did not unload the idle model"
            time.sleep(0.02)
    finally:
        stop.set()
        reaper.join(timeout=1.0)

    assert calls["unload"] == [True]
    assert host.loader_state()[0] == "unloaded"


def test_in_flight_encode_is_never_unloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """The reaper waits on _model_lock: an in-flight encode is never unloaded mid-call."""
    calls = _install_fake_loader(monkeypatch, tmp_path)

    host = make_host()
    host.wait_for_loader(5.0)
    assert host.loader_state()[0] == "ready"
    host._last_embed = time.monotonic() - 100.0  # idle exceeded

    unloaded_flag: list[bool] = []

    def attempt_unload() -> None:
        unloaded_flag.append(host.unload_if_idle(0.01))

    with host.model_lock:
        reaper = threading.Thread(target=attempt_unload, daemon=True)
        reaper.start()
        # While the encode holds the lock, the reaper cannot unload.
        time.sleep(0.2)
        assert calls["unload"] == []
        assert host.loader_state()[0] == "ready"

    reaper.join(timeout=1.0)
    assert unloaded_flag == [True]
    assert calls["unload"] == [True]
    assert host.loader_state()[0] == "unloaded"


def test_model_idle_sec_defaults_to_fifteen_minutes(
    make_host: MakeHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unset MODEL_IDLE_SEC frees VRAM after 15 min idle; an invalid value falls back to it."""
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", raising=False)
    assert make_host().model_idle_sec == 900.0
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "not-a-number")
    assert make_host().model_idle_sec == 900.0


def test_model_idle_sec_zero_never_unloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """Explicit idle 0 preserves the always-resident behavior for the process lifetime."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")
    assert make_host().model_idle_sec == 0.0

    calls = _install_fake_loader(monkeypatch, tmp_path)
    host = make_host()
    host.wait_for_loader(5.0)
    host._last_embed = time.monotonic() - 1000.0

    assert host.unload_if_idle(0.0) is False
    assert calls["unload"] == []
    assert host.loader_state()[0] == "ready"


def test_status_fields_present_at_each_state(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """status carries state/resident/device_policy/degraded_reason/device at every edge."""
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    host = make_host()
    monkeypatch.setattr(host, "start_loading", _noop_loader_start)
    monkeypatch.setattr(embed, "model_device", lambda: "cuda:0")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1")

    def status_for(state: str, error: str | None) -> dict[str, object]:
        monkeypatch.setattr(host, "loader_state", lambda: (state, error))
        response = requests.handle({"op": "status"}, host)
        result = response["result"]
        assert isinstance(result, dict)
        return cast("dict[str, object]", result)

    idle = status_for("idle", None)
    assert idle["state"] == "idle"
    assert idle["resident"] is False
    assert idle["device"] is None
    assert idle["device_policy"] == "auto"
    assert idle["degraded_reason"] is None
    assert "error" not in idle

    loading = status_for("loading", None)
    assert loading["state"] == "loading"
    assert loading["resident"] is False
    assert loading["device"] is None

    host._degraded_reason = "cuda load failed: oom; running on CPU"
    ready = status_for("ready", None)
    assert ready["state"] == "ready"
    assert ready["resident"] is True
    assert ready["available"] is True
    assert ready["device"] == "cuda:0"
    assert ready["device_policy"] == "auto"
    assert ready["degraded_reason"] == "cuda load failed: oom; running on CPU"

    unloaded = status_for("unloaded", None)
    assert unloaded["state"] == "unloaded"
    assert unloaded["resident"] is False
    assert unloaded["device"] is None
    assert unloaded["degraded_reason"] is None

    errored = status_for("error", "model load failed: boom")
    assert errored["state"] == "error"
    assert errored["resident"] is False
    assert errored["error"] == "model load failed: boom"


def test_status_snapshot_available_is_alias_of_resident(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """``available`` is a derived alias of ``resident`` at every state — do not drop the field.

    Guards against a future refactor silently dropping ``available`` (still read by embed.py and
    asserted across the status tests).
    """
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1")
    host = make_host()
    for state in ("idle", "loading", "ready", "unloaded", "error"):
        monkeypatch.setattr(host, "loader_state", lambda s=state: (s, None))
        snapshot = host.snapshot()
        assert "available" in snapshot
        assert snapshot["available"] == snapshot["resident"]
        assert snapshot["resident"] is (state == "ready")


def test_status_snapshot_stays_torch_free_off_cuda_resident_path(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """idle/loading/unloaded/error (and a non-cuda ready) snapshots never import torch."""
    import builtins

    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "model_device", lambda: "cpu")
    monkeypatch.setattr(embed, "model_revision", lambda: "rev-1")

    real_import = builtins.__import__

    def guarded_import(
        name: str,
        import_globals: Mapping[str, object] | None = None,
        import_locals: Mapping[str, object] | None = None,
        fromlist: Sequence[str] = (),
        level: int = 0,
    ) -> object:
        if name == "torch":
            raise AssertionError("status must not import torch off the CUDA-resident path")
        return real_import(name, import_globals, import_locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)

    host = make_host()
    for state in ("idle", "loading", "unloaded", "error"):
        monkeypatch.setattr(host, "loader_state", lambda s=state: (s, "boom"))
        host.snapshot()  # must not raise
    # A non-cuda ready model is also torch-free: the VRAM read is CUDA-only.
    monkeypatch.setattr(host, "loader_state", lambda: ("ready", None))
    ready = host.snapshot()
    assert "resident_vram_bytes" not in ready


def test_status_poll_across_idle_window_does_not_defeat_unload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """A tight ``status`` poll loop must not re-arm the loader or pin the model against unload.

    Pure ``status`` neither refreshes the model-idle clock nor re-arms the loader, so the reaper
    still unloads and a post-unload poll storm does not trigger a reload.
    """
    calls = _install_fake_loader(monkeypatch, tmp_path, available=True, device="cpu")

    host = make_host()
    state, _error = host.wait_for_loader(5.0)
    assert state == "ready"
    assert len(calls["load"]) == 1

    # Poll status hard while resident + idle-expired: it must not touch the model-idle clock.
    host._last_embed = time.monotonic() - 100.0
    for _ in range(50):
        requests.handle({"op": "status"}, host)
    assert host.unload_if_idle(1.0) is True
    assert host.loader_state()[0] == "unloaded"
    assert len(calls["unload"]) == 1

    # Poll status hard across the unloaded window: it must NOT re-arm a fresh load.
    for _ in range(50):
        result = requests.handle({"op": "status"}, host)["result"]
        assert isinstance(result, dict)
        assert result["state"] == "unloaded"
    assert len(calls["load"]) == 1

    # ...whereas an explicit ensure op re-arms the loader on demand.
    requests.handle({"op": "ensure"}, host)
    state, _error = host.wait_for_loader(5.0)
    assert state == "ready"
    assert len(calls["load"]) == 2


def test_model_idle_sec_ignores_unparseable_value(
    monkeypatch: pytest.MonkeyPatch, make_host: MakeHost
) -> None:
    """The settings layer skips an unparseable MODEL_IDLE_SEC, so the default applies."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "off")
    assert make_host().model_idle_sec == 900.0


def test_protocol_version_bumped_for_busy_reply_wire_change() -> None:
    """The busy-reply wire change (a client-visible envelope shape change) gets a clean cutover:
    a pre-bump client cannot parse a busy envelope, so the digest partition must keep it off a
    new daemon's socket rather than let the two rendezvous.
    """
    assert daemon_names.PROTOCOL_VERSION == "4"


def test_failed_idle_unload_is_logged_once_and_retried(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_host: MakeHost,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A model that cannot be freed still holds VRAM, so the log must say so."""
    from agent_practice_docs.semantic.embedding import embed

    _install_fake_loader(monkeypatch, tmp_path)
    host = make_host()
    assert host.wait_for_loader(2.0)[0] == "ready"
    host._last_embed = time.monotonic() - 100.0

    def failing_unload() -> None:
        raise RuntimeError("device lost")

    with monkeypatch.context() as patched:
        patched.setattr(embed, "unload", failing_unload)
        assert host.unload_if_idle(1.0) is False
        assert host.unload_if_idle(1.0) is False
    assert host.loader_state()[0] == "ready"
    assert [r.message for r in caplog.records if "could not unload" in r.message] == [
        "embed daemon: could not unload the idle model; retrying"
    ]

    assert host.unload_if_idle(1.0) is True
