"""Register and remove staged plugins and MCP entries on Grok and Antigravity."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scripts import host_cli

if TYPE_CHECKING:
    from pathlib import Path

    from scripts.host_cli import Action, McpServer


def grok(action: Action, name: str, target: Path) -> None:
    _remove_grok_plugins(name)
    if action == "uninstall":
        if name == "agent-practice-docs":
            _remove_grok_mcp(name)
        return
    host_cli.run("grok", "plugin", "install", str(target), "--trust")
    if name == "agent-practice-docs":
        server = _mcp_server(name, target)
        if server is None:
            raise RuntimeError(f"Missing MCP server {name} under {target}")
        _install_grok_mcp(name, server)


def agy(action: Action, name: str, target: Path) -> None:
    if action == "uninstall":
        if host_cli.plugin_count("agy", name):
            host_cli.run("agy", "plugin", "uninstall", name)
        if name == "agent-practice-docs":
            _remove_legacy_agy_mcps()
        return
    host_cli.run("agy", "plugin", "validate", str(target), "--strict")
    host_cli.run("agy", "plugin", "install", str(target))
    if name == "agent-practice-docs":
        _remove_legacy_agy_mcps()


def _remove_grok_plugins(name: str) -> None:
    count = host_cli.plugin_count("grok", name)
    while count:
        host_cli.run("grok", "plugin", "uninstall", name, "--keep-data")
        remaining = host_cli.plugin_count("grok", name)
        if remaining >= count:
            raise RuntimeError(f"Grok kept the {name} registration after uninstall")
        count = remaining


def _install_grok_mcp(name: str, server: McpServer) -> None:
    command = server.get("command")
    if command is None:
        raise RuntimeError(f"staged MCP configuration for {name} has no command")
    args = server.get("args", [])
    env = server.get("env", {})
    command_line = ["grok", "mcp", "add", "--scope", "user"]
    for key, value in env.items():
        command_line.extend(("--env", f"{key}={value}"))
    command_line.extend((name, "--", command, *args))
    host_cli.run(*command_line)


def _remove_grok_mcp(name: str) -> None:
    result = host_cli.run("grok", "mcp", "list", "--json", capture_output=True)
    data = host_cli.load_json(result.stdout, "grok mcp list")
    if not host_cli.is_list(data):
        raise RuntimeError("grok mcp list did not return a list")
    for entry in data:
        if host_cli.is_object(entry) and entry.get("name") == name and entry.get("scope") == "user":
            host_cli.run("grok", "mcp", "remove", "--scope", "user", name)
            return


def _remove_legacy_agy_mcps() -> None:
    result = host_cli.run("agy", "mcp", "list", capture_output=True)
    rows = (line.split() for line in result.stdout.splitlines()[1:])
    configured = {row[0] for row in rows if row}
    if "agent-practice-docs" in configured:
        host_cli.run("agy", "mcp", "remove", "agent-practice-docs")


def _mcp_server(name: str, target: Path) -> McpServer | None:
    for path in (target / "mcp_config.json", target / ".claude-plugin/plugin.json"):
        if not path.is_file():
            continue
        data = host_cli.load_json(path.read_text(encoding="utf-8"), str(path))
        raw_servers = data.get("mcpServers") if host_cli.is_object(data) else None
        if not host_cli.is_object(raw_servers):
            continue
        raw_server = raw_servers.get(name)
        if not host_cli.is_object(raw_server):
            continue
        command = raw_server.get("command")
        if not isinstance(command, str):
            continue
        args = raw_server.get("args", [])
        env = raw_server.get("env", {})
        if not host_cli.is_string_list(args):
            raise RuntimeError(f"staged MCP configuration at {path} has invalid args")
        if not host_cli.is_string_dict(env):
            raise RuntimeError(f"staged MCP configuration at {path} has invalid env")
        return {"command": command, "args": args, "env": env}
    return None
