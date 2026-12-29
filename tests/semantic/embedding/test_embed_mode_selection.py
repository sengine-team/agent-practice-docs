"""Embed mode selection: search configuration, daemon-mode errors and daemon result validation."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import pytest

from agent_practice_docs.semantic import daemon_connect
from agent_practice_docs.semantic.daemon_client import startup
from agent_practice_docs.semantic.embedding import model_loading
from tests.semantic.embedding.embed_support import _enter_daemon_mode, _forbid_inproc_load

pytestmark = pytest.mark.usefixtures("legacy_embed_tests_use_inproc")


def _clear_semantic_configuration(monkeypatch: pytest.MonkeyPatch) -> None:

    # semantic_connect_only also reports an install without the semantic extra; pin it.
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    for name in (
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC",
        "AGENT_PRACTICE_DOCS_SEMANTIC_MODE",
        "AGENT_PRACTICE_DOCS_EMBED_DAEMON",
        "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY",
        "AGENT_PRACTICE_DOCS_EMBED_DEVICE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_semantic_search_configuration_defaults_to_hybrid_auto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _clear_semantic_configuration(monkeypatch)

    assert m.semantic_search_configuration() == {
        "semantic_search_configured": True,
        "semantic_search_backend": "hybrid",
        "semantic_mode": "auto",
        "semantic_connect_only": False,
        "semantic_device_policy": "auto",
        "semantic_settings_source": None,
        "semantic_overrides": [],
        "semantic_settings_error": None,
    }


@pytest.mark.parametrize(
    ("environment", "expected_mode", "expected_backend"),
    [
        (
            {
                "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
                "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
            },
            "disabled",
            "lexical",
        ),
        ({"AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "disabled"}, "disabled", "lexical"),
        ({"AGENT_PRACTICE_DOCS_SEMANTIC_MODE": " DAEMON "}, "daemon", "hybrid"),
        ({"AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "INPROC"}, "inproc", "hybrid"),
        ({"AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "invalid"}, "auto", "hybrid"),
        ({"AGENT_PRACTICE_DOCS_EMBED_DAEMON": "1"}, "inproc", "hybrid"),
        (
            {"AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "auto", "AGENT_PRACTICE_DOCS_EMBED_DAEMON": "1"},
            "inproc",
            "hybrid",
        ),
        (
            {
                "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "invalid",
                "AGENT_PRACTICE_DOCS_EMBED_DAEMON": "1",
            },
            "inproc",
            "hybrid",
        ),
    ],
)
def test_semantic_search_configuration_mode_precedence(
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected_mode: str,
    expected_backend: str,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _clear_semantic_configuration(monkeypatch)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    result = m.semantic_search_configuration()

    assert result["semantic_mode"] == expected_mode
    assert result["semantic_search_backend"] == expected_backend
    assert result["semantic_search_configured"] is (expected_backend == "hybrid")


@pytest.mark.parametrize(
    ("raw_policy", "expected_policy"),
    [("AUTO", "auto"), ("CUDA", "cuda"), ("cpu", "cpu"), ("invalid", "auto")],
)
def test_semantic_search_configuration_reports_connect_only_and_device_policy(
    monkeypatch: pytest.MonkeyPatch,
    raw_policy: str,
    expected_policy: str,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _clear_semantic_configuration(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "inproc")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", raw_policy)

    result = m.semantic_search_configuration()

    assert result["semantic_search_configured"] is True
    assert result["semantic_search_backend"] == "hybrid"
    assert result["semantic_connect_only"] is True
    assert result["semantic_device_policy"] == expected_policy


def test_semantic_search_configuration_ignores_runtime_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _clear_semantic_configuration(monkeypatch)
    monkeypatch.setattr(m._STATE, "fell_back_in_process", True)

    def forbidden_ipc_probe() -> bool:
        raise AssertionError("configuration must not inspect daemon IPC")

    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", forbidden_ipc_probe)

    assert m.semantic_search_configuration()["semantic_mode"] == "auto"

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    assert m.semantic_search_configuration()["semantic_mode"] == "daemon"


def test_default_mode_degrades_when_daemon_ipc_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shared mode never loads in-process on its own; it reports why it is unavailable."""
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: False, raising=False)
    monkeypatch.setattr(m, "_STATE", model_loading.EmbedState())
    _forbid_inproc_load(monkeypatch)

    assert m._semantic_mode() == "disabled"
    assert m.is_available(load=True) is False
    assert "platform" in (m.last_error() or "")


def test_default_mode_degrades_without_peer_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic import daemon_connect

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.delattr(daemon_connect.socket, "SO_PEERCRED", raising=False)
    monkeypatch.setattr(m, "_STATE", model_loading.EmbedState())
    _forbid_inproc_load(monkeypatch)

    assert daemon_connect.daemon_ipc_supported() is False
    assert m._semantic_mode() == "disabled"
    assert m.is_available(load=True) is False


