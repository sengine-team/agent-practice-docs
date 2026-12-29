"""Embed mode and device taken from the machine settings file."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import os
import subprocess
import sys
import textwrap
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import daemon_connect, daemon_names
from tests.semantic.embedding.embed_support import ROOT_SRC, _forbid_inproc_load

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("legacy_embed_tests_use_inproc")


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

    settings = _use_settings(
        monkeypatch, tmp_path, '[semantic]\nmode = "shared"\nstart = "never"\n'
    )
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "sockets"))
    _forbid_inproc_load(monkeypatch)

    assert m.is_available(load=True) is False
    socket = daemon_names.socket_path()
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
    endpoint_posix = "/" + endpoint.as_posix().lstrip("/")
    cases = [
        ("", True, False),
        ('[semantic]\nstart = "never"\n', True, True),
        (f'[semantic]\nendpoint = "unix://{endpoint_posix}"\n', True, True),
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


def test_invalid_settings_file_falls_back_to_lexical(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    path = _use_settings(monkeypatch, tmp_path, '[semantic]\nmode = "bogus"\n')

    configuration = m.semantic_search_configuration()

    assert configuration["semantic_mode"] == "disabled"
    assert configuration["semantic_search_backend"] == "lexical"
    error = configuration["semantic_settings_error"]
    assert error is not None
    assert str(path) in error
    assert "semantic.mode" in error
    assert m._semantic_mode() == "disabled"


def test_disabled_probe_releases_a_latched_inproc_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Shared mode without daemon IPC must not leave an in-process load latched off."""
    import agent_practice_docs.semantic.embedding.embed as m

    _use_settings(monkeypatch, tmp_path, '[semantic]\nmode = "shared"\n')
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: False)
    monkeypatch.setattr(m, "_load_attempted", True)
    m._set_available(True)

    assert m.ensure_loaded() is False
    assert m._load_attempted is False
    assert m._STATE.model is None

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "inproc")
    loads: list[bool] = []

    def fake_load() -> bool:
        loads.append(True)
        m._set_available(True)
        return True

    monkeypatch.setattr(m, "_load", fake_load)
    assert m.ensure_loaded() is True
    assert loads == [True]


def test_embed_remote_unreachable_falls_back_to_real_local_unix_daemon(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import socket
    import threading
    import time

    import agent_practice_docs.semantic.embedding.embed as m
    from agent_practice_docs.semantic import daemon_files
    from agent_practice_docs.semantic.daemon_client import control
    from agent_practice_docs.semantic.embedding import server as daemon
    from tests.conftest import short_af_unix_directory

    class _LocalProvider:
        @property
        def identity(self) -> object:
            return daemon_names.production_identity()

        def ensure_loaded(self) -> bool:
            return True

        def embed_query(self, text: str) -> list[float]:
            return [0.25] * m.DIM

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[0.5] * m.DIM for _ in texts]

        def unload(self) -> None:
            return None

        def model_device(self) -> str:
            return "cuda:0"

        def model_revision(self) -> str:
            return "rev-local-fallback"

        def last_error(self) -> str | None:
            return None

        def degraded_reason(self) -> str | None:
            return None

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        dead_port = int(probe.getsockname()[1])

    _use_settings(
        monkeypatch,
        tmp_path,
        f'[semantic]\nmode = "shared"\nendpoint = "tcp://127.0.0.1:{dead_port}"\nfallback = "local"\n',
    )
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_REMOTE_CONNECT_TIMEOUT_SEC", "0.2")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_REMOTE_COOLDOWN_SEC", "0")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC", "0")
    control.clear_remote_cooldown()

    with short_af_unix_directory() as sock_dir:
        local_sock = sock_dir / "fallback.sock"

        def _local_socket(*_args: object, **_kwargs: object) -> Path:
            return local_sock

        monkeypatch.setattr(daemon_names, "socket_path", _local_socket)
        daemon_files.write_metadata(local_sock, nonce="local-nonce", pid=None, command=None)
        thread = threading.Thread(
            target=daemon.serve,
            args=(local_sock,),
            kwargs={
                "idle_ttl_sec": 2.0,
                "expected_nonce": "local-nonce",
                "provider": _LocalProvider(),
            },
            daemon=True,
        )
        thread.start()
        try:
            deadline = time.monotonic() + 5.0
            while not daemon_connect.can_connect(local_sock) and time.monotonic() < deadline:
                time.sleep(0.02)
            assert m.ensure_loaded() is True
            assert m.model_revision() == "rev-local-fallback"
            vec = m.embed_query("query during server outage")
            assert vec is not None
            assert len(vec) == m.DIM
            assert vec[0] == 0.25
            docs = m.embed_documents(["doc a", "doc b"])
            assert docs is not None
            assert len(docs) == 2
            assert docs[0][0] == 0.5
        finally:
            control.stop_daemon(local_sock)
            thread.join(timeout=3.0)
