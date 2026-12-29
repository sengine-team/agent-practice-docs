"""Read the environment variables that decide semantic settings."""

from __future__ import annotations

import contextlib
import logging
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from agent_practice_docs.semantic.settings_values import Mode

logger = logging.getLogger(__name__)

_PREFIX = "AGENT_PRACTICE_DOCS_"
CONFIG_VAR = f"{_PREFIX}CONFIG"

DISABLE_VAR = f"{_PREFIX}DISABLE_SEMANTIC"
MODE_VAR = f"{_PREFIX}SEMANTIC_MODE"
FALLBACK_VAR = f"{_PREFIX}SEMANTIC_FALLBACK"
DEVICE_VAR = f"{_PREFIX}EMBED_DEVICE"
SOCKET_DIR_VAR = f"{_PREFIX}EMBED_SOCKET_DIR"
SOCKET_ID_VAR = f"{_PREFIX}EMBED_SOCKET_ID"
ENDPOINT_VAR = f"{_PREFIX}EMBED_ENDPOINT"
TOKEN_FILE_VAR = f"{_PREFIX}EMBED_TOKEN_FILE"
TOKEN_VAR = f"{_PREFIX}EMBED_TOKEN"
CONNECT_ONLY_VAR = f"{_PREFIX}EMBED_CONNECT_ONLY"
IDLE_VAR = f"{_PREFIX}EMBED_MODEL_IDLE_SEC"
_DOCUMENT_BATCH_VAR = f"{_PREFIX}EMBED_DOCUMENT_BATCH_SIZE"
RELEVANT_VARS = (
    CONFIG_VAR,
    "XDG_CONFIG_HOME",
    "HOME",
    DISABLE_VAR,
    MODE_VAR,
    FALLBACK_VAR,
    DEVICE_VAR,
    SOCKET_DIR_VAR,
    SOCKET_ID_VAR,
    ENDPOINT_VAR,
    TOKEN_FILE_VAR,
    TOKEN_VAR,
    CONNECT_ONLY_VAR,
    IDLE_VAR,
)

CONTROL_CHARS = re.compile(r"[\x00-\x1F\x7F]")
_ENV_MODES: dict[str, tuple[Mode, bool]] = {
    "daemon": ("shared", True),
    "auto": ("shared", False),
    "inproc": ("inproc", False),
    "disabled": ("lexical", False),
}


def clean(environ: Mapping[str, str], name: str) -> str:
    return environ.get(name, "").strip()


def home_dir(environ: Mapping[str, str]) -> Path | None:
    if home := clean(environ, "HOME"):
        return Path(home)
    with contextlib.suppress(RuntimeError, KeyError):
        return Path.home()
    return None


def parse_token_file(raw: str, environ: Mapping[str, str] | None = None) -> Path | None:
    cleaned = raw.strip()
    if cleaned == "~" or cleaned.startswith("~/"):
        home = home_dir(os.environ if environ is None else environ)
        expanded = None if home is None else (home if cleaned == "~" else home / cleaned[2:])
    else:
        expanded = Path(cleaned) if cleaned else None
    return expanded if expanded is not None and expanded.is_absolute() else None


def mode(environ: Mapping[str, str]) -> tuple[Mode, str, bool] | None:
    """Return ``(mode, variable, daemon_forced)`` when a variable decides the mode."""
    if environ.get(DISABLE_VAR) == "1":
        return "lexical", DISABLE_VAR, False
    found = _ENV_MODES.get(clean(environ, MODE_VAR).lower())
    return None if found is None else (found[0], MODE_VAR, found[1])


def idle_sec(environ: Mapping[str, str]) -> float | None:
    raw = clean(environ, IDLE_VAR)
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning(
            "unparseable %s=%r ignored; unload_after comes from the settings file or the default",
            IDLE_VAR,
            raw,
        )
        return None


def document_batch_limit() -> int | None:
    raw_limit = os.environ.get(_DOCUMENT_BATCH_VAR)
    document_limit = int(raw_limit) if raw_limit is not None else None
    if document_limit is not None and document_limit <= 0:
        raise ValueError(f"{_DOCUMENT_BATCH_VAR} must be a positive integer")
    return document_limit
