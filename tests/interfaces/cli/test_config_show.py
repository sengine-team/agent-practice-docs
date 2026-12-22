"""CLI config show, settings sources and other running daemons."""

from __future__ import annotations

import contextlib
import json
import socket
import stat
import threading
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.interfaces.cli import app
from tests.conftest import json_list, json_object, json_string, short_af_unix_directory
from tests.interfaces.cli.cli_support import (
    cli_repo as _repo,
)
from tests.interfaces.cli.cli_support import (
    runner,
)
from tests.semantic.embedding.embed_support import isolate_embed_state

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def _settings_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "machine-settings.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_config_show_reports_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _settings_file(tmp_path, '[semantic]\nmode = "inproc"\nunload_after = "5m"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0, result.output
    report = json_object(json.loads(result.output))
    settings = json_object(report["settings"])
    assert report["file"] == str(path)
    assert json_object(settings["mode"]) == {"value": "inproc", "source": "file", "variable": None}
    assert json_object(settings["device"]) == {
        "value": "cpu",
        "source": "environment",
        "variable": "AGENT_PRACTICE_DOCS_EMBED_DEVICE",
    }
    assert json_object(settings["unload_after"])["value"] == 300.0
    assert json_object(settings["start"])["source"] == "default"


def test_config_show_human_output_is_one_line_per_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "mode = shared  (default)" in lines
    assert "device = cuda  (environment: AGENT_PRACTICE_DOCS_EMBED_DEVICE)" in lines
    assert any(line.startswith("socket = ") and "not reachable" in line for line in lines)


def test_config_show_starts_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    socket_dir = tmp_path / "sockets"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(socket_dir))

    result = runner.invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0, result.output
    report = json_object(json.loads(result.output))
    assert report["reachable"] is False
    assert report["daemon_model_idle_sec"] is None
    assert report["other_daemons"] == []
    assert not socket_dir.exists()


def test_config_show_invalid_file_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _settings_file(tmp_path, '[semantic]\ndevice = "tpu"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))

    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 1
    assert str(path) in result.stderr
    assert "semantic.device" in result.stderr
    assert "Traceback" not in result.output


def test_config_show_inproc_warns_per_client_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _settings_file(tmp_path, '[semantic]\nmode = "inproc"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show", "--json"])

    report = json_object(json.loads(result.output))
    warnings = [json_string(item) for item in json_list(report["warnings"])]
    assert any("one copy per client" in item for item in warnings)


def test_config_show_warns_when_environment_overrides_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _settings_file(tmp_path, "[semantic]\n")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    report = json_object(json.loads(runner.invoke(app, ["config", "show", "--json"]).output))

    warnings = [json_string(item) for item in json_list(report["warnings"])]
    assert any("device is set by AGENT_PRACTICE_DOCS_EMBED_DEVICE" in item for item in warnings)


def test_config_show_prints_unload_after_as_a_duration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))
    assert (
        "unload_after = 15m  (default)"
        in runner.invoke(app, ["config", "show"]).output.splitlines()
    )

    path = _settings_file(tmp_path, '[semantic]\nunload_after = "never"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    assert (
        "unload_after = never  (file)" in runner.invoke(app, ["config", "show"]).output.splitlines()
    )


def test_config_show_warns_when_daemon_ipc_is_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic import daemon_files

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))
    monkeypatch.setattr(daemon_files, "daemon_ipc_supported", lambda: False)

    report = json_object(json.loads(runner.invoke(app, ["config", "show", "--json"]).output))

    warnings = [json_string(item) for item in json_list(report["warnings"])]
    assert any(
        "shared mode cannot work on this platform" in item and 'set mode = "inproc"' in item
        for item in warnings
    )

    path = _settings_file(tmp_path, '[semantic]\nmode = "lexical"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    lexical = json_object(json.loads(runner.invoke(app, ["config", "show", "--json"]).output))
    assert not any("platform" in json_string(item) for item in json_list(lexical["warnings"]))


def test_commands_run_when_home_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic import settings as semantic_settings

    for name in ("AGENT_PRACTICE_DOCS_CONFIG", "XDG_CONFIG_HOME", "HOME"):
        monkeypatch.delenv(name, raising=False)

    def no_home() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(semantic_settings.Path, "home", staticmethod(no_home))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "no-sockets"))

    result = runner.invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0, result.output
    assert json_object(json.loads(result.output))["file"] is None


