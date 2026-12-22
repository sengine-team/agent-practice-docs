"""Resolve semantic-search settings from environment variables, the machine file and defaults.

Reads the first existing file among ``AGENT_PRACTICE_DOCS_CONFIG``,
``${XDG_CONFIG_HOME:-~/.config}/agent-practice-docs/config.toml`` and
``/etc/agent-practice-docs/config.toml`` (no merging). Stdlib-only so clients load it cold.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

logger = logging.getLogger(__name__)

SYSTEM_SETTINGS_PATH = Path("/etc/agent-practice-docs/config.toml")

_PREFIX = "AGENT_PRACTICE_DOCS_"
_CONFIG_VAR = f"{_PREFIX}CONFIG"
_DISABLE_VAR = f"{_PREFIX}DISABLE_SEMANTIC"
_MODE_VAR = f"{_PREFIX}SEMANTIC_MODE"
_FALLBACK_VAR = f"{_PREFIX}SEMANTIC_FALLBACK"
_DEVICE_VAR = f"{_PREFIX}EMBED_DEVICE"
_SOCKET_DIR_VAR = f"{_PREFIX}EMBED_SOCKET_DIR"
_SOCKET_ID_VAR = f"{_PREFIX}EMBED_SOCKET_ID"
_ENDPOINT_VAR = f"{_PREFIX}EMBED_ENDPOINT"
_TOKEN_FILE_VAR = f"{_PREFIX}EMBED_TOKEN_FILE"
_TOKEN_VAR = f"{_PREFIX}EMBED_TOKEN"
_CONNECT_ONLY_VAR = f"{_PREFIX}EMBED_CONNECT_ONLY"
_IDLE_VAR = f"{_PREFIX}EMBED_MODEL_IDLE_SEC"

_RELEVANT_VARS = (
    _CONFIG_VAR,
    "XDG_CONFIG_HOME",
    "HOME",
    _DISABLE_VAR,
    _MODE_VAR,
    _FALLBACK_VAR,
    _DEVICE_VAR,
    _SOCKET_DIR_VAR,
    _SOCKET_ID_VAR,
    _ENDPOINT_VAR,
    _TOKEN_FILE_VAR,
    _TOKEN_VAR,
    _CONNECT_ONLY_VAR,
    _IDLE_VAR,
)

DEFAULT_UNLOAD_SEC = 900.0
_DURATION = re.compile(r"(\d+(?:\.\d+)?)([smh])")
_ASCII_VISIBLE = re.compile(r"^[\x21-\x7E]+$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1F\x7F]")
_UNIT_SECONDS = {"s": 1.0, "m": 60.0, "h": 3600.0}
_FILE_KEYS = frozenset(
    {"mode", "device", "endpoint", "start", "unload_after", "fallback", "token_file"}
)
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR})
UNKNOWN_USER_FILE = "the user settings file (home directory unknown)"

type Mode = Literal["shared", "inproc", "lexical"]
type Device = Literal["auto", "cpu", "cuda"]
type Start = Literal["auto", "never"]
type Fallback = Literal["local", "lexical"]
type RemoteScheme = Literal["tcp", "http"]
type Source = Literal["environment", "file", "default"]


@dataclass(frozen=True, slots=True)
class RemoteEndpoint:
    """Parsed ``tcp://host:port`` or ``http://host:port[/path]`` remote daemon endpoint."""

    scheme: RemoteScheme
    host: str
    port: int
    path: str = "/"

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        suffix = self.path if self.scheme == "http" and self.path != "/" else ""
        return f"{self.scheme}://{host}:{self.port}{suffix}"


class SettingsError(ValueError):
    """The settings file is unreadable or holds an unknown key or an invalid value."""


@dataclass(frozen=True)
class Setting[T]:
    """One resolved value, where it came from, and the variable that set it."""

    value: T
    source: Source
    variable: str | None = None


