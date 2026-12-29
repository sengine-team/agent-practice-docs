"""Resolve semantic-search settings from environment variables, the machine file and defaults.

Reads the first existing file among ``AGENT_PRACTICE_DOCS_CONFIG``,
``${XDG_CONFIG_HOME:-~/.config}/agent-practice-docs/config.toml`` and
``/etc/agent-practice-docs/config.toml`` (no merging). Stdlib-only so clients load it cold.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import settings_environment, settings_file
from agent_practice_docs.semantic.settings_values import (
    DEFAULT_UNLOAD_SEC,
    DEVICES,
    FALLBACKS,
    RemoteEndpoint,
    SemanticSettings,
    Setting,
    SettingsError,
    Start,
    parse_remote_endpoint,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)


UNKNOWN_USER_FILE = "the user settings file (home directory unknown)"


def settings_file_label(settings: SemanticSettings) -> str:
    """Name the file a user should edit: the one in effect, else the user lookup path."""
    if settings.file is not None:
        return str(settings.file)
    if settings.user_file is not None:
        return str(settings.user_file)
    return UNKNOWN_USER_FILE


def _pick[T](value: T | None, var: str, from_file: T | None, default: T) -> Setting[T]:
    if value is not None:
        return Setting(value, "environment", var)
    if from_file is not None:
        return Setting(from_file, "file")
    return Setting(default, "default")


def _resolve_endpoints(
    environ: Mapping[str, str], values: settings_file.FileValues
) -> tuple[
    Setting[Path | None],
    Setting[RemoteEndpoint | None],
    tuple[str, ...],
]:
    unset_path: Setting[Path | None] = Setting(None, "default")
    unset_remote: Setting[RemoteEndpoint | None] = Setting(None, "default")
    socket_vars = tuple(
        name
        for name in (settings_environment.SOCKET_DIR_VAR, settings_environment.SOCKET_ID_VAR)
        if settings_environment.clean(environ, name)
    )
    raw_env = settings_environment.clean(environ, settings_environment.ENDPOINT_VAR)
    if raw_env == "auto" or (raw_env.startswith("unix:///") and raw_env != "unix:///"):
        unix = None if raw_env == "auto" else Path(raw_env.removeprefix("unix://"))
        return (
            Setting(unix, "environment", settings_environment.ENDPOINT_VAR),
            unset_remote,
            (settings_environment.ENDPOINT_VAR, *socket_vars),
        )
    if raw_env:
        if (remote := parse_remote_endpoint(raw_env)) is not None:
            return (
                unset_path,
                Setting(remote, "environment", settings_environment.ENDPOINT_VAR),
                socket_vars,
            )
        logger.warning(
            "unparseable %s=%r ignored; endpoint comes from file or default",
            settings_environment.ENDPOINT_VAR,
            raw_env,
        )
    if socket_vars:
        return (
            Setting(None, "environment", socket_vars[0]),
            unset_remote,
            socket_vars,
        )
    if values.remote_endpoint is not None:
        return unset_path, Setting(values.remote_endpoint, "file"), ()
    if values.endpoint is not None:
        return Setting(values.endpoint, "file"), unset_remote, ()
    return unset_path, unset_remote, ()


def _resolve(
    environ: Mapping[str, str], file: Path | None, user_file: Path | None
) -> SemanticSettings:
    values = (
        settings_file.read_file(file, environ) if file is not None else settings_file.FileValues()
    )
    env_mode = settings_environment.mode(environ)
    endpoint, remote_endpoint, endpoint_variables = _resolve_endpoints(environ, values)
    start_val: Start | None = (
        "never" if environ.get(settings_environment.CONNECT_ONLY_VAR) == "1" else None
    )
    token_raw = settings_environment.clean(environ, settings_environment.TOKEN_VAR)
    if settings_environment.CONTROL_CHARS.search(token_raw):
        token_raw = ""
    return SemanticSettings(
        mode=_pick(
            env_mode[0] if env_mode else None,
            env_mode[1] if env_mode else "",
            values.mode,
            "shared",
        ),
        daemon_forced=env_mode is not None and env_mode[2],
        device=_pick(
            DEVICES.get(
                settings_environment.clean(environ, settings_environment.DEVICE_VAR).lower()
            ),
            settings_environment.DEVICE_VAR,
            values.device,
            "auto",
        ),
        endpoint=endpoint,
        endpoint_variables=endpoint_variables,
        start=_pick(start_val, settings_environment.CONNECT_ONLY_VAR, values.start, "auto"),
        unload_after_sec=_pick(
            settings_environment.idle_sec(environ),
            settings_environment.IDLE_VAR,
            values.unload_after_sec,
            DEFAULT_UNLOAD_SEC,
        ),
        inproc_fallback=settings_environment.clean(
            environ, settings_environment.FALLBACK_VAR
        ).lower()
        == "inproc",
        file=file,
        user_file=user_file,
        remote_endpoint=remote_endpoint,
        fallback=_pick(
            FALLBACKS.get(
                settings_environment.clean(environ, settings_environment.FALLBACK_VAR).lower()
            ),
            settings_environment.FALLBACK_VAR,
            values.fallback,
            "local",
        ),
        token_file=_pick(
            settings_environment.parse_token_file(
                settings_environment.clean(environ, settings_environment.TOKEN_FILE_VAR), environ
            ),
            settings_environment.TOKEN_FILE_VAR,
            values.token_file,
            None,
        ),
        token=Setting(token_raw, "environment", settings_environment.TOKEN_VAR)
        if token_raw
        else Setting(None, "default"),
    )


type _CacheKey = tuple[tuple[str, ...], Path, Path | None, Path | None, int, int]
_CACHE: dict[_CacheKey, SemanticSettings] = {}


def load_semantic_settings(
    environ: Mapping[str, str] | None = None,
) -> SemanticSettings:
    """Resolve settings from *environ* (default ``os.environ``), the file in effect and defaults.

    Results are cached on the relevant variables plus the file's path, modification time and
    size, so editing the file takes effect on the next call.
    """
    env = os.environ if environ is None else environ
    file, user_file = settings_file.locate(env)
    mtime_ns = size = -1
    if file is not None:
        try:
            info = file.stat()
        except OSError as error:
            raise SettingsError(f"{file}: cannot read settings file: {error}") from error
        mtime_ns, size = info.st_mtime_ns, info.st_size
    key: _CacheKey = (
        tuple(env.get(name, "") for name in settings_environment.RELEVANT_VARS),
        settings_file.SYSTEM_SETTINGS_PATH,
        user_file,
        file,
        mtime_ns,
        size,
    )
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    resolved = _resolve(env, file, user_file)
    _CACHE[key] = resolved
    return resolved


_WARNED_ERRORS: set[str] = set()


def load_search_settings(
    environ: Mapping[str, str] | None = None,
) -> SemanticSettings:
    """Resolve settings for search, falling back to lexical mode when the file is invalid.

    Search, ``status`` and ``reindex`` keep working with a broken settings file: the mode
    becomes ``lexical`` and ``error`` holds the message ``load_semantic_settings`` raised. Every
    other value comes from the environment and the defaults. Each distinct message is logged
    once per process. Daemon control and ``config show`` keep the strict loader.
    """
    env = os.environ if environ is None else environ
    try:
        return load_semantic_settings(env)
    except SettingsError as error:
        message = str(error)
    explicit = settings_environment.clean(env, settings_environment.CONFIG_VAR)
    user_file = settings_file.user_file_path(env)
    file = Path(explicit).absolute() if explicit else settings_file.first_present(user_file)
    if message not in _WARNED_ERRORS:
        _WARNED_ERRORS.add(message)
        logger.warning(
            "%s; semantic search is lexical-only until %s is fixed",
            message,
            file or UNKNOWN_USER_FILE,
        )
    fallback = _resolve(env, None, user_file)
    return replace(
        fallback,
        mode=Setting("lexical", "file"),
        daemon_forced=False,
        file=file,
        error=message,
    )
