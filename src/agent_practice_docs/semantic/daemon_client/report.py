"""Read-only report of the effective semantic settings and the daemon they meet.

Never spawns a daemon, writes metadata, creates the socket directory or removes anything.
The one daemon call is the pure ``status`` op through ``control.loader_status``.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import daemon_connect, daemon_names
from agent_practice_docs.semantic.daemon_client import daemon_state, versions
from agent_practice_docs.semantic.settings import load_semantic_settings
from agent_practice_docs.semantic.settings_values import format_duration

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.settings_values import SemanticSettings, Setting


def _setting_entry(value: object, source: str, variable: str | None) -> JsonObject:
    return {"value": value, "source": source, "variable": variable}


def _from_setting[T](setting: Setting[T], value: object | None = None) -> JsonObject:
    return _setting_entry(
        setting.value if value is None else value, setting.source, setting.variable
    )


def _other_daemons(active: Path) -> list[JsonObject]:
    """Return daemons on other sockets in the socket directory that answer a status request."""
    directory = daemon_names.socket_dir_location()
    try:
        names = sorted(
            entry.name for entry in os.scandir(directory) if entry.name.startswith("embed-")
        )
    except OSError:
        return []
    found: list[JsonObject] = []
    for name in names:
        candidate = directory / name
        if not name.endswith(".sock") or candidate == active:
            continue
        status = daemon_state.loader_status(candidate, tighten_mode=False)
        if status.get("state") == "unavailable":
            continue
        found.append(
            {
                "socket": str(candidate),
                "state": status.get("state"),
                "version": status.get("version"),
                "device_policy": status.get("device_policy"),
                "model_idle_sec": status.get("model_idle_sec"),
            }
        )
    return found


def _daemon_idle_sec(status: JsonObject, *, reachable: bool) -> float | None:
    idle = status.get("model_idle_sec")
    if reachable and isinstance(idle, int | float) and not isinstance(idle, bool):
        return float(idle)
    return None


def _mode_warnings(settings: SemanticSettings) -> list[str]:
    warnings: list[str] = []
    if (
        settings.mode.value == "shared"
        and settings.remote_endpoint.value is None
        and not daemon_connect.daemon_ipc_supported()
    ):
        warnings.append(
            "shared mode cannot work on this platform: it has no Unix socket peer credentials "
            '(SO_PEERCRED), so semantic search stays lexical; set mode = "inproc" to load the '
            "model in each client"
        )
    if settings.mode.value == "inproc":
        warnings.append(
            "mode is inproc: every client process loads its own copy of the model "
            "(one copy per client); use mode shared to run one daemon for all of them"
        )
    return warnings


def _daemon_warnings(
    settings: SemanticSettings, status: JsonObject, *, reachable: bool, daemon_idle: float | None
) -> list[str]:
    warnings: list[str] = []
    if daemon_idle is not None and daemon_idle != settings.unload_after_sec.value:
        warnings.append(
            f"the running daemon unloads its model after {daemon_idle:g}s but unload_after "
            f"resolves to {format_duration(settings.unload_after_sec.value)}; the daemon keeps "
            "its own value until it restarts"
        )
    daemon_policy = status.get("device_policy")
    if reachable and isinstance(daemon_policy, str) and daemon_policy != settings.device.value:
        warnings.append(
            f"the running daemon uses device {daemon_policy} but device resolves to "
            f"{settings.device.value}"
        )
    version_warning = versions.version_warning(
        _daemon_version(status), owner_only=settings.daemon_owned_elsewhere
    )
    if reachable and version_warning is not None:
        warnings.append(version_warning)
    return warnings


def _daemon_version(status: JsonObject) -> str | None:
    daemon_version = status.get("version")
    return daemon_version if isinstance(daemon_version, str) else None


def _override_warnings(settings: SemanticSettings) -> list[str]:
    if settings.file is None:
        return []
    return [
        f"{key} is set by {variable}, which overrides {settings.file}"
        for key, variable in settings.overrides()
    ]


def _settings_entries(settings: SemanticSettings) -> JsonObject:
    remote, endpoint = settings.remote_endpoint, settings.endpoint
    ep_entry = (
        _from_setting(remote, remote.value.url)
        if remote.value is not None
        else _setting_entry(
            None if endpoint.value is None else str(endpoint.value),
            endpoint.source,
            endpoint.variable,
        )
    )
    entries: JsonObject = {
        "mode": _from_setting(settings.mode),
        "device": _from_setting(settings.device),
        "endpoint": ep_entry,
        "start": _from_setting(settings.start),
        "unload_after": _from_setting(settings.unload_after_sec),
    }
    if remote.value is not None or settings.fallback.source != "default":
        entries["fallback"] = _from_setting(settings.fallback)
    if settings.token_file.value is not None:
        entries["token_file"] = _from_setting(settings.token_file, str(settings.token_file.value))
    return entries


def settings_report() -> JsonObject:
    """Describe the effective semantic settings and the daemon they meet, read-only."""
    settings = load_semantic_settings()
    endpoint, remote = settings.endpoint, settings.remote_endpoint.value
    target = (
        endpoint.value if endpoint.value is not None else daemon_names.socket_path(create_dir=False)
    )
    status = daemon_state.loader_status(None if remote is not None else target, tighten_mode=False)
    reachable = status.get("state") != "unavailable"
    daemon_idle = _daemon_idle_sec(status, reachable=reachable)
    warnings = [
        *_mode_warnings(settings),
        *_daemon_warnings(settings, status, reachable=reachable, daemon_idle=daemon_idle),
        *_override_warnings(settings),
    ]
    report: JsonObject = {
        "file": None if settings.file is None else str(settings.file),
        "settings": _settings_entries(settings),
        "socket": str(target),
        "reachable": reachable,
        "daemon_model_idle_sec": daemon_idle,
        "daemon_version": _daemon_version(status) if reachable else None,
        "other_daemons": _other_daemons(target),
        "warnings": warnings,
    }
    if remote is not None:
        report["endpoint"] = remote.url
    return report
