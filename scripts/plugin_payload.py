"""Write the files of a staged plugin: skills, hooks, host manifests and marketplaces."""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING, cast

from scripts.plugin_mcp import agy_mcp_config
from scripts.plugin_runtime import PLUGIN_NAME
from scripts.plugin_spec import ROOT

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject

PROCESS_DOCS = ("context-curation.md", "spec-lifecycle.md")


def copy_payload(plugin_root: Path, *, host: str) -> None:
    """Copy the files every host's plugin ships."""
    for name in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / name, plugin_root / name)
    _copy_skills(plugin_root)
    _copy_process_docs(plugin_root)
    _copy_hooks(plugin_root, host=host)


def write_manifests(
    *, host: str, mode: str, target: Path, version: str, mcp_config: JsonObject
) -> None:
    """Write the manifest, and the marketplace where the host has one."""
    plugin_root = plugin_root_in(target, host)
    if host == "agy":
        _stage_agy(plugin_root=plugin_root, version=version, mcp_config=mcp_config)
        return
    stage = _stage_codex if host == "codex" else _stage_claude
    stage(
        mode=mode,
        target=target,
        plugin_root=plugin_root,
        version=version,
        mcp_config=mcp_config,
    )


def plugin_root_in(target: Path, host: str) -> Path:
    return target if host == "agy" else target / "plugins" / PLUGIN_NAME


def _stage_codex(
    *,
    mode: str,
    target: Path,
    plugin_root: Path,
    version: str,
    mcp_config: JsonObject,
) -> None:
    manifest = read_json(ROOT / ".codex-plugin" / "plugin.json")
    manifest["version"] = version
    manifest["skills"] = "./skills/"
    manifest["mcpServers"] = mcp_config["mcpServers"]

    write_json(plugin_root / ".codex-plugin" / "plugin.json", manifest)
    write_json(
        target / ".agents" / "plugins" / "marketplace.json",
        {
            "name": _marketplace_name(mode),
            "interface": {
                "displayName": _marketplace_display_name(mode),
            },
            "plugins": [
                {
                    "name": PLUGIN_NAME,
                    "source": {
                        "source": "local",
                        "path": f"./plugins/{PLUGIN_NAME}",
                    },
                    "policy": {
                        "installation": "AVAILABLE",
                        "authentication": "ON_INSTALL",
                    },
                    "category": "Developer Tools",
                }
            ],
        },
    )


def _stage_claude(
    *,
    mode: str,
    target: Path,
    plugin_root: Path,
    version: str,
    mcp_config: JsonObject,
) -> None:
    manifest = read_json(ROOT / ".claude-plugin" / "plugin.json")
    manifest["version"] = version
    manifest["author"] = {"name": "ntwest", "url": "https://github.com/ntwest"}
    manifest["mcpServers"] = mcp_config["mcpServers"]

    write_json(plugin_root / ".claude-plugin" / "plugin.json", manifest)
    write_json(
        target / ".claude-plugin" / "marketplace.json",
        {
            "$schema": "https://anthropic.com/claude-code/marketplace.schema.json",
            "name": _marketplace_name(mode),
            "description": "Local agent-practice-docs plugin marketplace.",
            "owner": {
                "name": "ntwest",
            },
            "plugins": [
                {
                    "name": PLUGIN_NAME,
                    "source": f"./plugins/{PLUGIN_NAME}",
                    "description": "agent-practice-docs semantic MCP server plus document workflow skills",
                    "author": {
                        "name": "ntwest",
                    },
                }
            ],
        },
    )


def _stage_agy(*, plugin_root: Path, version: str, mcp_config: JsonObject) -> None:
    manifest = read_json(ROOT / ".claude-plugin" / "plugin.json")
    manifest["version"] = version
    manifest.pop("mcpServers", None)
    write_json(plugin_root / ".antigravity-plugin" / "plugin.json", manifest)
    write_json(plugin_root / "mcp_config.json", agy_mcp_config(mcp_config))


