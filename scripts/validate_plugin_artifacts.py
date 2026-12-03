from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_NAME = "agent-practice-docs"
MCP_STARTUP_TIMEOUT_SEC = 600
MCP_TOOL_TIMEOUT_SEC = 600
PROCESS_DOC_REFERENCE_RE = re.compile(r"`?((?:\./)?docs/process/[A-Za-z0-9._/-]+\.md)`?")
REQUIRED_SKILL_FILES = (
    "skills/using-agent-practice-docs/SKILL.md",
    "skills/context-curator/SKILL.md",
    "skills/doc-cleanup/SKILL.md",
    "skills/doc-retirer/SKILL.md",
    "skills/superpowers-adapter/SKILL.md",
    "skills/doc-migrator/SKILL.md",
    "skills/doc-migrator/agents/openai.yaml",
    "skills/status-reconciler/SKILL.md",
)
FORBIDDEN_PUBLIC_SKILL_FILES = ("skills/spec-retirer/SKILL.md",)
REQUIRED_HOOK_FILES = (
    "hooks/hooks.json",
    "hooks/completion_gate.py",
)


def main() -> int:
    errors: list[str] = []
    _validate_source_plugins(errors)
    # D9: client and bridge artifacts are intentionally not validated here. Validating a
    # client build requires a real installed entry point in the build environment, which CI
    # cannot assume.
    for host in ("codex", "claude"):
        for mode in ("local", "repo"):
            _validate_staged_marketplace(host=host, mode=mode, errors=errors)

    if errors:
        for error in errors:
            print(f"plugin artifact validation failed: {error}", file=sys.stderr)
        return 1
    print("Repo-owned plugin artifact validation passed")
    return 0


def _validate_source_plugins(errors: list[str]) -> None:
    _expect(not (ROOT / ".mcp.json").exists(), "repo root must not contain .mcp.json", errors)
    _expect(
        not (ROOT / ".claude-plugin" / "marketplace.json").exists(),
        "root Claude marketplace must not point at the whole repo",
        errors,
    )
    _validate_manifest(
        ROOT / ".codex-plugin" / "plugin.json",
        plugin_root=ROOT,
        expect_skills=True,
        mode=None,
        errors=errors,
    )
    _validate_manifest(
        ROOT / ".claude-plugin" / "plugin.json",
        plugin_root=ROOT,
        expect_skills=False,
        mode=None,
        errors=errors,
    )


def _dist_dir() -> Path:
    """Where the build targets staged their artifacts.

    Reads the same AGENT_PRACTICE_DOCS_DIST_DIR that install.sh and the justfile honour, so the
    validator looks where the build actually wrote rather than assuming dist/.
    """
    override = os.environ.get("AGENT_PRACTICE_DOCS_DIST_DIR")
    return Path(override) if override else ROOT / "dist"


def _validate_staged_marketplace(*, host: str, mode: str, errors: list[str]) -> None:
    target = _dist_dir() / f"{host}-{mode}"
    plugin_root = target / "plugins" / PLUGIN_NAME
    _expect(
        (target / ".agent-practice-docs-plugin-build").is_file(),
        f"{target} missing build marker",
        errors,
    )
    _expect(
        not (plugin_root / ".mcp.json").exists(),
        f"{plugin_root} must not contain .mcp.json",
        errors,
    )

    if host == "codex":
        marketplace = _read_json(target / ".agents" / "plugins" / "marketplace.json", errors)
        _validate_codex_marketplace(marketplace, target, errors)
        _validate_manifest(
            plugin_root / ".codex-plugin" / "plugin.json",
            plugin_root=plugin_root,
            expect_skills=True,
            mode=mode,
            errors=errors,
        )
    else:
        marketplace = _read_json(target / ".claude-plugin" / "marketplace.json", errors)
        _validate_claude_marketplace(marketplace, target, errors)
        _validate_manifest(
            plugin_root / ".claude-plugin" / "plugin.json",
            plugin_root=plugin_root,
            expect_skills=False,
            mode=mode,
            errors=errors,
        )
    _validate_hook_payload(plugin_root, errors)


def _validate_codex_marketplace(
    marketplace: JsonObject | None, target: Path, errors: list[str]
) -> None:
    if marketplace is None:
        return
    plugins = _json_list(marketplace.get("plugins"), f"{target} plugins", errors)
    if not plugins:
        return
    plugin = _json_object(plugins[0], f"{target} first plugin", errors)
    if plugin is None:
        return
    source = _json_object(plugin.get("source"), f"{target} source", errors)
    if source is None:
        return
    _expect(source.get("source") == "local", f"{target} Codex source must be local", errors)
    _expect(
        source.get("path") == "./plugins/agent-practice-docs",
        f"{target} Codex source path is wrong",
        errors,
    )


