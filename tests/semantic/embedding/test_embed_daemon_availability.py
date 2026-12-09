"""Embed availability through the daemon: loading waits, busy replies, budgets and fallback."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import pytest

from tests.semantic.embedding.embed_support import _enter_daemon_mode

pytestmark = pytest.mark.usefixtures("legacy_embed_tests_use_inproc")


def test_availability_waits_for_loading_daemon_then_reports_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC", "5")

    states: list[dict[str, object]] = [
        {"state": "loading", "available": False},
        {"state": "loading", "available": False},
        {"state": "ready", "available": True, "model_revision": "rev-x", "device": "cuda:0"},
    ]
    calls: list[str] = []

    def fake_request(op: str, _payload: dict[str, object]) -> object:
        calls.append(op)
        return states[min(len(calls) - 1, len(states) - 1)]

    monkeypatch.setattr(control, "request", fake_request)
    monkeypatch.setattr(m, "_DAEMON_POLL_INTERVAL_SEC", 0.01, raising=False)

    assert m.is_available(load=True) is True
    assert m.model_revision() == "rev-x"
    assert m.model_device() == "cuda:0"
    assert m.last_semantic_error() is None
    assert len(calls) >= 3  # polled through the loading states
    assert calls[0] == "ensure"  # the loader is armed before the first status poll


def test_availability_cold_idle_daemon_loads_via_ensure_then_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cold/idle daemon (pure `status`) must be kicked by `ensure`, then poll to ready.

    Mirrors the real Task-4a daemon: `status` never loads, so a cold daemon reports `idle`
    until an `ensure` arms the loader; subsequent `status` polls then report loading -> ready.
    Without the ensure kick this cold daemon would sit at `idle` forever and fall to lexical.
    """
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC", "5")
    monkeypatch.setattr(m, "_DAEMON_POLL_INTERVAL_SEC", 0.01, raising=False)

    calls: list[str] = []
    kicked = {"value": False}
    after_kick = iter(
        [
            {"state": "loading", "available": False},
            {"state": "loading", "available": False},
            {
                "state": "ready",
                "available": True,
                "model_revision": "rev-cold",
                "device": "cuda:0",
            },
        ]
    )
    ready = {
        "state": "ready",
        "available": True,
        "model_revision": "rev-cold",
        "device": "cuda:0",
    }

    def fake_request(op: str, _payload: dict[str, object]) -> object:
        calls.append(op)
        if op == "ensure":
            kicked["value"] = True  # arm the loader (non-blocking)
            return {"state": "loading", "available": False}
        # `status` is a pure read: a cold daemon is `idle` until the loader was armed.
        if not kicked["value"]:
            return {"state": "idle", "available": False}
        return next(after_kick, ready)

    monkeypatch.setattr(control, "request", fake_request)

    assert m.is_available(load=True) is True
    assert m.model_revision() == "rev-cold"
    assert m.model_device() == "cuda:0"
    assert m.last_semantic_error() is None
    assert calls[0] == "ensure"  # ensure kicks the load first
    assert "status" in calls[1:]  # then the pure status poll drives to ready


def test_availability_busy_daemon_is_not_collapsed_to_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import client, control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC", "5")
    monkeypatch.setattr(m, "_DAEMON_POLL_INTERVAL_SEC", 0.01, raising=False)

    calls: list[str] = []

    def fake_request(op: str, _payload: dict[str, object]) -> object:
        calls.append(op)
        if len(calls) < 3:
            raise client.DaemonBusyError("daemon busy loading model")
        return {"state": "ready", "available": True, "model_revision": "rev-busy"}

    monkeypatch.setattr(control, "request", fake_request)

    assert m.is_available(load=True) is True
    assert m.model_revision() == "rev-busy"
    assert len(calls) >= 3


def test_availability_captures_last_semantic_error_on_error_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _enter_daemon_mode(monkeypatch)

    def fake_request(_op: str, _payload: dict[str, object]) -> object:
        return {
            "state": "error",
            "available": False,
            "error": "model load failed: missing weights",
        }

    monkeypatch.setattr(control, "request", fake_request)

    assert m.is_available(load=True) is False
    assert m.last_semantic_error() == "model load failed: missing weights"


def test_availability_still_loading_after_budget_reports_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC", "0")
    monkeypatch.setattr(m, "_DAEMON_POLL_INTERVAL_SEC", 0.01, raising=False)

    def fake_request(_op: str, _payload: dict[str, object]) -> object:
        return {"state": "loading", "available": False}

    monkeypatch.setattr(control, "request", fake_request)

    assert m.is_available(load=True) is False


