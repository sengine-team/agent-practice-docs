"""Build the MCP server entry each plugin build mode declares."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast

from scripts.plugin_build.plugin_runtime import (
    PLUGIN_NAME,
    UVX_PYTHON,
    local_entry_point,
    resolve_tool_bin_dir,
    verify_entry_point,
)

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import JsonObject
    from scripts.plugin_build.plugin_spec import PluginBuildSpec

PACKAGE_NAME = "agent-practice-docs"
DISTRIBUTIONS = (PACKAGE_NAME,)
DEFAULT_CLIENT_DEVICE = "cpu"
CLIENT_DEVICE_CHOICES = ("cpu", "gpu")
MCP_STARTUP_TIMEOUT_SEC = 600
MCP_TOOL_TIMEOUT_SEC = 600


def agy_mcp_config(mcp_config: JsonObject) -> JsonObject:
    """Adapt the shared MCP configuration to Antigravity's stricter schema."""
    mcp_servers = mcp_config["mcpServers"]
    if not isinstance(mcp_servers, dict):
        raise ValueError("MCP configuration has no mcpServers object")
    server = mcp_servers.get(PLUGIN_NAME)
    if not isinstance(server, dict):
        raise ValueError(f"MCP configuration has no {PLUGIN_NAME} server")
    # Antigravity prefixes every exported tool with its plugin and server names. A short
    # server name keeps the resulting tools under its 64-character limit. It also ignores
    # the two host timeout fields, which would make --strict validation fail.
    agy_server = {
        key: value
        for key, value in server.items()
        if key not in {"startup_timeout_sec", "tool_timeout_sec"}
    }
    return {"mcpServers": {"apd": agy_server}}


def mcp_config(spec: PluginBuildSpec, *, distribution: str) -> JsonObject:
    env: dict[str, str] = {}
    # Every installation mode uses the canonical CLI and its MCP subcommand.
    launcher = ["agent-practice-docs", "mcp"]
    if spec.mode == "local":
        # Never a path in the checkout: a server launched from its .venv imported the
        # working tree and changed under every edit. No uv process holds the cache lock.
        command = str(local_entry_point(spec.local_source, spec.local_bin_dir, spec.runtime_root))
        args = launcher[1:]
    elif spec.mode == "client":
        # The client installs a torch-free wheel ahead of time. The manifest names its entry point
        # directly instead of launching through uvx, so no uv process stays alive for the
        # life of the MCP server. The daemon connection settings must be included here because a
        # plugin-spawned MCP subprocess may not inherit the environment from the installer.
        bin_dir = resolve_tool_bin_dir(spec.tool_bin_dir)
        entry_point = verify_entry_point(
            bin_dir,
            launcher[0],
            install_command=(
                f"./install.sh client --host none --distribution {distribution}"
                f" --wheel-dir {shlex.quote(spec.wheel_dir)}"
            ),
        )
        command = str(entry_point)
        args = launcher[1:]
        env = _client_daemon_env(spec.client_device)
    elif spec.mode == "bridge":
        command = _validate_bridge_command(spec.bridge_command)
        args = ["mcp"]
    else:
        command = "uvx"
        validate_repo_ref_shape(spec.repo_ref)
        _reject_repo_url_userinfo(spec.repo_url)
        git_url = spec.repo_url if spec.repo_url.startswith("git+") else f"git+{spec.repo_url}"
        from_spec = f"{distribution}[semantic] @ {git_url}@{spec.repo_ref}"
        args = ["--python", UVX_PYTHON, "--from", from_spec, *launcher]
    server: dict[str, object] = {
        "command": command,
        "args": args,
        "startup_timeout_sec": MCP_STARTUP_TIMEOUT_SEC,
        "tool_timeout_sec": MCP_TOOL_TIMEOUT_SEC,
    }
    if env:
        server["env"] = env
    return cast("JsonObject", {"mcpServers": {PLUGIN_NAME: server}})


def resolve_distribution(override: str | None) -> str:
    if override is not None:
        if override not in DISTRIBUTIONS:
            raise ValueError(f"distribution must be one of {', '.join(DISTRIBUTIONS)}: {override}")
        return override
    return PACKAGE_NAME


def validate_client_device(client_device: str) -> None:
    if client_device not in CLIENT_DEVICE_CHOICES:
        choices = ", ".join(CLIENT_DEVICE_CHOICES)
        raise ValueError(f"client device must be one of {choices}: {client_device}")


def _client_daemon_env(client_device: str) -> dict[str, str]:
    validate_client_device(client_device)
    socket_id, device = ("shared-cpu", "cpu") if client_device == "cpu" else ("shared-gpu", "cuda")
    configured_id = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "").strip()
    configured_dir = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", "").strip()
    env = {
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": configured_id or socket_id,
        "AGENT_PRACTICE_DOCS_EMBED_DEVICE": device,
        "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
        "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
        "AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC": "30",
    }
    if configured_dir:
        env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR"] = str(Path(configured_dir).expanduser())
    return env


def _validate_bridge_command(command: str | None) -> str:
    if not command:
        raise ValueError(
            "bridge mode requires --bridge-command or AGENT_PRACTICE_DOCS_BRIDGE_COMMAND"
        )
    if PurePosixPath(command).is_absolute():
        return command
    path = Path(command).expanduser()
    if not path.is_absolute():
        raise ValueError(f"bridge command must be an absolute path: {command}")
    return str(path)


def _reject_repo_url_userinfo(repo_url: str) -> None:
    raw_url = repo_url.removeprefix("git+")
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", raw_url) and (
        "@" in raw_url.rsplit("://", 1)[1].split("/", 1)[0] or "?" in raw_url or "#" in raw_url
    ):
        raise ValueError(
            "repo URL must not include credentials, query strings, or fragments; use SSH git@host:path syntax or a credential helper"
        )
    if re.match(r"^[^/@]+@[^:]+:.+", raw_url) and not raw_url.startswith("git@"):
        raise ValueError(
            "repo URL scp-style user must be 'git'; use a credential helper for private HTTPS access"
        )


def validate_repo_ref_shape(repo_ref: str) -> None:
    if repo_ref.startswith("refs/heads/"):
        raise ValueError(f"repo-pinned ref must be a semver tag or full commit SHA, not {repo_ref}")
    if re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+([-.+][A-Za-z0-9.-]+)?", repo_ref):
        return
    if re.fullmatch(r"[0-9a-fA-F]{40}", repo_ref):
        return
    raise ValueError(f"repo-pinned ref must be a semver tag or full commit SHA: {repo_ref}")