def _validate_claude_marketplace(
    marketplace: JsonObject | None, target: Path, errors: list[str]
) -> None:
    if marketplace is None:
        return
    plugins = _json_list(marketplace.get("plugins"), f"{target} plugins", errors)
    if not plugins:
        return
    plugin = _json_object(plugins[0], f"{target} first plugin", errors)
    if plugin is None:
        return
    _expect(
        plugin.get("source") == "./plugins/agent-practice-docs",
        f"{target} Claude marketplace must source the minimal plugin directory",
        errors,
    )


def _validate_manifest(
    path: Path,
    *,
    plugin_root: Path,
    expect_skills: bool,
    mode: str | None,
    errors: list[str],
) -> None:
    manifest = _read_json(path, errors)
    if manifest is None:
        return
    _expect(manifest.get("name") == PLUGIN_NAME, f"{path} name must be {PLUGIN_NAME}", errors)
    _expect(isinstance(manifest.get("version"), str), f"{path} version must be a string", errors)
    _expect(isinstance(manifest.get("description"), str), f"{path} description missing", errors)
    _validate_skill_payload(plugin_root, errors)
    if expect_skills:
        _expect(manifest.get("skills") == "./skills/", f"{path} must reference ./skills/", errors)
        _expect(
            (plugin_root / "skills").is_dir(), f"{plugin_root} missing skills directory", errors
        )

    mcp_servers = _json_object(manifest.get("mcpServers"), f"{path} mcpServers", errors)
    if mcp_servers is None:
        return
    server = _json_object(
        mcp_servers.get(PLUGIN_NAME), f"{path} agent-practice-docs MCP server", errors
    )
    if server is None:
        return
    _validate_mcp_server(server, path, mode, errors)


def _validate_skill_payload(plugin_root: Path, errors: list[str]) -> None:
    required_process_docs = extract_skill_process_docs(plugin_root, errors)
    for relative_path in REQUIRED_SKILL_FILES:
        _expect(
            (plugin_root / relative_path).is_file(),
            f"{plugin_root} missing required skill payload {relative_path}",
            errors,
        )
    for relative_path in FORBIDDEN_PUBLIC_SKILL_FILES:
        _expect(
            not (plugin_root / relative_path).is_file(),
            f"{plugin_root} forbidden public skill payload {relative_path}",
            errors,
        )
    for relative_path in required_process_docs:
        _expect(
            (plugin_root / relative_path).is_file(),
            f"{plugin_root} missing required skill process doc {relative_path}",
            errors,
        )


def validate_skill_payload(plugin_root: Path, errors: list[str]) -> None:
    _validate_skill_payload(plugin_root, errors)


def _validate_hook_payload(plugin_root: Path, errors: list[str]) -> None:
    for relative_path in REQUIRED_HOOK_FILES:
        _expect(
            (plugin_root / relative_path).is_file(),
            f"{plugin_root} missing required hook file {relative_path}",
            errors,
        )


def extract_skill_process_docs(plugin_root: Path, errors: list[str]) -> set[str]:
    references: set[str] = set()
    for relative_path in REQUIRED_SKILL_FILES:
        skill_path = plugin_root / relative_path
        if not skill_path.is_file():
            # _validate_skill_payload will emit explicit missing-file errors.
            continue
        text = skill_path.read_text(encoding="utf-8")
        references.update(
            reference.removeprefix("./") for reference in PROCESS_DOC_REFERENCE_RE.findall(text)
        )
    for reference in references:
        _expect(
            reference.startswith("docs/process/"),
            f"{plugin_root} skill reference must stay within docs/process: {reference}",
            errors,
        )
    return references


def _validate_mcp_server(
    server: JsonObject, path: Path, mode: str | None, errors: list[str]
) -> None:
    command = server.get("command")
    args = _json_list(server.get("args"), f"{path} MCP args", errors)
    if args is None:
        return
    arg_strings = [item for item in args if isinstance(item, str)]
    _expect(len(arg_strings) == len(args), f"{path} MCP args must be strings", errors)
    _validate_mcp_env(server.get("env"), path, errors)
    _expect(
        server.get("startup_timeout_sec") == MCP_STARTUP_TIMEOUT_SEC,
        f"{path} MCP startup_timeout_sec must be {MCP_STARTUP_TIMEOUT_SEC}",
        errors,
    )
    _expect(
        server.get("tool_timeout_sec") == MCP_TOOL_TIMEOUT_SEC,
        f"{path} MCP tool_timeout_sec must be {MCP_TOOL_TIMEOUT_SEC}",
        errors,
    )
    if command == "uv":
        _expect(
            arg_strings[-2:] == ["agent-practice-docs", "mcp"],
            f"{path} MCP args must run agent-practice-docs mcp",
            errors,
        )
        _validate_local_uv_args(arg_strings, path, errors)
    elif command == "uvx":
        _validate_repo_uvx_args(arg_strings, path, errors)
    else:
        _validate_entry_point_command(command, arg_strings, mode, path, errors)


