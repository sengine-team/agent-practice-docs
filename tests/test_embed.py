"""Tests for embed.py.

IMPORTANT: these tests require the [semantic] extra to be installed.
They will be skipped when semantic embeddings are unavailable.
"""

from __future__ import annotations

# pyright: reportPrivateUsage=false, reportUnusedFunction=false
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT_SRC = Path(__file__).resolve().parents[1] / "src"
HF_CACHE_ENV = (
    "AGENT_PRACTICE_DOCS_MODEL_CACHE",
    "AGENT_PRACTICE_DOCS_SHARED_AI_CACHE",
    "HF_HOME",
    "HF_HUB_CACHE",
    "SENTENCE_TRANSFORMERS_HOME",
    "TRANSFORMERS_CACHE",
)


def _semantic_available() -> bool:
    old_mode = os.environ.get("AGENT_PRACTICE_DOCS_SEMANTIC_MODE")
    os.environ["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = "inproc"
    import agent_practice_docs.semantic.embedding.embed as m

    try:
        return m.is_available(load=True)
    finally:
        if old_mode is None:
            os.environ.pop("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", None)
        else:
            os.environ["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = old_mode


@pytest.fixture(autouse=True)
def _legacy_embed_tests_use_inproc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "inproc")


def test_embed_available_flag() -> None:
    """Embedding availability must be a bool; True when semantic extra is installed."""
    import agent_practice_docs.semantic.embedding.embed as m

    assert isinstance(m.is_available(), bool)


def test_required_semantic_available_when_requested() -> None:
    if os.environ.get("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC") != "1":
        pytest.skip("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC is not set")

    import agent_practice_docs.semantic.embedding.embed as m

    assert m.is_available(load=True)
    assert m.embed_query("semantic smoke") is not None


def test_semantic_load_unload_reload_cycle() -> None:
    """Real hardware: load -> unload (frees the device) -> reload serves valid vectors again.

    This is the only coverage of the actual torch/CUDA residency cycle behind
    AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC; the daemon-side reaper tests all stub embed.
    """
    if os.environ.get("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC") != "1":
        pytest.skip("AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC is not set")

    import agent_practice_docs.semantic.embedding.embed as m

    assert m.ensure_loaded() is True
    first = m.embed_query("reload cycle")
    assert first is not None and len(first) == m.DIM
    device_before = m.model_device()
    assert device_before is not None

    # Unload frees the device allocator and drops the resident model.
    m.unload()
    assert m.current_model() is None
    assert m.is_available() is False

    # The next use transparently reloads; vectors stay valid, same shape and device, and
    # the same input yields the same embedding across a real unload/reload.
    assert m.ensure_loaded() is True
    second = m.embed_query("reload cycle")
    assert second is not None and len(second) == m.DIM
    assert m.model_device() == device_before
    assert second == pytest.approx(first, abs=1e-2)


def test_public_legacy_embed_flags_are_readable() -> None:
    code = "from agent_practice_docs.semantic.embedding.embed import EMBED_AVAILABLE, MODEL_REVISION; print(type(EMBED_AVAILABLE).__name__, type(MODEL_REVISION).__name__)"
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.strip() == "bool str"


def _clear_semantic_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    # semantic_connect_only also reports an install without the semantic extra; pin it.
    monkeypatch.setattr(control, "semantic_extra_installed", lambda: True)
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
    monkeypatch.setattr(m, "_inproc_fallback_active", True)

    def forbidden_ipc_probe() -> bool:
        raise AssertionError("configuration must not inspect daemon IPC")

    monkeypatch.setattr(m, "_daemon_ipc_supported", forbidden_ipc_probe)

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
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: False, raising=False)
    monkeypatch.setattr(m, "_inproc_fallback_active", False)
    monkeypatch.setattr(m, "_STATE", m._EmbedState())
    _forbid_inproc_load(monkeypatch)

    assert m._semantic_mode() == "disabled"
    assert m.is_available(load=True) is False
    assert "platform" in (m.last_semantic_error() or "")


