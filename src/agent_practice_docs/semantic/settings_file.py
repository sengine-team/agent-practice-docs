"""Find and read the semantic settings file."""

from __future__ import annotations

import errno
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import settings_environment
from agent_practice_docs.semantic.settings_values import (
    DEVICES,
    FALLBACKS,
    Device,
    Fallback,
    Mode,
    RemoteEndpoint,
    SettingsError,
    Start,
    parse_duration,
    parse_remote_endpoint,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

SYSTEM_SETTINGS_PATH = Path("/etc/agent-practice-docs/config.toml")
_FILE_KEYS = frozenset(
    {"mode", "device", "endpoint", "start", "unload_after", "fallback", "token_file"}
)


_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR})


@dataclass(frozen=True)
class FileValues:
    mode: Mode | None = None
    device: Device | None = None
    endpoint: Path | None = None
    start: Start | None = None
    unload_after_sec: float | None = None
    remote_endpoint: RemoteEndpoint | None = None
    fallback: Fallback | None = None
    token_file: Path | None = None


def user_file_path(environ: Mapping[str, str]) -> Path | None:
    xdg = settings_environment.clean(environ, "XDG_CONFIG_HOME")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else None
    if base is None:
        home = settings_environment.home_dir(environ)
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


def locate(environ: Mapping[str, str]) -> tuple[Path | None, Path | None]:
    """Return the file in effect (or ``None``) and the user lookup path (``None`` if unknown)."""
    user_file = user_file_path(environ)
    explicit = settings_environment.clean(environ, settings_environment.CONFIG_VAR)
    if explicit:
        path = Path(explicit).absolute()
        if not _exists(path):
            raise SettingsError(
                f"{settings_environment.CONFIG_VAR} points at {path}, which does not exist"
            )
        return path, user_file
    candidates = (SYSTEM_SETTINGS_PATH,) if user_file is None else (user_file, SYSTEM_SETTINGS_PATH)
    for candidate in candidates:
        if _exists(candidate):
            return candidate, user_file
    return None, user_file


_MODES: dict[str, Mode] = {
    "shared": "shared",
    "inproc": "inproc",
    "lexical": "lexical",
}


_STARTS: dict[str, Start] = {"auto": "auto", "never": "never"}


_ENDPOINT_EXPECTED = "auto, unix:///absolute/path.sock, tcp://host:port or http://host:port"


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


def read_file(path: Path, environ: Mapping[str, str] | None = None) -> FileValues:
    table = _semantic_table(path)
    mode = _choice(path, table, "mode", _MODES, "shared, inproc or lexical")
    device = _choice(path, table, "device", DEVICES, "auto, cpu or cuda")
    start = _choice(path, table, "start", _STARTS, "auto or never")
    unload = _parsed(
        path,
        table,
        "unload_after",
        parse_duration,
        "a duration such as 90s, 15m or 2h, or never",
    )
    endpoint, remote_endpoint = _file_endpoint(path, _text(path, table, "endpoint"))
    fallback = _choice(path, table, "fallback", FALLBACKS, "local or lexical")
    token_file = _parsed(
        path,
        table,
        "token_file",
        lambda r: settings_environment.parse_token_file(r, environ),
        "an absolute file path",
    )
    return FileValues(mode, device, endpoint, start, unload, remote_endpoint, fallback, token_file)


def first_present(user_file: Path | None) -> Path | None:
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
