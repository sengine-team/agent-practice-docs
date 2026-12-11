from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import TypeGuard


Host = Literal["agy", "claude", "codex", "grok"]
Action = Literal["install", "uninstall"]


class MarketplaceEntry(TypedDict, total=False):
    name: str
    path: str
    root: str
    installLocation: str


class McpServer(TypedDict, total=False):
    command: str
    args: list[str]
    env: dict[str, str]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register staged agent-practice plugins.")
    parser.add_argument("host", choices=("claude", "codex", "grok", "agy"))
    parser.add_argument("name")
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("target", type=Path)
    parser.add_argument("marketplace")
    parser.add_argument("other_marketplaces", nargs="*")
    args = parser.parse_args(argv)

    host: Host = args.host
    action: Action = args.action
    marketplaces = (args.marketplace, *args.other_marketplaces)
    if host == "claude":
        _claude(action, args.name, args.target, marketplaces)
    elif host == "codex":
        _codex(action, args.name, args.target, marketplaces)
    elif host == "grok":
        _grok(action, args.name, args.target)
    else:
        _agy(action, args.name, args.target)
    return 0


def _claude(action: Action, name: str, target: Path, marketplaces: tuple[str, ...]) -> None:
    entries = _marketplaces("claude")
    if action == "uninstall":
        for marketplace in marketplaces:
            _remove_claude_marketplace(entries, name, marketplace)
        return

    _remove_other_marketplaces("claude", entries, name, marketplaces[1:])
    primary = marketplaces[0]
    entry = entries.get(primary)
    if entry is not None and _marketplace_path(entry) == target.resolve():
        _run("claude", "plugin", "marketplace", "update", primary)
    else:
        _remove_claude_marketplace(entries, name, primary)
        _run("claude", "plugin", "marketplace", "add", str(target), "--scope", "user")
    selector = f"{name}@{primary}"
    if _claude_plugin_is_installed(selector):
        _run("claude", "plugin", "update", selector, "--scope", "user")
    else:
        _run("claude", "plugin", "install", selector, "--scope", "user")


def _codex(action: Action, name: str, target: Path, marketplaces: tuple[str, ...]) -> None:
    entries = _marketplaces("codex")
    if action == "uninstall":
        for marketplace in marketplaces:
            _remove_codex_marketplace(entries, name, marketplace)
        return

    _remove_other_marketplaces("codex", entries, name, marketplaces[1:])
    primary = marketplaces[0]
    entry = entries.get(primary)
    if entry is not None and _marketplace_path(entry) != target.resolve():
        _remove_codex_marketplace(entries, name, primary)
        entry = None
    if entry is None:
        _run("codex", "plugin", "marketplace", "add", str(target))
    _run("codex", "plugin", "add", f"{name}@{primary}")


def _grok(action: Action, name: str, target: Path) -> None:
    _remove_grok_plugins(name)
    if action == "uninstall":
        if name == "agent-practice-docs":
            _remove_grok_mcp(name)
        return
    _run("grok", "plugin", "install", str(target), "--trust")
    if name == "agent-practice-docs":
        server = _mcp_server(name, target)
        if server is None:
            raise RuntimeError(f"Missing MCP server {name} under {target}")
        _install_grok_mcp(name, server)


def _agy(action: Action, name: str, target: Path) -> None:
    if action == "uninstall":
        if _plugin_count("agy", name):
            _run("agy", "plugin", "uninstall", name)
        if name == "agent-practice-docs":
            _remove_legacy_agy_mcps()
        return
    _run("agy", "plugin", "validate", str(target), "--strict")
    _run("agy", "plugin", "install", str(target))
    if name == "agent-practice-docs":
        _remove_legacy_agy_mcps()


def _marketplaces(host: Literal["claude", "codex"]) -> dict[str, MarketplaceEntry]:
    result = _run(host, "plugin", "marketplace", "list", "--json", capture_output=True)
    data = _load_json(result.stdout, f"{host} marketplace list")
    raw_entries = data.get("marketplaces", []) if _is_object(data) else data
    if not _is_list(raw_entries):
        raise RuntimeError(f"{host} marketplace list did not return a list")
    entries: dict[str, MarketplaceEntry] = {}
    for raw_entry in raw_entries:
        if not _is_object(raw_entry):
            continue
        raw_name = raw_entry.get("name")
        if not isinstance(raw_name, str):
            continue
        entry: MarketplaceEntry = {"name": raw_name}
        for key in ("path", "root", "installLocation"):
            value = raw_entry.get(key)
            if isinstance(value, str):
                entry[key] = value
        entries[raw_name] = entry
    return entries


def _claude_plugin_is_installed(selector: str) -> bool:
    result = _run("claude", "plugin", "list", capture_output=True)
    return selector in result.stdout


