from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if not __package__:  # run by path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_practice_docs.core.type_defs import is_json_object, parse_json_object
from scripts.manifest_checks import expect, json_list, json_object, validate_mcp_server

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import JsonObject

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_NAME = "agent-practice-docs"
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
    expect(not (ROOT / ".mcp.json").exists(), "repo root must not contain .mcp.json", errors)
    expect(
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
    expect(
        (target / ".agent-practice-docs-plugin-build").is_file(),
        f"{target} missing build marker",
        errors,
    )
    expect(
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


def _first_marketplace_plugin(
    marketplace: JsonObject | None, target: Path, errors: list[str]
) -> JsonObject | None:
    if marketplace is None:
        return None
    plugins = json_list(marketplace.get("plugins"), f"{target} plugins", errors)
    if not plugins:
        return None
    return json_object(plugins[0], f"{target} first plugin", errors)


def _validate_codex_marketplace(
    marketplace: JsonObject | None, target: Path, errors: list[str]
) -> None:
    plugin = _first_marketplace_plugin(marketplace, target, errors)
    if plugin is None:
        return
    source = json_object(plugin.get("source"), f"{target} source", errors)
    if source is None:
        return
    expect(source.get("source") == "local", f"{target} Codex source must be local", errors)
    expect(
        source.get("path") == "./plugins/agent-practice-docs",
        f"{target} Codex source path is wrong",
        errors,
    )


def _validate_claude_marketplace(
    marketplace: JsonObject | None, target: Path, errors: list[str]
) -> None:
    plugin = _first_marketplace_plugin(marketplace, target, errors)
    if plugin is None:
        return
    expect(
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
    expect(manifest.get("name") == PLUGIN_NAME, f"{path} name must be {PLUGIN_NAME}", errors)
    expect(isinstance(manifest.get("version"), str), f"{path} version must be a string", errors)
    expect(isinstance(manifest.get("description"), str), f"{path} description missing", errors)
    validate_skill_payload(plugin_root, errors)
    if expect_skills:
        expect(manifest.get("skills") == "./skills/", f"{path} must reference ./skills/", errors)
        expect((plugin_root / "skills").is_dir(), f"{plugin_root} missing skills directory", errors)

    mcp_servers = json_object(manifest.get("mcpServers"), f"{path} mcpServers", errors)
    if mcp_servers is None:
        return
    server = json_object(
        mcp_servers.get(PLUGIN_NAME), f"{path} agent-practice-docs MCP server", errors
    )
    if server is None:
        return
    validate_mcp_server(server, path, mode, errors)


def validate_skill_payload(plugin_root: Path, errors: list[str]) -> None:
    required_process_docs = extract_skill_process_docs(plugin_root, errors)
    for relative_path in REQUIRED_SKILL_FILES:
        expect(
            (plugin_root / relative_path).is_file(),
            f"{plugin_root} missing required skill payload {relative_path}",
            errors,
        )
    for relative_path in FORBIDDEN_PUBLIC_SKILL_FILES:
        expect(
            not (plugin_root / relative_path).is_file(),
            f"{plugin_root} forbidden public skill payload {relative_path}",
            errors,
        )
    for relative_path in required_process_docs:
        expect(
            (plugin_root / relative_path).is_file(),
            f"{plugin_root} missing required skill process doc {relative_path}",
            errors,
        )


def _validate_hook_payload(plugin_root: Path, errors: list[str]) -> None:
    for relative_path in REQUIRED_HOOK_FILES:
        expect(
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
        expect(
            reference.startswith("docs/process/"),
            f"{plugin_root} skill reference must stay within docs/process: {reference}",
            errors,
        )
    return references


def _read_json(path: Path, errors: list[str]) -> JsonObject | None:
    try:
        data = parse_json_object(path.read_text(encoding="utf-8"), context=str(path))
    except FileNotFoundError:
        errors.append(f"{path} missing")
        return None
    except json.JSONDecodeError as exc:
        errors.append(f"{path} invalid JSON: {exc}")
        return None
    except TypeError:
        data = None
    if not is_json_object(data):
        errors.append(f"{path} must contain a JSON object")
        return None
    return data


if __name__ == "__main__":
    sys.exit(main())