@dataclass(frozen=True)
class SemanticSettings:
    """Effective semantic settings for one process."""

    mode: Setting[Mode]
    daemon_forced: bool
    device: Setting[Device]
    endpoint: Setting[Path | None]
    endpoint_variables: tuple[str, ...]
    start: Setting[Start]
    unload_after_sec: Setting[float]
    inproc_fallback: bool
    file: Path | None
    user_file: Path | None
    error: str | None = None
    """Why the settings file was ignored; set only by ``load_search_settings``."""
    remote_endpoint: Setting[RemoteEndpoint | None] = Setting(None, "default")
    fallback: Setting[Fallback] = Setting("local", "default")
    token_file: Setting[Path | None] = Setting(None, "default")
    token: Setting[str | None] = Setting(None, "default")

    @property
    def daemon_owned_elsewhere(self) -> bool:
        """``start = "never"`` or an explicit endpoint: only the daemon's owner may stop it."""
        return self.start.value == "never" or self.endpoint.value is not None

    def overrides(self) -> list[tuple[str, str]]:
        """Return ``(key, variable)`` for each setting an environment variable decided."""
        entries = (
            ("mode", self.mode.variable),
            ("device", self.device.variable),
            ("start", self.start.variable),
            ("unload_after", self.unload_after_sec.variable),
            ("fallback", self.fallback.variable),
            ("token_file", self.token_file.variable),
            ("token", self.token.variable),
            ("endpoint", self.remote_endpoint.variable),
        )
        pairs = [(key, var) for key, var in entries if var is not None]
        pairs.extend(("endpoint", name) for name in self.endpoint_variables)
        return pairs


@dataclass(frozen=True)
class _FileValues:
    mode: Mode | None = None
    device: Device | None = None
    endpoint: Path | None = None
    start: Start | None = None
    unload_after_sec: float | None = None
    remote_endpoint: RemoteEndpoint | None = None
    fallback: Fallback | None = None
    token_file: Path | None = None


def _clean(environ: Mapping[str, str], name: str) -> str:
    return environ.get(name, "").strip()


def _home_dir(environ: Mapping[str, str]) -> Path | None:
    if home := _clean(environ, "HOME"):
        return Path(home)
    with contextlib.suppress(RuntimeError, KeyError):
        return Path.home()
    return None


def _user_file(environ: Mapping[str, str]) -> Path | None:
    xdg = _clean(environ, "XDG_CONFIG_HOME")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else None
    if base is None:
        home = _home_dir(environ)
        base = None if home is None else home / ".config"
    return None if base is None else base / "agent-practice-docs" / "config.toml"


def _exists(path: Path) -> bool:
    """Whether *path* exists; only a missing entry counts as absent.

    ``Path.exists`` also answers ``False`` when a parent directory cannot be searched, which
    would silently skip a file the user did write. Any error other than ENOENT or ENOTDIR is a
    ``SettingsError`` that names the path.
    """
    try:
        path.stat()
    except OSError as error:
        if error.errno in _ABSENT_ERRNOS:
            return False
        raise SettingsError(f"{path}: cannot read settings file: {error}") from error
    return True


def _locate(environ: Mapping[str, str]) -> tuple[Path | None, Path | None]:
    """Return the file in effect (or ``None``) and the user lookup path (``None`` if unknown)."""
    user_file = _user_file(environ)
    explicit = _clean(environ, _CONFIG_VAR)
    if explicit:
        path = Path(explicit).absolute()
        if not _exists(path):
            raise SettingsError(f"{_CONFIG_VAR} points at {path}, which does not exist")
        return path, user_file
    candidates = (SYSTEM_SETTINGS_PATH,) if user_file is None else (user_file, SYSTEM_SETTINGS_PATH)
    for candidate in candidates:
        if _exists(candidate):
            return candidate, user_file
    return None, user_file


def settings_file_label(settings: SemanticSettings) -> str:
    """Name the file a user should edit: the one in effect, else the user lookup path."""
    if settings.file is not None:
        return str(settings.file)
    if settings.user_file is not None:
        return str(settings.user_file)
    return UNKNOWN_USER_FILE