def test_default_mode_degrades_without_peer_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic import daemon_files

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.delattr(daemon_files.socket, "SO_PEERCRED", raising=False)
    monkeypatch.setattr(m, "_inproc_fallback_active", False)
    monkeypatch.setattr(m, "_STATE", m._EmbedState())
    _forbid_inproc_load(monkeypatch)

    assert m._daemon_ipc_supported() is False
    assert m._semantic_mode() == "disabled"
    assert m.is_available(load=True) is False


def test_explicit_daemon_mode_errors_when_daemon_ipc_is_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: False, raising=False)

    with pytest.raises(RuntimeError, match="daemon IPC"):
        m._semantic_mode()


def test_explicit_daemon_mode_raises_when_request_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)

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
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)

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
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)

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
    assert m._daemon_mode_explicitly_forced() is False
    assert m._semantic_mode() == "disabled"


def test_embed_documents_empty_list_does_not_call_daemon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)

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
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)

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
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)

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
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)

    def broken_request(_op: str, _payload: dict[str, object]) -> object:
        return BrokenToList()

    monkeypatch.setattr(control, "request", broken_request)

    with pytest.raises(AssertionError, match="unexpected validator regression"):
        m.embed_query("hello")


def test_disable_semantic_env_disables_embeddings_before_optional_imports(tmp_path: Path) -> None:
    (tmp_path / "torch.py").write_text("raise RuntimeError('torch should not import')\n")
    (tmp_path / "sentence_transformers.py").write_text(
        "raise RuntimeError('sentence_transformers should not import')\n"
    )
    code = "import agent_practice_docs.semantic.embedding.embed as m; print(m.is_available(), m.embed_query('x'))"
    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
        "PYTHONPATH": f"{tmp_path}:{ROOT_SRC}",
    }

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.strip() == "False None"