def _validate_mcp_env(value: JsonValue | None, path: Path, errors: list[str]) -> None:
    """Check the env block the completion gate reads back out of this manifest.

    scripts/completion_gate.py skips a manifest whose env is not a string-to-string
    mapping, and a skipped manifest means the agent-practice-docs CLI runs without the shared
    daemon settings and spawns its own embedding daemon. Catch the shape at build time.
    """
    if value is None:
        return
    env = _json_object(value, f"{path} MCP env", errors)
    if env is None:
        return
    for key, item in env.items():
        _expect(
            isinstance(item, str),
            f"{path} MCP env value for {key} must be a string",
            errors,
        )


def _validate_entry_point_command(
    command: JsonValue | None,
    arg_strings: list[str],
    mode: str | None,
    path: Path,
    errors: list[str],
) -> None:
    if not isinstance(command, str):
        errors.append(
            f"{path} MCP command must be uv, uvx, or an installed agent-practice-docs path"
        )
        return
    command_path = Path(command)
    _expect(command_path.is_absolute(), f"{path} MCP command must be an absolute path", errors)
    _expect(
        command_path.name == "agent-practice-docs",
        f"{path} MCP command must be an installed agent-practice-docs entry point",
        errors,
    )
    _expect(
        arg_strings == ["mcp"], f"{path} installed entry point must run the mcp subcommand", errors
    )
    if mode == "local":
        _expect(
            command_path.is_relative_to(ROOT),
            f"{path} local MCP command must be under {ROOT}",
            errors,
        )


def _validate_local_uv_args(arg_strings: list[str], path: Path, errors: list[str]) -> None:
    _expect(arg_strings[:1] == ["run"], f"{path} local MCP args must start with uv run", errors)
    _expect("--project" in arg_strings, f"{path} local MCP args must include --project", errors)
    _expect("--extra" in arg_strings, f"{path} local MCP args must include --extra", errors)
    if "--extra" in arg_strings:
        extra_index = arg_strings.index("--extra")
        if extra_index + 1 >= len(arg_strings):
            errors.append(f"{path} local MCP --extra must have a value")
        else:
            _expect(
                arg_strings[extra_index + 1] == "semantic",
                f"{path} local MCP extra must be semantic",
                errors,
            )


def _validate_repo_uvx_args(arg_strings: list[str], path: Path, errors: list[str]) -> None:
    _expect("--from" in arg_strings, f"{path} MCP args must include --from", errors)
    if "--from" not in arg_strings:
        return
    from_index = arg_strings.index("--from")
    if from_index + 1 >= len(arg_strings):
        errors.append(f"{path} MCP --from must have a package spec")
        return
    from_spec = arg_strings[from_index + 1]
    distribution = from_spec.split("[", 1)[0]
    _expect(
        distribution == "agent-practice-docs",
        f"{path} unsupported MCP distribution",
        errors,
    )
    launcher = [distribution, "mcp"]
    _expect(arg_strings[from_index + 2 :] == launcher, f"{path} invalid MCP launcher", errors)
    _expect("[semantic]" in from_spec, f"{path} MCP from-spec must include [semantic]", errors)
    _expect(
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


def _read_json(path: Path, errors: list[str]) -> JsonObject | None:
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        errors.append(f"{path} missing")
        return None
    except json.JSONDecodeError as exc:
        errors.append(f"{path} invalid JSON: {exc}")
        return None
    if not is_json_object(data):
        errors.append(f"{path} must contain a JSON object")
        return None
    return data


def _json_object(value: JsonValue | None, label: str, errors: list[str]) -> JsonObject | None:
    if not isinstance(value, dict):
        errors.append(f"{label} must be a JSON object")
        return None
    return value


def _json_list(value: JsonValue | None, label: str, errors: list[str]) -> list[JsonValue] | None:
    if not isinstance(value, list):
        errors.append(f"{label} must be a JSON list")
        return None
    return value


def _expect(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)


if __name__ == "__main__":
    sys.exit(main())