def parse_duration(raw: str) -> float | None:
    """Parse ``90s``, ``15m``, ``2h`` or ``never`` into seconds; ``None`` when invalid.

    ``never`` yields ``0.0``, matching how the idle variable keeps the model resident.
    """
    text = raw.strip()
    if text == "never":
        return 0.0
    found = _DURATION.fullmatch(text)
    if found is None:
        return None
    seconds = float(found.group(1)) * _UNIT_SECONDS[found.group(2)]
    return seconds if seconds > 0 else None


def format_duration(seconds: float) -> str:
    """Render seconds as the file writes them: ``15m``, ``90s``, ``2h``; ``0`` is ``never``."""
    if seconds <= 0:
        return "never"
    for unit, size in (("h", 3600.0), ("m", 60.0)):
        if seconds % size == 0:
            return f"{seconds / size:g}{unit}"
    return f"{seconds:g}s"


_MODES: dict[str, Mode] = {"shared": "shared", "inproc": "inproc", "lexical": "lexical"}
_DEVICES: dict[str, Device] = {"auto": "auto", "cpu": "cpu", "cuda": "cuda"}
_STARTS: dict[str, Start] = {"auto": "auto", "never": "never"}
_FALLBACKS: dict[str, Fallback] = {"local": "local", "lexical": "lexical"}
_ENDPOINT_EXPECTED = "auto, unix:///absolute/path.sock, tcp://host:port or http://host:port"


def _parse_token_file(raw: str, environ: Mapping[str, str] | None = None) -> Path | None:
    cleaned = raw.strip()
    if cleaned == "~" or cleaned.startswith("~/"):
        home = _home_dir(os.environ if environ is None else environ)
        expanded = None if home is None else (home if cleaned == "~" else home / cleaned[2:])
    else:
        expanded = Path(cleaned) if cleaned else None
    return expanded if expanded is not None and expanded.is_absolute() else None


def parse_remote_endpoint(raw: str) -> RemoteEndpoint | None:
    if not _ASCII_VISIBLE.fullmatch(raw):
        return None
    parsed = urlsplit(raw)
    if parsed.scheme not in {"tcp", "http"} or any(
        (parsed.username, parsed.password, parsed.query, parsed.fragment)
    ):
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    host = parsed.hostname
    if not host or port is None or not (1 <= port <= 65535):
        return None
    if parsed.scheme == "tcp" and parsed.path not in {"", "/"}:
        return None
    scheme: RemoteScheme = "tcp" if parsed.scheme == "tcp" else "http"
    return RemoteEndpoint(scheme, host, port, parsed.path or "/")