def test_broken_optional_semantic_stack_disables_embeddings(tmp_path: Path) -> None:
    (tmp_path / "torch.py").write_text("# fake torch without cuda\n", encoding="utf-8")
    code = "import agent_practice_docs.semantic.embedding.embed as m; print(m.is_available(), m.embed_query('x'))"
    env = {"PYTHONPATH": f"{tmp_path}:{ROOT_SRC}", "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "inproc"}

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.strip() == "False None"


def test_bad_sentence_transformer_model_disables_embeddings(tmp_path: Path) -> None:
    (tmp_path / "torch.py").write_text(
        textwrap.dedent(
            """
            class cuda:
                @staticmethod
                def is_available():
                    return False

                @staticmethod
                def empty_cache():
                    pass
            """
        ),
        encoding="utf-8",
    )
    package = tmp_path / "sentence_transformers"
    package.mkdir()
    (package / "__init__.py").write_text(
        textwrap.dedent(
            """
            class Tok:
                name_or_path = "x"

            class BadModel:
                tokenizer = Tok()
                device = "cpu"
                encode = 123

            def SentenceTransformer(*args, **kwargs):
                return BadModel()
            """
        ),
        encoding="utf-8",
    )
    code = "import agent_practice_docs.semantic.embedding.embed as m; print(m.is_available(), m.embed_query('x'))"
    env = {"PYTHONPATH": f"{tmp_path}:{ROOT_SRC}", "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "inproc"}

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.strip() == "False None"


def _fake_semantic_modules(tmp_path: Path) -> None:
    (tmp_path / "torch.py").write_text(
        textwrap.dedent(
            """
            class cuda:
                @staticmethod
                def is_available():
                    return False

                @staticmethod
                def empty_cache():
                    pass
            """
        ),
        encoding="utf-8",
    )
    package = tmp_path / "sentence_transformers"
    package.mkdir()
    (package / "__init__.py").write_text(
        textwrap.dedent(
            """
            last_kwargs = {}

            class Tok:
                name_or_path = "models--BAAI--bge-m3/snapshots/5617a9f61b028005a4858fdac845db406aefb181"

            class Model:
                tokenizer = Tok()
                device = "cpu"

                def encode(self, texts, **kwargs):
                    return [[0.0] * 1024 for _ in texts]

            def SentenceTransformer(*args, **kwargs):
                global last_kwargs
                last_kwargs = kwargs
                return Model()
            """
        ),
        encoding="utf-8",
    )


def _cache_test_env(tmp_path: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in HF_CACHE_ENV}
    env["PYTHONPATH"] = f"{tmp_path}:{ROOT_SRC}"
    return env


def test_huggingface_default_cache_is_used_when_no_cache_env_is_set(tmp_path: Path) -> None:
    _fake_semantic_modules(tmp_path)
    env = _cache_test_env(tmp_path)
    code = textwrap.dedent(
        """
        import json
        import os
        import sentence_transformers
        import agent_practice_docs.semantic.embedding.embed

        print(json.dumps({
            "cache_folder": sentence_transformers.last_kwargs.get("cache_folder"),
            "hf_home_set": "HF_HOME" in os.environ,
            "hf_hub_cache_set": "HF_HUB_CACHE" in os.environ,
            "st_home_set": "SENTENCE_TRANSFORMERS_HOME" in os.environ,
            "transformers_cache_set": "TRANSFORMERS_CACHE" in os.environ,
        }, sort_keys=True))
        """
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    import json

    payload = json.loads(result.stdout)
    assert payload == {
        "cache_folder": None,
        "hf_home_set": False,
        "hf_hub_cache_set": False,
        "st_home_set": False,
        "transformers_cache_set": False,
    }


def test_shared_ai_cache_env_uses_container_cache_layout(tmp_path: Path) -> None:
    _fake_semantic_modules(tmp_path)
    shared_cache = tmp_path / "shared-ai"
    shared_cache.mkdir()
    env = _cache_test_env(tmp_path)
    env["AGENT_PRACTICE_DOCS_SHARED_AI_CACHE"] = str(shared_cache)
    code = textwrap.dedent(
        """
        import json
        import os
        import sentence_transformers
        import agent_practice_docs.semantic.embedding.embed

        agent_practice_docs.semantic.embedding.embed.is_available(load=True)
        print(json.dumps({
            "available": agent_practice_docs.semantic.embedding.embed.is_available(),
            "cache_folder": sentence_transformers.last_kwargs["cache_folder"],
            "hf_home": os.environ["HF_HOME"],
            "hf_hub_cache": os.environ["HF_HUB_CACHE"],
            "st_home": os.environ["SENTENCE_TRANSFORMERS_HOME"],
            "transformers_cache": os.environ["TRANSFORMERS_CACHE"],
        }, sort_keys=True))
        """
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    import json

    payload = json.loads(result.stdout)
    expected = shared_cache / "huggingface" / "hub"
    assert payload == {
        "available": True,
        "cache_folder": str(expected),
        "hf_home": str(shared_cache / "huggingface"),
        "hf_hub_cache": str(expected),
        "st_home": str(expected),
        "transformers_cache": str(expected),
    }


def test_explicit_model_cache_overrides_shared_cache(tmp_path: Path) -> None:
    _fake_semantic_modules(tmp_path)
    shared_cache = tmp_path / "shared-ai"
    shared_cache.mkdir()
    model_cache = tmp_path / "custom-model-cache"
    env = _cache_test_env(tmp_path)
    env["AGENT_PRACTICE_DOCS_SHARED_AI_CACHE"] = str(shared_cache)
    env["AGENT_PRACTICE_DOCS_MODEL_CACHE"] = str(model_cache)
    code = textwrap.dedent(
        """
        import json
        import os
        import sentence_transformers
        import agent_practice_docs.semantic.embedding.embed

        agent_practice_docs.semantic.embedding.embed.is_available(load=True)
        print(json.dumps({
            "cache_folder": sentence_transformers.last_kwargs["cache_folder"],
            "hf_hub_cache": os.environ["HF_HUB_CACHE"],
            "st_home": os.environ["SENTENCE_TRANSFORMERS_HOME"],
        }, sort_keys=True))
        """
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    import json

    payload = json.loads(result.stdout)
    assert payload == {
        "cache_folder": str(model_cache),
        "hf_hub_cache": str(model_cache),
        "st_home": str(model_cache),
    }


def test_legacy_transformers_cache_is_respected_when_no_hf_home(tmp_path: Path) -> None:
    _fake_semantic_modules(tmp_path)
    shared_cache = tmp_path / "shared-ai"
    shared_cache.mkdir()
    transformers_cache = tmp_path / "legacy-transformers-cache"
    env = _cache_test_env(tmp_path)
    env["AGENT_PRACTICE_DOCS_SHARED_AI_CACHE"] = str(shared_cache)
    env["TRANSFORMERS_CACHE"] = str(transformers_cache)
    code = textwrap.dedent(
        """
        import json
        import sentence_transformers
        import agent_practice_docs.semantic.embedding.embed

        agent_practice_docs.semantic.embedding.embed.is_available(load=True)
        print(json.dumps({
            "cache_folder": sentence_transformers.last_kwargs["cache_folder"],
        }, sort_keys=True))
        """
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    import json

    payload = json.loads(result.stdout)
    assert payload == {"cache_folder": str(transformers_cache)}


@pytest.mark.skipif(
    not _semantic_available(),
    reason="semantic extra not installed",
)
def test_embed_documents_returns_1024_dim() -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    vecs = m.embed_documents(["The quick brown fox", "staleness and freshness"])
    assert vecs is not None
    assert len(vecs) == 2
    for v in vecs:
        assert len(v) == 1024, f"Expected 1024 dims, got {len(v)}"


@pytest.mark.skipif(
    not _semantic_available(),
    reason="semantic extra not installed",
)
def test_embed_query_returns_1024_dim() -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    vec = m.embed_query("document freshness and staleness")
    assert vec is not None
    assert len(vec) == 1024


@pytest.mark.skipif(
    not _semantic_available(),
    reason="semantic extra not installed",
)
def test_cuda_is_used_when_available() -> None:
    """Assert the model is on CUDA (the box has an RTX 3070 Ti)."""
    import agent_practice_docs.semantic.embedding.embed as m

    device_str = m.model_device()
    if device_str is None or "cuda" not in device_str:
        pytest.skip("CUDA not available on this machine")
    assert m.is_available(load=True)
    assert "cuda" in device_str, f"Model should be on CUDA, got: {device_str}"


@pytest.mark.skipif(
    not _semantic_available(),
    reason="semantic extra not installed",
)
def test_model_revision_is_recorded() -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    assert m.model_revision() != ""
    assert m.MODEL_ID == "BAAI/bge-m3"
    assert m.DIM == 1024


def test_embed_returns_none_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forcing availability off must make functions return None."""
    import agent_practice_docs.semantic.embedding.embed as m

    def unavailable(*, load: bool = False) -> bool:
        return False

    monkeypatch.setattr(m, "is_available", unavailable)
    assert m.embed_documents(["test"]) is None
    assert m.embed_query("test") is None


@pytest.mark.skipif(
    not _semantic_available(),
    reason="semantic extra not installed",
)
def test_embeddings_are_normalized() -> None:
    """bge-m3 with normalize_embeddings=True; each vec should have unit norm."""
    import math

    import agent_practice_docs.semantic.embedding.embed as m

    vecs = m.embed_documents(["hello world"])
    assert vecs is not None
    v = vecs[0]
    norm = math.sqrt(sum(x * x for x in v))
    assert abs(norm - 1.0) < 1e-3, f"Expected unit norm, got {norm}"


@pytest.mark.skipif(
    not _semantic_available(),
    reason="semantic extra not installed",
)
def test_encode_batches_large_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """Large inputs must call the model encode method more than once."""
    import agent_practice_docs.semantic.embedding.embed as m

    model = m.current_model()
    assert model is not None

    original_encode = model.encode
    call_count = 0
    all_batch_sizes: list[int] = []

    def spy_encode(
        texts: list[str],
        *,
        normalize_embeddings: bool,
        batch_size: int,
        show_progress_bar: bool,
        device: str | None = None,
    ) -> object:
        nonlocal call_count
        call_count += 1
        all_batch_sizes.append(len(texts))
        return original_encode(
            texts,
            normalize_embeddings=normalize_embeddings,
            batch_size=batch_size,
            show_progress_bar=show_progress_bar,
            device=device,
        )

    monkeypatch.setattr(model, "encode", spy_encode)

    # Create 50 texts each ~200 words (~260 tokens each) -> total ~13000 tokens >> _TOKEN_BUDGET=4096
    texts = [f"word{j} " * 200 for j in range(50)]
    result = m.embed_documents(texts)
    assert result is not None

    # Must have called encode more than once (batched)
    assert call_count > 1, f"Expected >1 encode calls for large input, got {call_count}"
    # Must return same count as input
    assert len(result) == 50, f"Expected 50 results, got {len(result)}"
    # Every result must be a list of 1024 floats
    for i, v in enumerate(result):
        assert len(v) == 1024, f"result[{i}] has wrong dim: {len(v)}"


def _enter_daemon_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", raising=False)
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)
    monkeypatch.setattr(m, "_inproc_fallback_active", False)
    monkeypatch.setattr(m, "_load_attempted", False)
    monkeypatch.setattr(m, "_STATE", m._EmbedState())
    m._set_available(False)
    m._set_model_revision("unknown")
    m._set_last_semantic_error(None)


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


# --- Device policy, CPU fallback, and unload() (in-process loader) -------------------


class _FakeTok:
    name_or_path = "models--BAAI--bge-m3/snapshots/" + "0" * 40


class _FakeModel:
    def __init__(self, device: str) -> None:
        self.tokenizer = _FakeTok()
        self.device = device

    def encode(self, texts: list[str], **_kwargs: object) -> object:
        return [[0.0] * 1024 for _ in texts]


class _FakeCuda:
    def __init__(self, available: bool) -> None:
        self._available = available
        self.empty_cache_calls = 0

    def is_available(self) -> bool:
        return self._available

    def empty_cache(self) -> None:
        self.empty_cache_calls += 1


class _FakeTorch:
    def __init__(self, available: bool) -> None:
        self.cuda = _FakeCuda(available)


@pytest.mark.parametrize(("device", "dtype"), [("cpu", "float32"), ("cuda", "float16")])
def test_construct_model_uses_device_appropriate_precision(device: str, dtype: str) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    received: dict[str, object] = {}

    def factory(_model_id: str, **kwargs: object) -> object:
        received.update(kwargs)
        return _FakeModel(device)

    model = m._construct_model(factory, device, None)

    assert model.device == device
    assert received["model_kwargs"] == {"torch_dtype": dtype}


def _setup_inproc_load(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cuda_available: bool,
    fail_on_cuda: bool = False,
) -> list[str]:
    """Wire a fresh in-process loader with a stub torch + SentenceTransformer factory.

    Returns the list of device strings the factory was constructed with, in order, so a
    test can assert which devices were attempted (e.g. ["cuda", "cpu"] for a fallback).
    """
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setattr(m, "_STATE", m._EmbedState())
    monkeypatch.setattr(m, "_load_attempted", False)
    monkeypatch.setattr(m.model_cache, "configure", lambda: None)
    monkeypatch.setattr(m, "_import_torch", lambda: _FakeTorch(cuda_available))

    constructed: list[str] = []

    def factory(_model_id: str, **kwargs: object) -> object:
        device = kwargs.get("device")
        device_str = device if isinstance(device, str) else "unknown"
        constructed.append(device_str)
        if fail_on_cuda and device_str == "cuda":
            raise RuntimeError("simulated cuda OOM")
        return _FakeModel(device_str)

    monkeypatch.setattr(m, "_import_sentence_transformer", lambda: factory)
    return constructed


def test_device_policy_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", raising=False)
    assert m.device_policy() == "auto"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "CUDA")
    assert m.device_policy() == "cuda"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", " cpu ")
    assert m.device_policy() == "cpu"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "gpu")
    assert m.device_policy() == "auto"  # unknown → auto (warned)


def test_device_policy_cuda_without_cuda_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    devices = _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is False
    assert m.is_available() is False
    error = m.last_semantic_error()
    assert error is not None and "cuda" in error.lower()
    assert m.last_degraded_reason() is None
    assert devices == []  # never attempted a load


def test_device_policy_cuda_load_failure_does_not_fall_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    devices = _setup_inproc_load(monkeypatch, cuda_available=True, fail_on_cuda=True)

    assert m.ensure_loaded() is False
    assert m.is_available() is False
    assert m.last_semantic_error() is not None
    assert m.last_degraded_reason() is None
    assert devices == ["cuda"]  # tried cuda, refused to retry on cpu


def test_device_policy_auto_falls_back_to_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    devices = _setup_inproc_load(monkeypatch, cuda_available=True, fail_on_cuda=True)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cpu"
    reason = m.last_degraded_reason()
    assert reason is not None and "cuda load failed" in reason and "CPU" in reason
    assert m.last_semantic_error() is None
    assert devices == ["cuda", "cpu"]  # cuda attempt then cpu retry


def test_device_policy_cpu_forces_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    # CUDA is "available" but the cpu policy must ignore it.
    devices = _setup_inproc_load(monkeypatch, cuda_available=True)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cpu"
    assert m.last_degraded_reason() is None
    assert devices == ["cpu"]


def test_device_policy_unset_uses_cuda_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset AGENT_PRACTICE_DOCS_EMBED_DEVICE must behave exactly as today: cuda-if-available."""
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", raising=False)
    devices = _setup_inproc_load(monkeypatch, cuda_available=True)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cuda"
    assert m.last_degraded_reason() is None
    assert devices == ["cuda"]


def test_device_policy_unset_uses_cpu_without_cuda(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset AGENT_PRACTICE_DOCS_EMBED_DEVICE with no CUDA falls to cpu, as today — not a degrade."""
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", raising=False)
    devices = _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cpu"
    assert m.last_degraded_reason() is None  # cpu-because-no-cuda is not a degrade
    assert devices == ["cpu"]


def test_unload_clears_model_and_allows_reload(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    devices = _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is True
    assert m.current_model() is not None

    m.unload()
    assert m.current_model() is None
    assert m.is_available() is False
    assert m.model_revision() == "unknown"
    assert m.last_degraded_reason() is None

    # A later ensure_loaded() reloads cleanly (a second construction happens).
    assert m.ensure_loaded() is True
    assert m.current_model() is not None
    assert devices == ["cpu", "cpu"]


def test_unload_calls_empty_cache_and_is_noop_when_unloaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    _setup_inproc_load(monkeypatch, cuda_available=True)
    torch = _FakeTorch(True)
    monkeypatch.setattr(m, "_import_torch", lambda: torch)

    assert m.ensure_loaded() is True
    m.unload()
    assert torch.cuda.empty_cache_calls == 1

    # Second unload is a no-op: nothing loaded, empty_cache not called again.
    m.unload()
    assert torch.cuda.empty_cache_calls == 1


def test_unload_preserves_last_semantic_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is True
    m._set_last_semantic_error("sticky marker")
    m.unload()
    assert m.last_semantic_error() == "sticky marker"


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

    with pytest.raises(m.SemanticDaemonError, match="600.0s elapsed"):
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


# --- Mode and device come from the machine settings ---------------------------------

_SETTINGS_VARIABLES = (
    "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC",
    "AGENT_PRACTICE_DOCS_SEMANTIC_MODE",
    "AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK",
    "AGENT_PRACTICE_DOCS_EMBED_DAEMON",
    "AGENT_PRACTICE_DOCS_EMBED_DEVICE",
    "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY",
)


def _use_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str) -> Path:
    """Point the settings file at *body* and clear every variable that could override it."""
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    for name in _SETTINGS_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "settings.toml"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)
    monkeypatch.setattr(control, "semantic_extra_installed", lambda: True)
    monkeypatch.setattr(m, "_inproc_fallback_active", False)
    monkeypatch.setattr(m, "_load_attempted", False)
    monkeypatch.setattr(m, "_STATE", m._EmbedState())
    return path


def _forbid_inproc_load(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    def refuse() -> bool:
        raise AssertionError("the in-process loader must not run")

    monkeypatch.setattr(m, "_load", refuse)


def _daemon_unstartable(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.daemon_client import client, control

    def unstartable(_op: str, _payload: dict[str, object]) -> object:
        raise client.DaemonUnavailableError("daemon could not be started")

    monkeypatch.setattr(control, "request", unstartable)


def test_file_lexical_never_imports_torch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _use_settings(monkeypatch, tmp_path, '[semantic]\nmode = "lexical"\n')
    code = textwrap.dedent(
        """
        import sys
        import agent_practice_docs.semantic.embedding.embed as m

        assert m.is_available(load=True) is False
        assert m.embed_query("hello") is None
        assert m.embed_documents(["hello"]) is None
        assert "torch" not in sys.modules
        print("ok")
        """
    )
    env = {
        **{k: v for k, v in os.environ.items() if k not in _SETTINGS_VARIABLES},
        "PYTHONPATH": str(ROOT_SRC),
        "AGENT_PRACTICE_DOCS_CONFIG": str(settings),
    }
    result = subprocess.run(
        [sys.executable, "-c", code], check=True, capture_output=True, text=True, env=env
    )

    assert result.stdout.strip() == "ok"


def test_file_inproc_never_touches_socket_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, '[semantic]\nmode = "inproc"\n')
    socket_dir = tmp_path / "sockets"
    socket_dir.mkdir()
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(socket_dir))
    loads: list[bool] = []

    def fake_load() -> bool:
        loads.append(True)
        m._set_available(True)
        return True

    monkeypatch.setattr(m, "_load", fake_load)

    assert m.is_available(load=True) is True
    assert loads == [True]
    assert list(socket_dir.iterdir()) == []


def test_shared_failure_degrades_without_inproc(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No daemon and no permission to start one: lexical, a reason, and no in-process model."""
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic import daemon_files

    settings = _use_settings(
        monkeypatch, tmp_path, '[semantic]\nmode = "shared"\nstart = "never"\n'
    )
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "sockets"))
    _forbid_inproc_load(monkeypatch)

    assert m.is_available(load=True) is False
    socket = daemon_files.socket_path()
    missing = (
        f'no shared embedding daemon at {socket}; this client only connects (start = "never"). '
        f'Start the daemon\'s owner, or set start = "auto" or mode = "lexical" in {settings}'
    )
    error = m.last_semantic_error()
    assert error is not None
    assert missing in error


def test_forced_daemon_still_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, "")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "sockets"))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    _forbid_inproc_load(monkeypatch)

    assert m.daemon_mode_forced() is True
    with pytest.raises(m.SemanticDaemonError):
        m.is_available(load=True)


def test_default_never_falls_back_inproc(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, "")
    _daemon_unstartable(monkeypatch)
    _forbid_inproc_load(monkeypatch)

    assert m.is_available(load=True) is False
    assert m._semantic_mode() == "daemon"


def test_fallback_variable_still_honored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, "")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", "inproc")
    _daemon_unstartable(monkeypatch)

    def fake_load() -> bool:
        m._set_available(True)
        return True

    monkeypatch.setattr(m, "_load", fake_load)

    assert m.is_available(load=True) is True
    assert m._semantic_mode() == "inproc"


def test_shared_without_ipc_degrades(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, '[semantic]\nmode = "shared"\n')
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: False)
    _forbid_inproc_load(monkeypatch)

    assert m.is_available(load=True) is False
    error = m.last_semantic_error()
    assert error is not None
    assert "platform" in error

    # Explicit in-process mode on the same platform still loads in-process.
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "inproc")
    loads: list[bool] = []

    def fake_load() -> bool:
        loads.append(True)
        m._set_available(True)
        return True

    monkeypatch.setattr(m, "_load", fake_load)
    assert m.is_available(load=True) is True
    assert loads == [True]


