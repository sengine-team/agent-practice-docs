"""Embed daemon under machine settings: one socket per machine, explicit endpoint and start."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import socket
import stat
from pathlib import Path

import pytest

from agent_practice_docs.semantic import daemon_framing, daemon_names
from agent_practice_docs.semantic.daemon_client import client as embed_client
from agent_practice_docs.semantic.daemon_client import control, readiness, shutdown, startup
from agent_practice_docs.semantic.embedding import server as daemon


def _write_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str) -> Path:
    path = tmp_path / "machine-settings.toml"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))
    return path


def _forbid_spawn(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailPopen:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("must not spawn a daemon")

    monkeypatch.setattr(startup.subprocess, "Popen", FailPopen)


def test_machine_socket_ignores_install_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    monkeypatch.setattr(daemon_names, "daemon_module_path", lambda: Path("/opt/a/d.py"))
    monkeypatch.setattr(daemon_names.sys, "executable", "/usr/bin/python")
    first = daemon_names.socket_path()
    monkeypatch.setattr(daemon_names, "daemon_module_path", lambda: Path("/opt/b/d.py"))
    monkeypatch.setattr(daemon_names.sys, "executable", "/usr/local/bin/python")
    assert daemon_names.socket_path() == first


def test_machine_socket_identity_is_machine_without_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert daemon_names._socket_identity() == "machine"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "team")
    assert daemon_names._socket_identity() == "id:team"


def test_socket_id_still_partitions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path))
    unpinned = daemon_names.socket_path()
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "team-a")
    team_a = daemon_names.socket_path()
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "team-b")
    assert len({unpinned, team_a, daemon_names.socket_path()}) == 3


def test_explicit_endpoint_is_exact_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint = tmp_path / "other" / "shared.sock"
    _write_settings(monkeypatch, tmp_path, f'[semantic]\nendpoint = "unix://{endpoint}"\n')
    assert daemon_names.socket_path() == endpoint
    configuration = daemon_names.default_configuration()
    assert daemon_names.socket_path_for_configuration(configuration) == endpoint
    assert daemon_names.status_file_path() == endpoint.with_name("shared.sock.status.json")
    assert daemon_names.semantic_error_path() == endpoint.with_name("shared.sock.semantic-error")
    assert not endpoint.parent.exists()


def test_socket_variables_override_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = tmp_path / "other" / "shared.sock"
    _write_settings(monkeypatch, tmp_path, f'[semantic]\nendpoint = "unix://{endpoint}"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "sockets"))
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    computed = daemon_names.socket_path()
    assert computed != endpoint
    assert computed.parent == tmp_path / "sockets"
    assert not startup.connect_only()


def test_explicit_endpoint_never_spawns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint_dir = tmp_path / "foreign"
    endpoint = endpoint_dir / "shared.sock"
    _write_settings(
        monkeypatch, tmp_path, f'[semantic]\nstart = "auto"\nendpoint = "unix://{endpoint}"\n'
    )
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    _forbid_spawn(monkeypatch)

    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        startup.ensure_daemon()

    assert not endpoint_dir.exists()

    # A stale socket and metadata left by the endpoint's owner survive, mode untouched.
    endpoint_dir.mkdir(mode=0o700)
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(endpoint))
    stale.close()
    endpoint.chmod(0o666)
    metadata = daemon_names.metadata_file_path(endpoint)
    metadata.write_text("{}", encoding="utf-8")

    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        startup.ensure_daemon()

    assert stat.S_ISSOCK(endpoint.lstat().st_mode)
    assert stat.S_IMODE(endpoint.lstat().st_mode) == 0o666
    assert metadata.read_text(encoding="utf-8") == "{}"


def test_stop_and_kill_refuse_explicit_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = tmp_path / "foreign" / "shared.sock"
    _write_settings(monkeypatch, tmp_path, f'[semantic]\nendpoint = "unix://{endpoint}"\n')

    def fail_kill(_pid: int, _sig: int) -> None:
        raise AssertionError("must not signal a recorded pid")

    monkeypatch.setattr(shutdown.os, "kill", fail_kill)

    for result in (control.stop_daemon(), control.kill_daemon()):
        assert result["ok"] is False
        assert "connect-only" in str(result["reason"])
    assert not endpoint.parent.exists()


def test_base_install_does_not_spawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "auto"\n')
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: False)
    _forbid_spawn(monkeypatch)
    target = tmp_path / "embed.sock"

    with pytest.raises(embed_client.DaemonUnavailableError) as raised:
        startup.ensure_daemon(target)

    assert str(raised.value) == (
        f"no shared embedding daemon at {target}; start one with "
        "agent-practice-docs embed-daemon up from an install with the semantic extra, "
        f'or set mode = "lexical" in {settings}'
    )


def test_missing_daemon_message_names_user_file_when_no_file_in_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    target = tmp_path / "embed.sock"
    with pytest.raises(embed_client.DaemonUnavailableError) as raised:
        startup.ensure_daemon(target)
    user_file = tmp_path / "xdg" / "agent-practice-docs" / "config.toml"
    assert str(raised.value).endswith(f'set mode = "lexical" in {user_file}')


def test_start_never_is_connect_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(startup, "semantic_extra_installed", lambda: True)
    assert startup.connect_only() is False
    _write_settings(monkeypatch, tmp_path, '[semantic]\nstart = "never"\n')
    assert startup.connect_only() is True
    _forbid_spawn(monkeypatch)
    with pytest.raises(embed_client.DaemonUnavailableError, match="no shared embedding daemon"):
        startup.ensure_daemon(tmp_path / "embed.sock")


def test_semantic_extra_installed_checks_specs_without_importing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib.util

    real = importlib.util.find_spec
    missing = {"torch"}

    def fake(name: str, package: str | None = None) -> object:
        return None if name in missing else real(name, package)

    monkeypatch.setattr(startup.importlib.util, "find_spec", fake)
    assert startup.semantic_extra_installed() is False
    missing.clear()
    missing.add("sentence_transformers")
    assert startup.semantic_extra_installed() is False


def test_device_policy_and_disable_follow_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\ndevice = "cpu"\nmode = "lexical"\n')
    assert daemon_names.device_policy() == "cpu"
    marker = tmp_path / "embed.sock.semantic-error"
    marker.write_text("boom")
    assert daemon_names.read_semantic_error(tmp_path / "embed.sock") is None
    _write_settings(monkeypatch, tmp_path, '[semantic]\nmode = "shared"\n')
    assert daemon_names.read_semantic_error(tmp_path / "embed.sock") == "boom"


def test_daemon_reads_unload_after_from_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')

    assert daemon._model_idle_sec() == 90.0
    assert daemon._start_model_idle_budget() == 90.0
    assert daemon._build_status_snapshot()["model_idle_sec"] == 90.0


def test_idle_ttl_defaults_to_stay_up_with_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')

    assert daemon_names.idle_ttl_sec() == float("inf")


def test_explicit_idle_ttl_still_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "120")

    assert daemon_names.idle_ttl_sec() == 120.0


def test_idle_ttl_keeps_today_default_without_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))
    monkeypatch.setattr(
        "agent_practice_docs.semantic.settings.SYSTEM_SETTINGS_PATH", tmp_path / "no-system.toml"
    )

    assert daemon_names.idle_ttl_sec() == daemon_names.DEFAULT_IDLE_TTL_SEC


def test_unload_after_mismatch_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    status: daemon_framing.JsonObject = {"state": "ready", "model_idle_sec": 600.0}

    with caplog.at_level("WARNING"):
        readiness.warn_on_policy_mismatch(status)

    messages = [record.getMessage() for record in caplog.records]
    assert any("600" in message and "90" in message for message in messages)


def test_status_reports_startup_idle_budget_after_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    monkeypatch.setattr(daemon, "_active_model_idle_sec", 900.0)
    daemon._start_model_idle_budget()

    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "5m"\n')
    snapshot = daemon._build_status_snapshot()
    assert snapshot["model_idle_sec"] == 90.0

    with caplog.at_level("WARNING"):
        readiness.warn_on_policy_mismatch({**snapshot, "state": "ready"})
    assert any("90" in m and "300" in m for m in (r.getMessage() for r in caplog.records))


def test_unload_after_match_does_not_warn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\nunload_after = "90s"\n')
    status: daemon_framing.JsonObject = {"state": "ready", "model_idle_sec": 90.0}

    with caplog.at_level("WARNING"):
        readiness.warn_on_policy_mismatch(status)

    assert not caplog.records


def test_explicit_idle_ttl_ignores_a_broken_settings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, "not = [valid")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC", "120")

    assert daemon_names.idle_ttl_sec() == 120.0


def test_status_op_survives_settings_file_breaking_after_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(monkeypatch, tmp_path, '[semantic]\ndevice = "cpu"\nunload_after = "90s"\n')
    monkeypatch.setattr(daemon, "_active_model_idle_sec", 900.0)
    monkeypatch.setattr(daemon, "_active_device_policy", "auto")
    daemon._start_device_policy()
    daemon._start_model_idle_budget()

    _write_settings(monkeypatch, tmp_path, "not = [valid")
    snapshot = daemon._build_status_snapshot()

    assert snapshot["device_policy"] == "cpu"
    assert snapshot["model_idle_sec"] == 90.0