def _semantic_table(path: Path) -> dict[str, object]:
    """Read *path* and return its ``[semantic]`` table, rejecting unknown tables and keys."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise SettingsError(f"{path}: cannot read settings file: {error}") from error
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(f"{path}: invalid TOML: {error}") from error
    unknown_tables = sorted(key for key in data if key != "semantic")
    if unknown_tables:
        raise SettingsError(f"{path}: unknown table [{unknown_tables[0]}]")
    section: object = data.get("semantic", {})
    if not isinstance(section, dict):
        raise SettingsError(f"{path}: semantic must be a table")
    table: dict[str, object] = data.get("semantic", {})
    for key in table:
        if key not in _FILE_KEYS:
            raise SettingsError(f"{path}: unknown key semantic.{key}")
    return table


def _invalid(path: Path, key: str, value: str, expected: str) -> SettingsError:
    return SettingsError(f"{path}: invalid value {value!r} for semantic.{key}; expected {expected}")


def _text(path: Path, table: Mapping[str, object], key: str) -> str | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise SettingsError(f"{path}: semantic.{key} must be a string")
    return value


def _parsed[T](
    path: Path,
    table: Mapping[str, object],
    key: str,
    parse: Callable[[str], T | None],
    expected: str,
) -> T | None:
    """Parse ``semantic.<key>`` when it is set; raise when the value is not one *parse* knows."""
    raw = _text(path, table, key)
    if raw is None:
        return None
    value = parse(raw)
    if value is None:
        raise _invalid(path, key, raw, expected)
    return value


def _file_endpoint(path: Path, raw: str | None) -> tuple[Path | None, RemoteEndpoint | None]:
    if raw is None or raw == "auto":
        return None, None
    if raw.startswith("https://"):
        raise SettingsError(
            f"{path}: semantic.endpoint {raw!r}: TLS remote endpoints are not supported yet"
        )
    if raw.startswith(("tcp://", "http://")):
        if (remote := parse_remote_endpoint(raw)) is not None:
            return None, remote
        raise _invalid(path, "endpoint", raw, _ENDPOINT_EXPECTED)
    if raw.startswith("unix:///") and raw != "unix:///":
        return Path(raw.removeprefix("unix://")), None
    raise _invalid(path, "endpoint", raw, _ENDPOINT_EXPECTED)


def _choice[T](
    path: Path, table: Mapping[str, object], key: str, mapping: Mapping[str, T], expected: str
) -> T | None:
    raw = _text(path, table, key)
    if raw is None:
        return None
    if raw in mapping:
        return mapping[raw]
    raise _invalid(path, key, raw, expected)


def _read_file(path: Path, environ: Mapping[str, str] | None = None) -> _FileValues:
    table = _semantic_table(path)
    mode = _choice(path, table, "mode", _MODES, "shared, inproc or lexical")
    device = _choice(path, table, "device", _DEVICES, "auto, cpu or cuda")
    start = _choice(path, table, "start", _STARTS, "auto or never")
    unload = _parsed(
        path, table, "unload_after", parse_duration, "a duration such as 90s, 15m or 2h, or never"
    )
    endpoint, remote_endpoint = _file_endpoint(path, _text(path, table, "endpoint"))
    fallback = _choice(path, table, "fallback", _FALLBACKS, "local or lexical")
    token_file = _parsed(
        path, table, "token_file", lambda r: _parse_token_file(r, environ), "an absolute file path"
    )
    return _FileValues(mode, device, endpoint, start, unload, remote_endpoint, fallback, token_file)


_ENV_MODES: dict[str, tuple[Mode, bool]] = {
    "daemon": ("shared", True),
    "auto": ("shared", False),
    "inproc": ("inproc", False),
    "disabled": ("lexical", False),
}


def _env_mode(environ: Mapping[str, str]) -> tuple[Mode, str, bool] | None:
    """Return ``(mode, variable, daemon_forced)`` when a variable decides the mode."""
    if environ.get(_DISABLE_VAR) == "1":
        return "lexical", _DISABLE_VAR, False
    found = _ENV_MODES.get(_clean(environ, _MODE_VAR).lower())
    return None if found is None else (found[0], _MODE_VAR, found[1])


def _env_idle(environ: Mapping[str, str]) -> float | None:
    raw = _clean(environ, _IDLE_VAR)
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning(
            "unparseable %s=%r ignored; unload_after comes from the settings file or the default",
            _IDLE_VAR,
            raw,
        )
        return None


def _pick[T](value: T | None, var: str, from_file: T | None, default: T) -> Setting[T]:
    if value is not None:
        return Setting(value, "environment", var)
    if from_file is not None:
        return Setting(from_file, "file")
    return Setting(default, "default")


def _resolve_endpoints(
    environ: Mapping[str, str], values: _FileValues
) -> tuple[Setting[Path | None], Setting[RemoteEndpoint | None], tuple[str, ...]]:
    unset_path: Setting[Path | None] = Setting(None, "default")
    unset_remote: Setting[RemoteEndpoint | None] = Setting(None, "default")
    socket_vars = tuple(name for name in (_SOCKET_DIR_VAR, _SOCKET_ID_VAR) if _clean(environ, name))
    raw_env = _clean(environ, _ENDPOINT_VAR)
    if raw_env == "auto" or (raw_env.startswith("unix:///") and raw_env != "unix:///"):
        unix = None if raw_env == "auto" else Path(raw_env.removeprefix("unix://"))
        return (
            Setting(unix, "environment", _ENDPOINT_VAR),
            unset_remote,
            (_ENDPOINT_VAR, *socket_vars),
        )
    if raw_env:
        if (remote := parse_remote_endpoint(raw_env)) is not None:
            return unset_path, Setting(remote, "environment", _ENDPOINT_VAR), socket_vars
        logger.warning(
            "unparseable %s=%r ignored; endpoint comes from file or default", _ENDPOINT_VAR, raw_env
        )
    if socket_vars:
        return Setting(None, "environment", socket_vars[0]), unset_remote, socket_vars
    if values.remote_endpoint is not None:
        return unset_path, Setting(values.remote_endpoint, "file"), ()
    if values.endpoint is not None:
        return Setting(values.endpoint, "file"), unset_remote, ()
    return unset_path, unset_remote, ()


def _resolve(
    environ: Mapping[str, str], file: Path | None, user_file: Path | None
) -> SemanticSettings:
    values = _read_file(file, environ) if file is not None else _FileValues()
    env_mode = _env_mode(environ)
    endpoint, remote_endpoint, endpoint_variables = _resolve_endpoints(environ, values)
    start_val: Start | None = "never" if environ.get(_CONNECT_ONLY_VAR) == "1" else None
    token_raw = _clean(environ, _TOKEN_VAR)
    if _CONTROL_CHARS.search(token_raw):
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
            _DEVICES.get(_clean(environ, _DEVICE_VAR).lower()), _DEVICE_VAR, values.device, "auto"
        ),
        endpoint=endpoint,
        endpoint_variables=endpoint_variables,
        start=_pick(start_val, _CONNECT_ONLY_VAR, values.start, "auto"),
        unload_after_sec=_pick(
            _env_idle(environ), _IDLE_VAR, values.unload_after_sec, DEFAULT_UNLOAD_SEC
        ),
        inproc_fallback=_clean(environ, _FALLBACK_VAR).lower() == "inproc",
        file=file,
        user_file=user_file,
        remote_endpoint=remote_endpoint,
        fallback=_pick(
            _FALLBACKS.get(_clean(environ, _FALLBACK_VAR).lower()),
            _FALLBACK_VAR,
            values.fallback,
            "local",
        ),
        token_file=_pick(
            _parse_token_file(_clean(environ, _TOKEN_FILE_VAR), environ),
            _TOKEN_FILE_VAR,
            values.token_file,
            None,
        ),
        token=Setting(token_raw, "environment", _TOKEN_VAR)
        if token_raw
        else Setting(None, "default"),
    )


type _CacheKey = tuple[tuple[str, ...], Path, Path | None, Path | None, int, int]
_CACHE: dict[_CacheKey, SemanticSettings] = {}


def load_semantic_settings(environ: Mapping[str, str] | None = None) -> SemanticSettings:
    """Resolve settings from *environ* (default ``os.environ``), the file in effect and defaults.

    Results are cached on the relevant variables plus the file's path, modification time and
    size, so editing the file takes effect on the next call.
    """
    env = os.environ if environ is None else environ
    file, user_file = _locate(env)
    mtime_ns = size = -1
    if file is not None:
        try:
            info = file.stat()
        except OSError as error:
            raise SettingsError(f"{file}: cannot read settings file: {error}") from error
        mtime_ns, size = info.st_mtime_ns, info.st_size
    key: _CacheKey = (
        tuple(env.get(name, "") for name in _RELEVANT_VARS),
        SYSTEM_SETTINGS_PATH,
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


def document_batch_limit() -> int | None:
    raw_limit = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE")
    document_limit = int(raw_limit) if raw_limit is not None else None
    if document_limit is not None and document_limit <= 0:
        raise ValueError("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE must be a positive integer")
    return document_limit


def load_search_settings(environ: Mapping[str, str] | None = None) -> SemanticSettings:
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
    explicit = _clean(env, _CONFIG_VAR)
    user_file = _user_file(env)
    file = Path(explicit).absolute() if explicit else _first_present(user_file)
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


def _first_present(user_file: Path | None) -> Path | None:
    """The file lookup would pick, treating any path that cannot be checked as present."""
    for candidate in (user_file, SYSTEM_SETTINGS_PATH):
        if candidate is None:
            continue
        try:
            candidate.stat()
        except OSError as error:
            if error.errno in _ABSENT_ERRNOS:
                continue
        return candidate
    return None
