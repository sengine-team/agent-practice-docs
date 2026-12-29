"""The semantic settings, the values they hold, and how each value is written."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from pathlib import Path

DEFAULT_UNLOAD_SEC = 900.0
_DURATION = re.compile(r"(\d+(?:\.\d+)?)([smh])")
_ASCII_VISIBLE = re.compile(r"^[\x21-\x7E]+$")
_UNIT_SECONDS = {"s": 1.0, "m": 60.0, "h": 3600.0}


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


DEVICES: dict[str, Device] = {"auto": "auto", "cpu": "cpu", "cuda": "cuda"}


FALLBACKS: dict[str, Fallback] = {"local": "local", "lexical": "lexical"}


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
