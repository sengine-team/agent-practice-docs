"""Tests for semantic settings resolution from variables, the machine file and defaults."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import settings as semantic_settings
from agent_practice_docs.semantic import settings_file, settings_values
from agent_practice_docs.semantic.settings import load_search_settings, load_semantic_settings
from agent_practice_docs.semantic.settings_values import SettingsError, parse_duration

if TYPE_CHECKING:
    from pathlib import Path

P = "AGENT_PRACTICE_DOCS_"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture(autouse=True)
def no_system_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_file, "SYSTEM_SETTINGS_PATH", tmp_path / "absent-etc.toml")


def env_for(tmp_path: Path, **extra: str) -> dict[str, str]:
    """An explicit environment with HOME under tmp_path and no settings variables."""
    return {"HOME": str(tmp_path / "home"), **extra}


def test_defaults_without_file(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path))
    assert settings.mode.value == "shared"
    assert settings.device.value == "auto"
    assert settings.endpoint.value is None
    assert settings.start.value == "auto"
    assert settings.unload_after_sec.value == 900.0
    for setting in (
        settings.mode,
        settings.device,
        settings.endpoint,
        settings.start,
        settings.unload_after_sec,
    ):
        assert setting.source == "default"
        assert setting.variable is None
    assert settings.file is None
    assert settings.daemon_forced is False
    assert settings.inproc_fallback is False
    assert settings.endpoint_variables == ()
    assert settings.overrides() == []


def test_lookup_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    etc = write(tmp_path / "etc.toml", '[semantic]\ndevice = "cuda"\nstart = "never"\n')
    monkeypatch.setattr(settings_file, "SYSTEM_SETTINGS_PATH", etc)
    xdg_home = tmp_path / "xdg"
    xdg = write(xdg_home / "agent-practice-docs" / "config.toml", '[semantic]\ndevice = "cpu"\n')
    explicit = write(tmp_path / "explicit.toml", '[semantic]\nmode = "inproc"\n')

    only_etc = load_semantic_settings(env_for(tmp_path))
    assert only_etc.file == etc
    assert only_etc.device.value == "cuda"

    with_xdg = load_semantic_settings(env_for(tmp_path, XDG_CONFIG_HOME=str(xdg_home)))
    assert with_xdg.file == xdg
    assert with_xdg.device.value == "cpu"
    assert with_xdg.start.value == "auto"
    assert with_xdg.start.source == "default"

    chosen = load_semantic_settings(
        env_for(tmp_path, XDG_CONFIG_HOME=str(xdg_home), **{f"{P}CONFIG": str(explicit)})
    )
    assert chosen.file == explicit
    assert chosen.mode.value == "inproc"
    assert chosen.mode.source == "file"
    assert chosen.device.source == "default"


def test_relative_xdg_config_home_ignored(tmp_path: Path) -> None:
    home = tmp_path / "home"
    expected = write(home / ".config" / "agent-practice-docs" / "config.toml", "")
    settings = load_semantic_settings({"HOME": str(home), "XDG_CONFIG_HOME": "rel"})
    assert settings.file == expected
    assert settings.user_file == expected


def test_config_variable_missing_file_errors(tmp_path: Path) -> None:
    missing = tmp_path / "nope.toml"
    with pytest.raises(SettingsError, match=r"nope\.toml"):
        load_semantic_settings(env_for(tmp_path, **{f"{P}CONFIG": str(missing)}))


def test_empty_config_variable_is_unset(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}CONFIG": ""}))
    assert settings.file is None


def test_unreadable_file_errors(tmp_path: Path) -> None:
    directory = tmp_path / "dir.toml"
    directory.mkdir()
    with pytest.raises(SettingsError, match=r"dir\.toml"):
        load_semantic_settings(env_for(tmp_path, **{f"{P}CONFIG": str(directory)}))
    locked = write(tmp_path / "locked.toml", "")
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("running with privileges that ignore file modes")
        with pytest.raises(SettingsError, match=r"locked\.toml"):
            load_semantic_settings(env_for(tmp_path, **{f"{P}CONFIG": str(locked)}))
    finally:
        locked.chmod(0o600)


def load_text(tmp_path: Path, text: str) -> settings_values.SemanticSettings:
    path = write(tmp_path / "c.toml", text)
    return load_semantic_settings(env_for(tmp_path, **{f"{P}CONFIG": str(path)}))


def test_unknown_key_and_table_errors(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match=r"c\.toml.*semantic\.colour"):
        load_text(tmp_path, '[semantic]\ncolour = "red"\n')
    with pytest.raises(SettingsError, match=r"c\.toml.*\[other\]"):
        load_text(tmp_path, "[other]\nx = 1\n")
    with pytest.raises(SettingsError, match=r"c\.toml.*\[mode\]"):
        load_text(tmp_path, 'mode = "shared"\n')


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("mode", "daemon"),
        ("device", "tpu"),
        ("start", "always"),
        ("unload_after", "soon"),
        ("mode", 3),
    ],
)
def test_invalid_value_names_key(tmp_path: Path, key: str, value: object) -> None:
    rendered = f'"{value}"' if isinstance(value, str) else str(value)
    with pytest.raises(SettingsError, match=rf"c\.toml.*semantic\.{key}"):
        load_text(tmp_path, f"[semantic]\n{key} = {rendered}\n")


def test_invalid_toml_names_file(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match=r"c\.toml"):
        load_text(tmp_path, "[semantic\n")


def test_https_endpoint_not_supported_yet(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="remote endpoints are not supported yet"):
        load_text(tmp_path, '[semantic]\nendpoint = "https://example.com/embed"\n')


@pytest.mark.parametrize("value", ["unix://relative.sock", "/abs.sock", "unix:relative", "tcp://x"])
def test_unix_endpoint_must_be_absolute(tmp_path: Path, value: str) -> None:
    with pytest.raises(SettingsError, match=r"semantic\.endpoint"):
        load_text(tmp_path, f'[semantic]\nendpoint = "{value}"\n')


def test_unix_endpoint_from_file(tmp_path: Path) -> None:
    settings = load_text(tmp_path, '[semantic]\nendpoint = "unix:///run/x/y.sock"\n')
    assert settings.endpoint.value is not None
    assert settings.endpoint.value.as_posix() == "/run/x/y.sock"
    assert settings.endpoint.source == "file"


def test_file_values_load(tmp_path: Path) -> None:
    settings = load_text(
        tmp_path,
        '[semantic]\nmode = "lexical"\ndevice = "cpu"\nendpoint = "auto"\n'
        'start = "never"\nunload_after = "2h"\n',
    )
    assert settings.mode.value == "lexical"
    assert settings.device.value == "cpu"
    assert settings.endpoint.value is None
    assert settings.start.value == "never"
    assert settings.unload_after_sec.value == 7200.0
    assert settings.mode.source == "file"
    assert settings.overrides() == []


def test_durations() -> None:
    assert parse_duration("90s") == 90.0
    assert parse_duration("15m") == 900.0
    assert parse_duration("2h") == 7200.0
    assert parse_duration("1.5m") == 90.0
    assert parse_duration("never") == 0.0
    assert parse_duration("15") is None
    assert parse_duration("0m") is None
    assert parse_duration("-5s") is None


def test_duration_never_and_bare_number_in_file(tmp_path: Path) -> None:
    assert load_text(tmp_path, '[semantic]\nunload_after = "never"\n').unload_after_sec.value == 0.0
    with pytest.raises(SettingsError, match=r"semantic\.unload_after"):
        load_text(tmp_path, '[semantic]\nunload_after = "15"\n')


def test_disable_semantic_overrides_mode(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}DISABLE_SEMANTIC": "1"}))
    assert settings.mode.value == "lexical"
    assert settings.mode.source == "environment"
    assert settings.mode.variable == f"{P}DISABLE_SEMANTIC"
    assert settings.overrides() == [("mode", f"{P}DISABLE_SEMANTIC")]


def test_disable_semantic_zero_is_unset(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}DISABLE_SEMANTIC": "0"}))
    assert settings.mode.source == "default"


def test_semantic_mode_daemon(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}SEMANTIC_MODE": "daemon"}))
    assert settings.mode.value == "shared"
    assert settings.mode.source == "environment"
    assert settings.mode.variable == f"{P}SEMANTIC_MODE"
    assert settings.daemon_forced is True


def test_semantic_mode_auto(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}SEMANTIC_MODE": "auto"}))
    assert settings.mode.value == "shared"
    assert settings.mode.source == "environment"
    assert settings.daemon_forced is False


def test_semantic_mode_disabled_and_inproc(tmp_path: Path) -> None:
    disabled = load_semantic_settings(env_for(tmp_path, **{f"{P}SEMANTIC_MODE": "Disabled"}))
    assert disabled.mode.value == "lexical"
    assert disabled.mode.variable == f"{P}SEMANTIC_MODE"
    inproc = load_semantic_settings(env_for(tmp_path, **{f"{P}SEMANTIC_MODE": "inproc"}))
    assert inproc.mode.value == "inproc"
    assert inproc.mode.source == "environment"


def test_unknown_semantic_mode_does_not_override_file(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", '[semantic]\nmode = "inproc"\n')
    settings = load_semantic_settings(
        env_for(tmp_path, **{f"{P}CONFIG": str(path), f"{P}SEMANTIC_MODE": "bogus"})
    )
    assert settings.mode.value == "inproc"
    assert settings.mode.source == "file"


def test_environment_beats_file(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", '[semantic]\nmode = "inproc"\n')
    settings = load_semantic_settings(
        env_for(tmp_path, **{f"{P}CONFIG": str(path), f"{P}DISABLE_SEMANTIC": "1"})
    )
    assert settings.mode.value == "lexical"
    assert settings.mode.source == "environment"


def test_embed_device_override(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}EMBED_DEVICE": "cpu"}))
    assert settings.device.value == "cpu"
    assert settings.device.source == "environment"
    assert settings.device.variable == f"{P}EMBED_DEVICE"


def test_unknown_embed_device_is_not_set(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}EMBED_DEVICE": "tpu"}))
    assert settings.device.source == "default"


@pytest.mark.parametrize("name", ["EMBED_SOCKET_DIR", "EMBED_SOCKET_ID"])
def test_socket_variables_override_endpoint(tmp_path: Path, name: str) -> None:
    path = write(tmp_path / "c.toml", '[semantic]\nendpoint = "unix:///run/x.sock"\n')
    settings = load_semantic_settings(
        env_for(tmp_path, **{f"{P}CONFIG": str(path), f"{P}{name}": "/run/x"})
    )
    assert settings.endpoint.value is None
    assert settings.endpoint.source == "environment"
    assert settings.endpoint.variable == f"{P}{name}"
    assert settings.endpoint_variables == (f"{P}{name}",)
    assert settings.overrides() == [("endpoint", f"{P}{name}")]


def test_both_socket_variables_listed(tmp_path: Path) -> None:
    settings = load_semantic_settings(
        env_for(tmp_path, **{f"{P}EMBED_SOCKET_DIR": "/a", f"{P}EMBED_SOCKET_ID": "b"})
    )
    assert settings.endpoint_variables == (f"{P}EMBED_SOCKET_DIR", f"{P}EMBED_SOCKET_ID")


def test_connect_only_maps_to_never(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}EMBED_CONNECT_ONLY": "1"}))
    assert settings.start.value == "never"
    assert settings.start.source == "environment"
    assert settings.start.variable == f"{P}EMBED_CONNECT_ONLY"


def test_connect_only_zero_leaves_file_value(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", '[semantic]\nstart = "never"\n')
    settings = load_semantic_settings(
        env_for(tmp_path, **{f"{P}CONFIG": str(path), f"{P}EMBED_CONNECT_ONLY": "0"})
    )
    assert settings.start.value == "never"
    assert settings.start.source == "file"


def test_model_idle_sec_zero(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}EMBED_MODEL_IDLE_SEC": "0"}))
    assert settings.unload_after_sec.value == 0.0
    assert settings.unload_after_sec.source == "environment"
    assert settings.unload_after_sec.variable == f"{P}EMBED_MODEL_IDLE_SEC"


def test_model_idle_sec_negative_clamps_and_garbage_is_unset(tmp_path: Path) -> None:
    negative = load_semantic_settings(env_for(tmp_path, **{f"{P}EMBED_MODEL_IDLE_SEC": "-3"}))
    assert negative.unload_after_sec.value == 0.0
    garbage = load_semantic_settings(env_for(tmp_path, **{f"{P}EMBED_MODEL_IDLE_SEC": "abc"}))
    assert garbage.unload_after_sec.source == "default"
    assert garbage.unload_after_sec.value == 900.0


def test_unparseable_model_idle_sec_logs_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """0.14.1 warned about a bad value; the settings resolver must too, not ignore it silently."""
    with caplog.at_level("WARNING", logger=semantic_settings.__name__):
        settings = load_semantic_settings(
            env_for(tmp_path, **{f"{P}EMBED_MODEL_IDLE_SEC": "fifteen"})
        )
    assert settings.unload_after_sec.source == "default"
    assert any(
        f"{P}EMBED_MODEL_IDLE_SEC" in record.getMessage() and "'fifteen'" in record.getMessage()
        for record in caplog.records
    )


def test_inproc_fallback_only_from_variable(tmp_path: Path) -> None:
    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}SEMANTIC_FALLBACK": "inproc"}))
    assert settings.inproc_fallback is True


def test_reads_os_environ_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(f"{P}EMBED_DEVICE", "cuda")
    assert load_semantic_settings().device.value == "cuda"


def test_file_edit_invalidates_cache(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", '[semantic]\ndevice = "cpu"\n')
    env = env_for(tmp_path, **{f"{P}CONFIG": str(path)})
    first = load_semantic_settings(env)
    assert load_semantic_settings(env) is first
    path.write_text('[semantic]\ndevice = "cuda"\nstart = "never"\n')
    second = load_semantic_settings(env)
    assert second.device.value == "cuda"
    assert second is not first


def _home_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_home() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(semantic_settings.Path, "home", staticmethod(no_home))


def test_unknown_home_still_reads_the_config_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home_unknown(monkeypatch)
    path = write(tmp_path / "explicit.toml", '[semantic]\nmode = "lexical"\n')

    settings = load_semantic_settings({f"{P}CONFIG": str(path)})

    assert settings.file == path
    assert settings.mode.value == "lexical"
    assert settings.user_file is None


def test_unknown_home_skips_the_user_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _home_unknown(monkeypatch)
    etc = write(tmp_path / "etc.toml", '[semantic]\ndevice = "cpu"\n')
    monkeypatch.setattr(settings_file, "SYSTEM_SETTINGS_PATH", etc)

    settings = load_semantic_settings({})

    assert settings.file == etc
    assert settings.user_file is None
    assert semantic_settings.settings_file_label(settings) == str(etc)
    monkeypatch.setattr(settings_file, "SYSTEM_SETTINGS_PATH", tmp_path / "absent.toml")
    none = load_semantic_settings({})
    assert none.file is None
    assert (
        semantic_settings.settings_file_label(none)
        == "the user settings file (home directory unknown)"
    )


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a non-root user whose directory permissions are enforced",
)
def test_unreadable_user_directory_is_an_error_not_absent(tmp_path: Path) -> None:
    xdg = tmp_path / "xdg"
    write(xdg / "agent-practice-docs" / "config.toml", '[semantic]\nmode = "lexical"\n')
    locked = xdg / "agent-practice-docs"
    locked.chmod(0o000)
    try:
        with pytest.raises(SettingsError, match=str(locked / "config.toml")):
            load_semantic_settings(env_for(tmp_path, XDG_CONFIG_HOME=str(xdg)))
    finally:
        locked.chmod(0o700)


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a non-root user whose directory permissions are enforced",
)
def test_unreadable_config_variable_directory_is_not_called_missing(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    path = write(locked / "config.toml", "")
    locked.chmod(0o000)
    try:
        with pytest.raises(SettingsError) as raised:
            load_semantic_settings(env_for(tmp_path, **{f"{P}CONFIG": str(path)}))
    finally:
        locked.chmod(0o700)
    assert str(path) in str(raised.value)
    assert "does not exist" not in str(raised.value)


def test_relative_config_variable_resolves_to_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "rel.toml", '[semantic]\ndevice = "cpu"\n')
    monkeypatch.chdir(tmp_path)

    settings = load_semantic_settings(env_for(tmp_path, **{f"{P}CONFIG": "rel.toml"}))

    assert settings.file == tmp_path / "rel.toml"
    assert settings.file is not None
    assert settings.file.is_absolute()


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(900.0, "15m"), (90.0, "90s"), (7200.0, "2h"), (0.0, "never"), (1.5, "1.5s")],
)
def test_format_duration(seconds: float, text: str) -> None:
    assert settings_values.format_duration(seconds) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[semantic\n", "invalid TOML"),
        ('[semantic]\ncolour = "red"\n', "unknown key semantic.colour"),
        ('[semantic]\nmode = "bogus"\n', "invalid value 'bogus' for semantic.mode"),
    ],
)
def test_search_settings_fall_back_to_lexical_on_an_invalid_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, expected: str
) -> None:
    monkeypatch.setattr(semantic_settings, "_WARNED_ERRORS", set[str]())
    path = write(tmp_path / "c.toml", text)
    environ = env_for(tmp_path, **{f"{P}CONFIG": str(path)})

    settings = load_search_settings(environ)

    assert settings.mode == settings_values.Setting("lexical", "file")
    assert settings.daemon_forced is False
    assert settings.device.value == "auto"
    assert settings.file == path
    assert settings.error is not None
    assert str(path) in settings.error
    assert expected in settings.error


def test_search_settings_match_strict_settings_for_a_valid_file(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", '[semantic]\nmode = "inproc"\ndevice = "cpu"\n')
    environ = env_for(tmp_path, **{f"{P}CONFIG": str(path)})

    settings = load_search_settings(environ)

    assert settings == load_semantic_settings(environ)
    assert settings.error is None


def test_search_settings_report_a_missing_config_variable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(semantic_settings, "_WARNED_ERRORS", set[str]())
    missing = tmp_path / "nope.toml"

    settings = load_search_settings(env_for(tmp_path, **{f"{P}CONFIG": str(missing)}))

    assert settings.mode.value == "lexical"
    assert settings.error is not None
    assert "nope.toml" in settings.error


def test_search_settings_warn_once_per_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(semantic_settings, "_WARNED_ERRORS", set[str]())
    path = write(tmp_path / "c.toml", '[semantic]\nmode = "bogus"\n')
    environ = env_for(tmp_path, **{f"{P}CONFIG": str(path)})

    with caplog.at_level("WARNING", logger=semantic_settings.__name__):
        for _ in range(3):
            _ = load_search_settings(environ)

    warnings = [record.getMessage() for record in caplog.records]
    assert len(warnings) == 1
    assert str(path) in warnings[0]
    assert "lexical" in warnings[0]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "tcp://192.0.2.10:8742",
            settings_values.RemoteEndpoint("tcp", "192.0.2.10", 8742),
        ),
        ("tcp://[::1]:8742", settings_values.RemoteEndpoint("tcp", "::1", 8742)),
        (
            "http://192.0.2.10:8742/rpc",
            settings_values.RemoteEndpoint("http", "192.0.2.10", 8742, "/rpc"),
        ),
    ],
)
def test_remote_endpoint_fallback_and_token_file(
    tmp_path: Path, raw: str, expected: settings_values.RemoteEndpoint
) -> None:
    tok = tmp_path / "remote.token"
    settings = load_text(
        tmp_path, f'[semantic]\nendpoint = "{raw}"\nfallback = "lexical"\ntoken_file = "{tok}"\n'
    )
    assert settings.endpoint.value is None
    assert settings.remote_endpoint.value == expected
    assert settings.fallback.value == "lexical"
    assert settings.token_file.value == tok


def test_remote_endpoint_env_overrides_and_socket_dir_isolation(tmp_path: Path) -> None:
    path = write(tmp_path / "c.toml", '[semantic]\nendpoint = "tcp://192.0.2.10:8742"\n')
    assert (
        load_semantic_settings(
            env_for(tmp_path, **{f"{P}CONFIG": str(path), f"{P}EMBED_SOCKET_DIR": str(tmp_path)})
        ).remote_endpoint.value
        is None
    )
    env = env_for(
        tmp_path,
        **{
            f"{P}EMBED_ENDPOINT": "http://127.0.0.1:9999",
            f"{P}EMBED_TOKEN": "tok-123",
            f"{P}SEMANTIC_FALLBACK": "lexical",
        },
    )
    overridden = load_semantic_settings(env)
    assert overridden.remote_endpoint.value is not None
    assert overridden.remote_endpoint.value.url == "http://127.0.0.1:9999"
    assert overridden.token.value == "tok-123"
    assert overridden.fallback.value == "lexical"
    with pytest.raises(SettingsError, match=r"semantic\.endpoint"):
        load_text(tmp_path, '[semantic]\nendpoint = "tcp://127.0.0.1:8742/badpath"\n')
