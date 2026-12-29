"""Read the MCP launch command out of a generated plugin manifest."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class McpCommand:
    command: str
    args: list[str]
    startup_timeout_sec: float
    tool_timeout_sec: float
    env: dict[str, str] = field(default_factory=dict)


def load_mcp_command(manifest_path: Path) -> McpCommand:
    raw_data: object = json.loads(manifest_path.read_text(encoding="utf-8"))
    data = json_object(raw_data, str(manifest_path))
    mcp_servers = json_object(data.get("mcpServers"), f"{manifest_path} mcpServers")
    server = json_object(
        mcp_servers.get("agent-practice-docs"), f"{manifest_path} agent-practice-docs server"
    )
    command = server.get("command")
    if not isinstance(command, str):
        raise TypeError(f"{manifest_path} agent-practice-docs command must be a string")
    raw_args = server.get("args")
    if not isinstance(raw_args, list):
        raise TypeError(f"{manifest_path} agent-practice-docs args must be a string list")
    raw_arg_items = cast("list[object]", raw_args)
    if not all(isinstance(item, str) for item in raw_arg_items):
        raise TypeError(f"{manifest_path} agent-practice-docs args must be a string list")
    startup_timeout = server.get("startup_timeout_sec")
    if not isinstance(startup_timeout, int | float):
        raise TypeError(f"{manifest_path} agent-practice-docs startup_timeout_sec must be numeric")
    tool_timeout = server.get("tool_timeout_sec")
    if not isinstance(tool_timeout, int | float):
        raise TypeError(f"{manifest_path} agent-practice-docs tool_timeout_sec must be numeric")
    env = _load_env(server.get("env", {}), manifest_path)
    return McpCommand(
        command=command,
        args=cast("list[str]", raw_arg_items),
        startup_timeout_sec=float(startup_timeout),
        tool_timeout_sec=float(tool_timeout),
        env=env,
    )


def _load_env(raw_env: object, manifest_path: Path) -> dict[str, str]:
    # Absent `env` block preserves the prior behavior of launching with no manifest env.
    if not raw_env:
        return {}
    if not isinstance(raw_env, dict):
        raise TypeError(f"{manifest_path} agent-practice-docs env must be a JSON object")
    raw_items = cast("dict[object, object]", raw_env)
    env: dict[str, str] = {}
    for key, value in raw_items.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError(f"{manifest_path} agent-practice-docs env must be a string→string map")
        env[key] = value
    return env


def json_object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError(f"{label} must be a JSON object")
    return cast("dict[str, object]", value)