def test_embed_load_timeout_default_is_300_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The availability/model-load wait budget defaults to 300s (env override honored)."""
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC", raising=False)
    assert m._EMBED_LOAD_TIMEOUT_DEFAULT_SEC == 300.0
    assert m._embed_load_timeout_sec() == 300.0
    # An explicit override is still honored (raise it for cold CI where the first
    # model download must complete within a single invocation).
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC", "12.5")
    assert m._embed_load_timeout_sec() == 12.5


def test_budget_bounds_one_client_then_self_heals_on_reprobe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The availability budget bounds ONE client's wait, not the daemon's load.

    A cold first load that exceeds the budget reports unavailable for that client
    WITHOUT raising and WITHOUT killing the daemon — the loader keeps going, so the
    next invocation re-probes and finds the model ready (self-heal). This is why the
    default budget can be shorter than a cold download yet remain safe.
    """
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setattr(m, "_DAEMON_POLL_INTERVAL_SEC", 0.01, raising=False)

    # The daemon keeps reporting "loading" for the whole (zero-budget) first probe,
    # then becomes "ready" before the second probe.
    state_box: list[dict[str, object]] = [{"state": "loading", "available": False}]

    def fake_request(_op: str, _payload: dict[str, object]) -> object:
        return state_box[0]

    monkeypatch.setattr(control, "request", fake_request)

    # First client: budget exhausted while still loading -> unavailable, no raise.
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC", "0")
    assert m.is_available(load=True) is False
    assert m.last_semantic_error() == "semantic model still loading"

    # The daemon's background loader has since finished; a re-probe self-heals.
    state_box[0] = {"state": "ready", "available": True, "model_revision": "rev-warm"}
    assert m.is_available(load=True) is True
    assert m.model_revision() == "rev-warm"
    assert m.last_semantic_error() is None


def test_inproc_fallback_flips_mode_when_daemon_unstartable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import client, control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", "inproc")

    def unstartable(_op: str, _payload: dict[str, object]) -> object:
        raise client.DaemonUnavailableError("daemon could not be started")

    monkeypatch.setattr(control, "request", unstartable)

    def fake_inproc_load() -> bool:
        m._set_available(True)
        m._set_model_revision("inproc-rev")
        return True

    monkeypatch.setattr(m, "_load", fake_inproc_load)

    assert m.is_available(load=True) is True
    assert m._semantic_mode() == "inproc"  # process-wide mode flipped
    assert m.model_revision() == "inproc-rev"


def test_no_fallback_without_flag_reports_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import client, control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", raising=False)

    def unstartable(_op: str, _payload: dict[str, object]) -> object:
        raise client.DaemonUnavailableError("daemon could not be started")

    monkeypatch.setattr(control, "request", unstartable)

    def fail_load() -> bool:
        raise AssertionError("must not load inproc when fallback is not requested")

    monkeypatch.setattr(m, "_load", fail_load)

    assert m.is_available(load=True) is False
    assert m._semantic_mode() == "daemon"  # mode NOT flipped


def test_forced_daemon_mode_does_not_fall_back_even_with_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import client, control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", "inproc")
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)
    monkeypatch.setattr(m, "_inproc_fallback_active", False)

    def unstartable(_op: str, _payload: dict[str, object]) -> object:
        raise client.DaemonUnavailableError("daemon could not be started")

    monkeypatch.setattr(control, "request", unstartable)

    def fail_load() -> bool:
        raise AssertionError("forced daemon mode must not fall back to inproc")

    monkeypatch.setattr(m, "_load", fail_load)

    with pytest.raises(m.SemanticDaemonError):
        m.is_available(load=True)


def test_busy_exhaustion_surfaces_the_daemons_wait_rather_than_a_generic_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A daemon that stayed busy for the whole budget must say so.

    ``DaemonBusyError`` now carries how long the client waited and how many busy replies it
    saw. That detail is the difference between "the daemon is saturated" and "the daemon is
    broken", so it has to reach the recorded serving fallback intact.
    """
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import client, control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    m.record_serving_fallback(None)

    def busy_request(_op: str, _payload: dict[str, object]) -> object:
        raise client.DaemonBusyError(
            "embedding daemon is busy: 600.0s elapsed across 12 busy responses"
        )

    monkeypatch.setattr(control, "request", busy_request)

    assert m.embed_query("hello") is None
    recorded = m.last_serving_fallback()
    assert recorded is not None
    assert "12 busy responses" in recorded
    assert "600.0s elapsed" in recorded


def test_forced_daemon_mode_still_raises_when_the_daemon_stays_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forced daemon mode must fail loudly, so an index build writes nothing on a busy daemon."""
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import client, control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")

    def busy_batch(_texts: object) -> object:
        raise client.DaemonBusyError("embedding daemon is busy: 600.0s elapsed")

    monkeypatch.setattr(control, "request_document_embeddings", busy_batch)

    with pytest.raises(m.SemanticDaemonError, match=r"600\.0s elapsed"):
        m.embed_documents(["one", "two"])


def test_daemon_error_text_survives_into_the_recorded_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-busy daemon error keeps the daemon's own words, not a generic substitute."""
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    m.record_serving_fallback(None)

    def failing_request(_op: str, _payload: dict[str, object]) -> object:
        raise RuntimeError("model download failed")

    monkeypatch.setattr(control, "request", failing_request)

    assert m.embed_query("hello") is None
    recorded = m.last_serving_fallback()
    assert recorded is not None
    assert "model download failed" in recorded