def _copy_skills(plugin_root: Path) -> None:
    source = ROOT / "skills"
    if not source.is_dir():
        return
    shutil.copytree(
        source,
        plugin_root / "skills",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache"),
    )


def _copy_process_docs(plugin_root: Path) -> None:
    source = ROOT / "docs" / "process"
    if not source.is_dir():
        return
    destination = plugin_root / "docs" / "process"
    destination.mkdir(parents=True, exist_ok=True)
    for name in PROCESS_DOCS:
        shutil.copy2(source / name, destination / name)


def _copy_hooks(plugin_root: Path, *, host: str) -> None:
    hooks_dir = plugin_root / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "scripts" / "completion_gate.py", hooks_dir / "completion_gate.py")
    if host == "agy":
        command = "AGENT_PRACTICE_DOCS_HOOK_HOST=agy python3 -I ./hooks/completion_gate.py"
        write_json(
            plugin_root / "hooks.json",
            {
                PLUGIN_NAME: {
                    "SessionStart": [
                        {"type": "command", "command": f"{command} --snapshot", "timeout": 10}
                    ],
                    "Stop": [{"type": "command", "command": f"{command} --gate", "timeout": 10}],
                }
            },
        )
        return
    write_json(hooks_dir / "hooks.json", _hook_config(host))


def _hook_config(host: str) -> JsonObject:
    if host == "codex":
        # Resolved when the hook runs, not when it is built. One checkout is mounted
        # at two paths here — containers see /workspaces/..., the host sees the same
        # files at /srv/projects/... — so a build-time absolute path works
        # on exactly one side. A container build wrote /workspaces/... into this hook
        # and every new Codex session on the host then died with exit 2, because
        # python3 could not open the file. Codex sets CLAUDE_PLUGIN_ROOT itself, and
        # runs the command through a shell, so the double quotes keep a path with
        # spaces intact while still letting the variable expand.
        hook_script = '"${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py"'
        snapshot_hook: JsonObject = {
            "type": "command",
            "command": f"python3 {hook_script} --snapshot",
        }
        gate_hook: JsonObject = {
            "type": "command",
            "command": f"python3 {hook_script} --gate",
        }
    elif host in {"claude", "grok"}:
        snapshot_hook = {
            "type": "command",
            "command": "python3",
            "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py", "--snapshot"],
        }
        gate_hook = {
            "type": "command",
            "command": "python3",
            "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py", "--gate"],
        }
    else:
        raise ValueError(f"unsupported host: {host}")
    return cast(
        "JsonObject",
        {
            "hooks": {
                "SessionStart": [{"hooks": [snapshot_hook]}],
                "Stop": [{"hooks": [gate_hook]}],
            }
        },
    )


def _marketplace_name(mode: str) -> str:
    return f"{PLUGIN_NAME}-{mode}"


def _marketplace_display_name(mode: str) -> str:
    label = {
        "local": "Local",
        "client": "Shared Client",
        "repo": "Repo Pinned",
        "bridge": "Host Bridge",
    }.get(mode, "Repo Pinned")
    return f"Agent Practice Docs {label}"


def _reject_json_constant(constant: str) -> object:
    """json.loads calls this for NaN, Infinity and -Infinity, which are not JSON.

    Rejecting them here keeps the strictness the shared is_json_object TypeGuard
    used to provide, without needing the agent-practice-docs package importable. Everything
    else that guard checked is already guaranteed by json.loads: a parsed object
    is a dict, its keys are str, and its values are JSON values.
    """
    raise TypeError(f"unsupported JSON constant: {constant}")


def read_json(path: Path) -> JsonObject:
    return _parse_json(path.read_text(encoding="utf-8"), path)


def _parse_json(text: str, path: Path) -> JsonObject:
    data: object = json.loads(text, parse_constant=_reject_json_constant)
    if not isinstance(data, dict):
        raise TypeError(f"{path} must contain a JSON object")
    return cast("JsonObject", data)


def write_json(path: Path, data: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_format_json(data), encoding="utf-8")


def _format_json(data: JsonObject) -> str:
    return json.dumps(data, indent=2) + "\n"
