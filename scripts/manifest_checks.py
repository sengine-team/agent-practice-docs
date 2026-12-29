"""Check the MCP server entry of a staged plugin manifest and collect what is wrong."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import JsonObject, JsonValue

ROOT = Path(__file__).resolve().parents[1]


MCP_STARTUP_TIMEOUT_SEC = 600


MCP_TOOL_TIMEOUT_SEC = 600


def validate_mcp_server(
    server: JsonObject, path: Path, mode: str | None, errors: list[str]
) -> None:
    command = server.get("command")
    args = json_list(server.get("args"), f"{path} MCP args", errors)
    if args is None:
        return
    arg_strings = [item for item in args if isinstance(item, str)]
    expect(len(arg_strings) == len(args), f"{path} MCP args must be strings", errors)
    _validate_mcp_env(server.get("env"), path, errors)
    expect(
        server.get("startup_timeout_sec") == MCP_STARTUP_TIMEOUT_SEC,
        f"{path} MCP startup_timeout_sec must be {MCP_STARTUP_TIMEOUT_SEC}",
        errors,
    )
    expect(
        server.get("tool_timeout_sec") == MCP_TOOL_TIMEOUT_SEC,
        f"{path} MCP tool_timeout_sec must be {MCP_TOOL_TIMEOUT_SEC}",
        errors,
    )
    if command == "uv":
        # `uv run --project <checkout>` runs the working tree and holds the uv cache lock.
        errors.append(f"{path} MCP command must not be uv; launch an installed entry point")
    elif command == "uvx":
        _validate_repo_uvx_args(arg_strings, path, errors)
    else:
        _validate_entry_point_command(command, arg_strings, mode, path=path, errors=errors)


def _validate_mcp_env(value: JsonValue | None, path: Path, errors: list[str]) -> None:
    """Check the env block the completion gate reads back out of this manifest.

    scripts/completion_gate.py skips a manifest whose env is not a string-to-string
    mapping, and a skipped manifest means the agent-practice-docs CLI runs without the shared
    daemon settings and spawns its own embedding daemon. Catch the shape at build time.
    """
    if value is None:
        return
    env = json_object(value, f"{path} MCP env", errors)
    if env is None:
        return
    for key, item in env.items():
        expect(
            isinstance(item, str),
            f"{path} MCP env value for {key} must be a string",
            errors,
        )


def _validate_entry_point_command(
    command: JsonValue | None,
    arg_strings: list[str],
    mode: str | None,
    *,
    path: Path,
    errors: list[str],
) -> None:
    if not isinstance(command, str):
        errors.append(f"{path} MCP command must be uvx or an installed agent-practice-docs path")
        return
    command_path = Path(command)
    expect(command_path.is_absolute(), f"{path} MCP command must be an absolute path", errors)
    expect(
        command_path.name == "agent-practice-docs",
        f"{path} MCP command must be an installed agent-practice-docs entry point",
        errors,
    )
    expect(
        arg_strings == ["mcp"], f"{path} installed entry point must run the mcp subcommand", errors
    )
    if mode == "local":
        # A command under the checkout would run the working tree, changing under servers.
        expect(
            not command_path.resolve().is_relative_to(ROOT.resolve()),
            f"{path} local MCP command must not be under the checkout {ROOT}",
            errors,
        )


def _validate_repo_uvx_args(arg_strings: list[str], path: Path, errors: list[str]) -> None:
    expect("--from" in arg_strings, f"{path} MCP args must include --from", errors)
    if "--from" not in arg_strings:
        return
    from_index = arg_strings.index("--from")
    if from_index + 1 >= len(arg_strings):
        errors.append(f"{path} MCP --from must have a package spec")
        return
    from_spec = arg_strings[from_index + 1]
    distribution = from_spec.split("[", 1)[0]
    expect(
        distribution == "agent-practice-docs",
        f"{path} unsupported MCP distribution",
        errors,
    )
    launcher = [distribution, "mcp"]
    expect(arg_strings[from_index + 2 :] == launcher, f"{path} invalid MCP launcher", errors)
    expect("[semantic]" in from_spec, f"{path} MCP from-spec must include [semantic]", errors)
    expect(
        not _url_has_userinfo(from_spec),
        f"{path} MCP from-spec must not contain userinfo",
        errors,
    )


def _url_has_userinfo(value: str) -> bool:
    for candidate in re.findall(r"git\+https://\S+|https://\S+", value):
        raw_url = candidate.removeprefix("git+")
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/@]+@", raw_url):
            return True
    return False


def json_object(value: JsonValue | None, label: str, errors: list[str]) -> JsonObject | None:
    if not isinstance(value, dict):
        errors.append(f"{label} must be a JSON object")
        return None
    return value


def json_list(value: JsonValue | None, label: str, errors: list[str]) -> list[JsonValue] | None:
    if not isinstance(value, list):
        errors.append(f"{label} must be a JSON list")
        return None
    return value


def expect(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)