def test_status_reports_settings_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    path = _settings_file(tmp_path, '[semantic]\ndevice = "cpu"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")

    result = runner.invoke(app, ["status", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert data["semantic_settings_source"] == str(path)
    assert data["semantic_overrides"] == [
        {"key": "start", "variable": "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY"}
    ]


def test_invalid_settings_file_makes_search_lexical_and_config_show_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    path = _settings_file(tmp_path, '[semantic]\nmode = "bogus"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    isolate_embed_state(monkeypatch)

    search = runner.invoke(app, ["search", "body", "--json", "--repo", str(repo)])
    assert search.exit_code == 0, search.output
    payload = json_object(json.loads(search.output))
    assert json_object(payload["retrieval"])["backend"] == "lexical"
    rows = json_list(payload["results"])
    assert any(json_object(row).get("path") == "docs/a.md" for row in rows), search.output

    reindex = runner.invoke(app, ["reindex", "--repo", str(repo)])
    assert reindex.exit_code == 0, reindex.output

    status = runner.invoke(app, ["status", "--repo", str(repo)])
    assert status.exit_code == 0, status.output
    data = json_object(json.loads(status.output))
    assert data["semantic_mode"] == "disabled"
    error = json_string(data["semantic_settings_error"])
    assert str(path) in error
    assert "semantic.mode" in error

    shown = runner.invoke(app, ["config", "show"])
    assert shown.exit_code == 1
    error_lines = [line for line in shown.stderr.splitlines() if line.startswith("error:")]
    assert len(error_lines) == 1
    assert str(path) in error_lines[0]
    assert "Traceback" not in shown.output


@contextlib.contextmanager
def _fake_daemon(path: Path, result: dict[str, object], *, mode: int = 0o600) -> Generator[None]:
    """Serve one fixed ``status`` result on a real AF_UNIX socket, with matching metadata."""
    from agent_practice_docs.semantic import daemon_files

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    path.chmod(mode)
    server.listen()
    server.settimeout(0.1)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(1.0)
                with contextlib.suppress(OSError):
                    conn.makefile("rb").readline()
                    reply = json.dumps({"ok": True, "result": result}) + "\n"
                    conn.sendall(reply.encode())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    daemon_files.write_metadata(path, nonce="n", pid=None)
    try:
        yield
    finally:
        stop.set()
        thread.join()
        server.close()


@contextlib.contextmanager
def _socket_dir(monkeypatch: pytest.MonkeyPatch) -> Generator[Path]:
    with short_af_unix_directory() as directory:
        directory.chmod(0o700)
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(directory))
        yield directory


def _active_socket() -> Path:
    from agent_practice_docs.semantic import daemon_files

    return daemon_files.socket_path(create_dir=False)


def test_config_show_does_not_chmod_a_world_writable_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("AF_UNIX sockets are unavailable")
    with _socket_dir(monkeypatch):
        active = _active_socket()
        with _fake_daemon(active, {"state": "ready", "model_idle_sec": 900.0}, mode=0o666):
            result = runner.invoke(app, ["config", "show", "--json"])
            mode = stat.S_IMODE(active.stat().st_mode)

    assert result.exit_code == 0, result.output
    assert json_object(json.loads(result.output))["reachable"] is True
    assert mode == 0o666


def test_config_show_lists_other_daemons_and_warns_on_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    path = _settings_file(tmp_path, '[semantic]\nunload_after = "5m"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("AF_UNIX sockets are unavailable")
    daemon: dict[str, object] = {"state": "ready", "model_idle_sec": 60.0, "device_policy": "cpu"}
    with _socket_dir(monkeypatch) as directory:
        active = _active_socket()
        other = directory / "embed-other.sock"
        (directory / "embed-note.txt").write_text("not a socket", encoding="utf-8")
        with _fake_daemon(active, daemon), _fake_daemon(other, daemon, mode=0o666):
            result = runner.invoke(app, ["config", "show", "--json"])
            other_mode = stat.S_IMODE(other.stat().st_mode)

    assert result.exit_code == 0, result.output
    report = json_object(json.loads(result.output))
    assert report["reachable"] is True
    assert report["daemon_model_idle_sec"] == 60.0
    others = [json_object(item) for item in json_list(report["other_daemons"])]
    assert [item["socket"] for item in others] == [str(other)]
    assert others[0]["model_idle_sec"] == 60.0
    warnings = " | ".join(json_string(item) for item in json_list(report["warnings"]))
    assert "unloads its model after 60s" in warnings
    assert "daemon uses device cpu" in warnings
    assert other_mode == 0o666
