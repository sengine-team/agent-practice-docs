from __future__ import annotations

import json
import tomllib
from pathlib import Path

from docgraph.type_defs import JsonObject
from tests.conftest import json_list, json_object, json_string, load_json_object

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]
SEMANTIC_UVX_FROM = (
    f"docgraph-mcp[semantic] @ git+https://github.com/sengine-team/docgraph-mcp@v{PLUGIN_VERSION}"
)
SEMANTIC_MCP_ARGS = ["--from", SEMANTIC_UVX_FROM, "docgraph-mcp"]
MCP_STARTUP_TIMEOUT_SEC = 180
MCP_TOOL_TIMEOUT_SEC = 600


def load_json(path: str) -> JsonObject:
    return load_json_object(ROOT / path)


def test_codex_plugin_manifest_references_semantic_mcp_and_skills() -> None:
    manifest = load_json(".codex-plugin/plugin.json")
    mcp_servers = json_object(manifest["mcpServers"])
    server = json_object(mcp_servers["docgraph"])

    assert manifest["name"] == "docgraph"
    assert manifest["version"] == PLUGIN_VERSION
    assert manifest["description"]
    assert manifest["skills"] == "./skills/"
    assert server["command"] == "uvx"
    assert server["args"] == SEMANTIC_MCP_ARGS
    assert server["startup_timeout_sec"] == MCP_STARTUP_TIMEOUT_SEC
    assert server["tool_timeout_sec"] == MCP_TOOL_TIMEOUT_SEC

    assert (ROOT / json_string(manifest["skills"])).exists()
    assert not (ROOT / ".mcp.json").exists()

    author = json_object(manifest["author"])
    assert author["name"] == "sengine-team"
    assert manifest["repository"] == "https://github.com/sengine-team/docgraph-mcp"

    interface = json_object(manifest["interface"])
    assert interface["displayName"] == "docgraph"
    assert interface["category"] == "Developer Tools"
    assert "Interactive" in json_list(interface["capabilities"])
    prompts = json_list(interface["defaultPrompt"])
    assert len(prompts) == 3
    assert all(isinstance(prompt, str) and len(prompt) <= 128 for prompt in prompts)


def test_readme_documents_codex_generated_artifact_install_path() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "root Codex and Claude manifests both declare the semantic MCP server" in readme
    assert "Local\nhost installs should still use `make install`" in readme
    assert "minimal `dist/claude-*` and\n`dist/codex-*` marketplace artifacts" in readme
    assert "copy the whole repo" in readme


def test_claude_plugin_manifest_uses_published_semantic_uvx_target() -> None:
    manifest = load_json(".claude-plugin/plugin.json")
    mcp_servers = json_object(manifest["mcpServers"])
    server = json_object(mcp_servers["docgraph"])

    assert manifest["name"] == "docgraph"
    assert manifest["version"] == PLUGIN_VERSION
    assert manifest["description"]
    assert server["command"] == "uvx"
    assert server["args"] == SEMANTIC_MCP_ARGS
    assert server["startup_timeout_sec"] == MCP_STARTUP_TIMEOUT_SEC
    assert server["tool_timeout_sec"] == MCP_TOOL_TIMEOUT_SEC
    assert "cwd" not in server
    assert ".venv" not in json.dumps(server)


def test_root_claude_marketplace_is_not_repo_root_source() -> None:
    assert not (ROOT / ".claude-plugin" / "marketplace.json").exists()