def _remove_other_marketplaces(
    host: Literal["claude", "codex"],
    entries: dict[str, MarketplaceEntry],
    name: str,
    marketplaces: tuple[str, ...],
) -> None:
    for marketplace in marketplaces:
        if host == "claude":
            _remove_claude_marketplace(entries, name, marketplace)
        else:
            _remove_codex_marketplace(entries, name, marketplace)


def _remove_claude_marketplace(
    entries: dict[str, MarketplaceEntry], name: str, marketplace: str
) -> None:
    if marketplace not in entries:
        return
    _run(
        "claude",
        "plugin",
        "uninstall",
        "--scope",
        "user",
        f"{name}@{marketplace}",
        "--keep-data",
        check=False,
    )
    _run("claude", "plugin", "marketplace", "remove", marketplace)


def _remove_codex_marketplace(
    entries: dict[str, MarketplaceEntry], name: str, marketplace: str
) -> None:
    if marketplace not in entries:
        return
    _run("codex", "plugin", "remove", f"{name}@{marketplace}", check=False)
    _run("codex", "plugin", "marketplace", "remove", marketplace)


def _marketplace_path(entry: MarketplaceEntry) -> Path | None:
    for key in ("path", "root", "installLocation"):
        value = entry.get(key)
        if value is not None:
            return Path(value).resolve()
    return None


def _plugin_count(host: str, name: str) -> int:
    result = _run(host, "plugin", "list", "--json", capture_output=True)
    data = _load_json(result.stdout, f"{host} plugin list")
    if not _is_list(data):
        raise RuntimeError(f"{host} plugin list did not return a list")
    return sum(_is_object(entry) and entry.get("name") == name for entry in data)


def _remove_grok_plugins(name: str) -> None:
    count = _plugin_count("grok", name)
    while count:
        _run("grok", "plugin", "uninstall", name, "--keep-data")
        remaining = _plugin_count("grok", name)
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
    _run(*command_line)


def _remove_grok_mcp(name: str) -> None:
    result = _run("grok", "mcp", "list", "--json", capture_output=True)
    data = _load_json(result.stdout, "grok mcp list")
    if not _is_list(data):
        raise RuntimeError("grok mcp list did not return a list")
    for entry in data:
        if _is_object(entry) and entry.get("name") == name and entry.get("scope") == "user":
            _run("grok", "mcp", "remove", "--scope", "user", name)
            return


def _remove_legacy_agy_mcps() -> None:
    result = _run("agy", "mcp", "list", capture_output=True)
    rows = (line.split() for line in result.stdout.splitlines()[1:])
    configured = {row[0] for row in rows if row}
    if "agent-practice-docs" in configured:
        _run("agy", "mcp", "remove", "agent-practice-docs")


def _mcp_server(name: str, target: Path) -> McpServer | None:
    for path in (target / "mcp_config.json", target / ".claude-plugin/plugin.json"):
        if not path.is_file():
            continue
        data = _load_json(path.read_text(encoding="utf-8"), str(path))
        raw_servers = data.get("mcpServers") if _is_object(data) else None
        if not _is_object(raw_servers):
            continue
        raw_server = raw_servers.get(name)
        if not _is_object(raw_server):
            continue
        command = raw_server.get("command")
        if not isinstance(command, str):
            continue
        args = raw_server.get("args", [])
        env = raw_server.get("env", {})
        if not _is_string_list(args):
            raise RuntimeError(f"staged MCP configuration at {path} has invalid args")
        if not _is_string_dict(env):
            raise RuntimeError(f"staged MCP configuration at {path} has invalid env")
        return {"command": command, "args": args, "env": env}
    return None


def _load_json(raw: str, label: str) -> object:
    try:
        decoded: object = json.loads(raw)
        return decoded
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{label} did not return valid JSON: {error}") from error


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    if not isinstance(value, dict):
        return False
    # json.loads exposes untyped dictionaries. This boundary checks every key before
    # callers handle the mapping as a JSON object.
    pairs = cast("dict[object, object]", value)
    return all(isinstance(key, str) for key in pairs)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_string_list(value: object) -> TypeGuard[list[str]]:
    return _is_list(value) and all(isinstance(item, str) for item in value)


def _is_string_dict(value: object) -> TypeGuard[dict[str, str]]:
    return _is_object(value) and all(isinstance(item, str) for item in value.values())


def _run(
    *command: str, capture_output: bool = False, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=check, capture_output=capture_output, text=True)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as error:
        command = " ".join(error.cmd)
        print(f"Host command failed with exit code {error.returncode}: {command}", file=sys.stderr)
        raise SystemExit(error.returncode or 1) from error
    except RuntimeError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