def test_explicit_daemon_mode_errors_when_daemon_ipc_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: False, raising=False)

    with pytest.raises(RuntimeError, match="daemon IPC"):
        m._semantic_mode()


def test_explicit_daemon_mode_raises_when_request_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)

    def fail_request(_op: str, _payload: dict[str, object]) -> object:
        raise OSError("daemon unavailable")

    monkeypatch.setattr(control, "request", fail_request)

    with pytest.raises(RuntimeError, match="semantic daemon request failed"):
        m.embed_query("hello")


def test_explicit_daemon_mode_raises_when_request_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)

    def unavailable_request(_op: str, _payload: dict[str, object]) -> object | None:
        return None

    monkeypatch.setattr(control, "request", unavailable_request)

    with pytest.raises(RuntimeError, match="semantic daemon request returned no result"):
        m.embed_query("hello")


def test_explicit_daemon_mode_raises_when_status_missing_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)

    def malformed_status(_op: str, _payload: dict[str, object]) -> object:
        return {}

    monkeypatch.setattr(control, "request", malformed_status)

    with pytest.raises(RuntimeError, match="semantic daemon request returned no result"):
        m.is_available(load=True)


def test_daemon_mode_forced_respects_disable_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")

    assert hasattr(m, "daemon_mode_forced")
    assert m.daemon_mode_forced() is False
    assert m._semantic_mode() == "disabled"


def test_embed_documents_empty_list_does_not_call_daemon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)

    def fail_request(_op: str, _payload: dict[str, object]) -> object:
        pytest.fail("embed_documents([]) must not call the daemon")

    monkeypatch.setattr(control, "request", fail_request)

    assert m.embed_documents([]) == []


def test_daemon_embed_documents_uses_batched_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")

    def fail_single_request(_op: str, _payload: dict[str, object]) -> object:
        pytest.fail("single-frame request must not be used")

    def batched_request(texts: list[str]) -> list[object]:
        return [[float(index + 1)] * m.DIM for index, _text in enumerate(texts)]

    monkeypatch.setattr(control, "request", fail_single_request)
    monkeypatch.setattr(control, "request_document_embeddings", batched_request)

    result = m.embed_documents(["first", "second"])

    assert result is not None
    assert [vector[0] for vector in result] == [1.0, 2.0]


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(None, id="none"),
        pytest.param([], id="empty"),
        pytest.param([0.1, 0.2], id="wrong-dimension"),
        pytest.param(["not-a-number"] * 1024, id="malformed-item-type"),
    ],
)
def test_forced_daemon_embed_query_rejects_invalid_results(
    monkeypatch: pytest.MonkeyPatch,
    result: object,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)

    def invalid_request(_op: str, _payload: dict[str, object]) -> object:
        return result

    monkeypatch.setattr(control, "request", invalid_request)

    with pytest.raises(m.SemanticDaemonError):
        m.embed_query("hello")


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(None, id="none"),
        pytest.param([], id="empty"),
        pytest.param([[0.1] * 1024], id="wrong-count"),
        pytest.param([[0.1] * 1024, [0.2]], id="wrong-dimension"),
        pytest.param([[0.1] * 1024, ["bad"] * 1024], id="malformed-item-type"),
    ],
)
def test_forced_daemon_embed_documents_rejects_invalid_results(
    monkeypatch: pytest.MonkeyPatch,
    result: object,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)

    def invalid_request(_texts: list[str]) -> object:
        return result

    monkeypatch.setattr(control, "request_document_embeddings", invalid_request)

    with pytest.raises(m.SemanticDaemonError):
        m.embed_documents(["hello", "world"])


@pytest.mark.parametrize("forced", [False, True], ids=["automatic", "forced"])
def test_daemon_embed_documents_reports_individually_oversized_text(
    monkeypatch: pytest.MonkeyPatch,
    forced: bool,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import client, control

    _enter_daemon_mode(monkeypatch)
    m.record_serving_fallback(None)
    if forced:
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")

    detail = "embedding daemon document at index 0 needs 123 bytes; maximum request is 122 bytes"

    def individually_oversized(_texts: list[str]) -> list[object]:
        raise client.DaemonRequestTooLargeError(detail)

    monkeypatch.setattr(control, "request_document_embeddings", individually_oversized)
    message = f"semantic daemon request failed during document embedding: {detail}"

    if forced:
        with pytest.raises(m.SemanticDaemonError) as error:
            m.embed_documents(["x" * 123])
        assert str(error.value) == message
        return

    assert m.embed_documents(["x" * 123]) is None
    assert m.last_serving_fallback() == message


def test_default_daemon_result_validation_propagates_unexpected_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    class BrokenToList:
        def tolist(self) -> object:
            raise AssertionError("unexpected validator regression")

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)

    def broken_request(_op: str, _payload: dict[str, object]) -> object:
        return BrokenToList()

    monkeypatch.setattr(control, "request", broken_request)

    with pytest.raises(AssertionError, match="unexpected validator regression"):
        m.embed_query("hello")
