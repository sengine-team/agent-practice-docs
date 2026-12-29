"""Decide where embeddings are computed: by the shared daemon, in this process, or nowhere."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Literal, TypedDict

from agent_practice_docs.semantic import daemon_connect
from agent_practice_docs.semantic.daemon_client import startup
from agent_practice_docs.semantic.settings import load_search_settings

if TYPE_CHECKING:
    from agent_practice_docs.semantic.settings_values import SemanticSettings

type ServingMode = Literal["daemon", "disabled", "inproc"]

NO_IPC_REASON = (
    "semantic daemon IPC is unavailable on this platform (no Unix socket peer credentials, "
    'as on macOS), so shared mode cannot run; set mode = "inproc" in the settings file to '
    "load the model in-process"
)


class SemanticDaemonError(RuntimeError):
    """Raised when forced semantic daemon mode cannot satisfy the embed contract."""


class SemanticOverride(TypedDict):
    """One setting that an environment variable decided instead of the machine file."""

    key: str
    variable: str


class SemanticSearchConfiguration(TypedDict):
    """Configured intent for the semantic component of default search."""

    semantic_search_configured: bool
    semantic_search_backend: Literal["hybrid", "lexical"]
    semantic_mode: Literal["auto", "daemon", "inproc", "disabled"]
    semantic_connect_only: bool
    semantic_device_policy: str
    semantic_settings_source: str | None
    semantic_overrides: list[SemanticOverride]
    semantic_settings_error: str | None


def serving_mode(*, fell_back_in_process: bool) -> ServingMode:
    """Route calls by the settings: ``lexical`` is disabled, ``shared`` goes through the daemon.

    Shared mode never answers ``inproc`` on its own account. The one exception is a process that
    already fell back under ``SEMANTIC_FALLBACK=inproc``. On a platform without daemon IPC, such
    as macOS without ``SO_PEERCRED``, shared mode answers ``disabled`` so no embedding call ever
    reaches the daemon client.
    """
    settings = load_search_settings()
    if settings.mode.value == "lexical":
        return "disabled"
    if settings.daemon_forced:
        # Forced daemon mode never honors the fallback: it must fail loudly.
        if lacks_daemon_ipc(settings):
            raise SemanticDaemonError(
                "agent-practice-docs semantic daemon IPC is unavailable on this platform; "
                "set AGENT_PRACTICE_DOCS_SEMANTIC_MODE=inproc or AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1"
            )
        return "daemon"
    if _runs_in_process(settings) or fell_back_in_process:
        return "inproc"
    if lacks_daemon_ipc(settings):
        return "inproc" if settings.inproc_fallback else "disabled"
    return "daemon"


def _runs_in_process(settings: SemanticSettings) -> bool:
    """In-process mode is set, or this process is the daemon itself."""
    return (
        settings.mode.value == "inproc" or os.environ.get("AGENT_PRACTICE_DOCS_EMBED_DAEMON") == "1"
    )


def lacks_daemon_ipc(settings: SemanticSettings) -> bool:
    """Whether the daemon would be local and this platform cannot reach a local daemon."""
    return settings.remote_endpoint.value is None and not daemon_connect.daemon_ipc_supported()


def platform_disabled_reason() -> str | None:
    """Why shared mode is off on this platform, or ``None`` when the settings disabled it."""
    return None if load_search_settings().mode.value == "lexical" else NO_IPC_REASON


def daemon_mode_forced() -> bool:
    return load_search_settings().daemon_forced


def semantic_search_configuration() -> SemanticSearchConfiguration:
    """Return configured default-search intent without touching semantic runtime state."""
    settings = load_search_settings()
    configured = settings.mode.value != "lexical"
    return {
        "semantic_search_configured": configured,
        "semantic_search_backend": "hybrid" if configured else "lexical",
        "semantic_mode": _configured_mode(settings),
        # The same predicate the daemon client acts on: start never, an explicit endpoint, or
        # an install without the semantic extra.
        "semantic_connect_only": startup.connect_only(settings),
        "semantic_device_policy": settings.device.value,
        "semantic_settings_source": None if settings.file is None else str(settings.file),
        "semantic_overrides": [
            {"key": key, "variable": variable} for key, variable in settings.overrides()
        ],
        "semantic_settings_error": settings.error,
    }


def _configured_mode(
    settings: SemanticSettings,
) -> Literal["auto", "daemon", "inproc", "disabled"]:
    if settings.mode.value == "lexical":
        return "disabled"
    if settings.daemon_forced:
        return "daemon"
    return "inproc" if _runs_in_process(settings) else "auto"