def test_shared_without_ipc_never_sends_a_daemon_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Embedding calls under shared mode on a platform without daemon IPC stay lexical."""
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    _use_settings(monkeypatch, tmp_path, '[semantic]\nmode = "shared"\n')
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: False)
    _forbid_inproc_load(monkeypatch)

    def refuse(*_args: object) -> object:
        raise AssertionError("no daemon request on a platform without daemon IPC")

    monkeypatch.setattr(control, "request", refuse)
    monkeypatch.setattr(control, "request_document_embeddings", refuse)

    assert m._semantic_mode() == "disabled"
    assert m.embed_query("hello") is None
    assert m.embed_documents(["hello", "world"]) is None
    error = m.last_semantic_error()
    assert error is not None
    assert "platform" in error
    assert 'mode = "inproc"' in error


def test_forced_daemon_without_ipc_still_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, "")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: False)

    with pytest.raises(m.SemanticDaemonError, match="daemon IPC"):
        m.embed_query("hello")


def test_semantic_connect_only_matches_the_control_predicate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.daemon_client import control

    endpoint = tmp_path / "owner" / "shared.sock"
    cases = [
        ("", True, False),
        ('[semantic]\nstart = "never"\n', True, True),
        (f'[semantic]\nendpoint = "unix://{endpoint}"\n', True, True),
        ("", False, True),
    ]
    for body, extra, expected in cases:
        _use_settings(monkeypatch, tmp_path, body)
        monkeypatch.setattr(control, "semantic_extra_installed", lambda e=extra: e)
        assert m.semantic_search_configuration()["semantic_connect_only"] is expected
        assert control.connect_only() is expected


@pytest.mark.parametrize(
    ("body", "variables", "mode", "backend", "forced"),
    [
        ("", {}, "auto", "hybrid", False),
        ('[semantic]\nmode = "shared"\n', {}, "auto", "hybrid", False),
        ('[semantic]\nmode = "inproc"\n', {}, "inproc", "hybrid", False),
        ('[semantic]\nmode = "lexical"\n', {}, "disabled", "lexical", False),
        ("", {"AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon"}, "daemon", "hybrid", True),
        ("", {"AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1"}, "disabled", "lexical", False),
        ("", {"AGENT_PRACTICE_DOCS_EMBED_DAEMON": "1"}, "inproc", "hybrid", False),
    ],
)
def test_search_configuration_compatible(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    body: str,
    variables: dict[str, str],
    mode: str,
    backend: str,
    forced: bool,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    settings = _use_settings(monkeypatch, tmp_path, body)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)

    result = m.semantic_search_configuration()

    assert result["semantic_mode"] == mode
    assert result["semantic_search_backend"] == backend
    assert result["semantic_search_configured"] is (backend == "hybrid")
    assert result["semantic_connect_only"] is False
    assert result["semantic_device_policy"] == "auto"
    assert result["semantic_settings_source"] == str(settings)
    expected = [
        {"key": "mode", "variable": name} for name in variables if not name.endswith("EMBED_DAEMON")
    ]
    assert result["semantic_overrides"] == expected
    assert m.daemon_mode_forced() is forced


def test_search_configuration_reports_file_device_and_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, '[semantic]\ndevice = "cpu"\nstart = "never"\n')

    result = m.semantic_search_configuration()

    assert result["semantic_device_policy"] == "cpu"
    assert result["semantic_connect_only"] is True
    assert m.device_policy() == "cpu"

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    assert m.semantic_search_configuration()["semantic_overrides"] == [
        {"key": "device", "variable": "AGENT_PRACTICE_DOCS_EMBED_DEVICE"}
    ]


def test_invalid_settings_file_propagates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic.settings import SettingsError

    _use_settings(monkeypatch, tmp_path, '[semantic]\nmode = "bogus"\n')

    with pytest.raises(SettingsError):
        m.semantic_search_configuration()
    with pytest.raises(SettingsError):
        m._semantic_mode()
