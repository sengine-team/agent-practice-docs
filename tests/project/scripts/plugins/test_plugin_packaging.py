from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from scripts import build_plugin, plugin_spec
from tests.conftest import json_list, json_object, json_string, load_json_object

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import JsonObject

ROOT = Path(__file__).resolve().parents[4]
PLUGIN_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]
PUBLISHED_PLUGIN_VERSION = PLUGIN_VERSION
RELEASE_PIN = (ROOT / "release-pin.txt").read_text(encoding="utf-8").strip()
SEMANTIC_UVX_FROM = f"agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@{RELEASE_PIN}"
SEMANTIC_MCP_ARGS = ["--python", "3.13", "--from", SEMANTIC_UVX_FROM, "agent-practice-docs", "mcp"]
MCP_STARTUP_TIMEOUT_SEC = 600
MCP_TOOL_TIMEOUT_SEC = 600
ENTRYPOINT_SKILL = "skills/using-agent-practice-docs/SKILL.md"


def load_json(path: str) -> JsonObject:
    return load_json_object(ROOT / path)


def test_codex_plugin_manifest_references_semantic_mcp_and_skills() -> None:
    manifest = load_json(".codex-plugin/plugin.json")
    mcp_servers = json_object(manifest["mcpServers"])
    server = json_object(mcp_servers["agent-practice-docs"])

    assert manifest["name"] == "agent-practice-docs"
    assert manifest["version"] == PUBLISHED_PLUGIN_VERSION
    assert manifest["description"]
    assert manifest["skills"] == "./skills/"
    assert server["command"] == "uvx"
    assert server["args"] == SEMANTIC_MCP_ARGS
    assert server["startup_timeout_sec"] == MCP_STARTUP_TIMEOUT_SEC
    assert server["tool_timeout_sec"] == MCP_TOOL_TIMEOUT_SEC

    assert (ROOT / json_string(manifest["skills"])).exists()
    assert not (ROOT / ".mcp.json").exists()

    author = json_object(manifest["author"])
    assert author["name"] == "ntwest"
    assert manifest["repository"] == "https://github.com/sengine-team/agent-practice-docs"

    interface = json_object(manifest["interface"])
    assert interface["displayName"] == "Agent Practice Docs"
    assert interface["category"] == "Developer Tools"
    assert "Interactive" in json_list(interface["capabilities"])
    prompts = json_list(interface["defaultPrompt"])
    assert len(prompts) == 3
    assert all(isinstance(prompt, str) and len(prompt) <= 128 for prompt in prompts)


def test_agent_practice_docs_plugin_includes_using_agent_practice_docs_entrypoint_skill() -> None:
    skill_path = ROOT / ENTRYPOINT_SKILL

    assert skill_path.is_file()
    text = skill_path.read_text(encoding="utf-8")
    assert "name: using-agent-practice-docs" in text
    assert (
        "Use when starting work in a repo containing AGENT-PRACTICE-DOCS.md or agent-practice-docs.toml"
        in text
    )
    assert "Read `AGENT-PRACTICE-DOCS.md`" in text
    assert "doc-retirer" in text
    assert "doc-cleanup" in text
    assert "agent-practice-docs check" in text


def test_readme_documents_codex_generated_artifact_install_path() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "root Codex and Claude manifests both declare the semantic MCP server" in readme
    assert "`just install-local`" in readme
    assert "${XDG_DATA_HOME:-~/.local/share}/agent-practices/agent-practice-docs/" in readme


def test_claude_plugin_manifest_uses_published_semantic_uvx_target() -> None:
    manifest = load_json(".claude-plugin/plugin.json")
    mcp_servers = json_object(manifest["mcpServers"])
    server = json_object(mcp_servers["agent-practice-docs"])

    assert manifest["name"] == "agent-practice-docs"
    assert manifest["version"] == PUBLISHED_PLUGIN_VERSION
    assert manifest["description"]
    assert server["command"] == "uvx"
    assert server["args"] == SEMANTIC_MCP_ARGS
    assert server["startup_timeout_sec"] == MCP_STARTUP_TIMEOUT_SEC
    assert server["tool_timeout_sec"] == MCP_TOOL_TIMEOUT_SEC
    assert "cwd" not in server
    assert ".venv" not in json.dumps(server)


def test_default_repo_plugin_uses_the_release_pin(tmp_path: Path) -> None:
    target = tmp_path / "codex-repo"

    assert build_plugin.main(["--host", "codex", "--mode", "repo", "--target", str(target)]) == 0

    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / ".codex-plugin" / "plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    assert server["args"] == [
        "--python",
        "3.13",
        "--from",
        SEMANTIC_UVX_FROM,
        "agent-practice-docs",
        "mcp",
    ]


@pytest.mark.parametrize(
    ("ref", "override"),
    [
        ("v0.14.0", None),
        ("v0.14.0.dev0", "agent-practice-docs"),
    ],
)
def test_repo_plugin_selects_distribution_independently_of_url(
    tmp_path: Path, ref: str, override: str | None
) -> None:
    target = tmp_path / "codex-repo"
    repo_url = "https://example.com/renamed"
    build_plugin.build_plugin(
        plugin_spec.PluginBuildSpec(
            host="codex",
            mode="repo",
            local_source=ROOT,
            repo_url=repo_url,
            repo_ref=ref,
            distribution=override,
        ),
        target=target,
    )
    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / ".codex-plugin/plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    assert server["args"] == [
        "--python",
        "3.13",
        "--from",
        f"agent-practice-docs[semantic] @ git+{repo_url}@{ref}",
        "agent-practice-docs",
        "mcp",
    ]


def test_root_claude_marketplace_is_not_repo_root_source() -> None:
    assert not (ROOT / ".claude-plugin" / "marketplace.json").exists()


@pytest.mark.parametrize(
    ("distribution", "executable", "arguments"),
    [("agent-practice-docs", "agent-practice-docs", ["mcp"])],
)
def test_client_mode_plugin_names_installed_entry_point(
    tmp_path: Path, distribution: str, executable: str, arguments: list[str]
) -> None:
    """Client mode wires the MCP server to an already-installed console script.

    Isolated client containers cannot reach the private repo, and no uv process may
    outlive the launch, so the command must be the absolute path to a `uv tool install`ed
    `agent-practice-docs mcp` entry point rather than a `uvx` invocation.
    """
    tool_bin_dir = tmp_path / "tool-bin"
    tool_bin_dir.mkdir()
    entry_point = tool_bin_dir / executable
    entry_point.write_text("#!/usr/bin/env sh\necho agent-practice-docs\n", encoding="utf-8")
    entry_point.chmod(0o755)

    for host in ("codex", "claude"):
        target = tmp_path / f"{host}-client"
        manifest_dir = ".codex-plugin" if host == "codex" else ".claude-plugin"
        build_plugin.build_plugin(
            plugin_spec.PluginBuildSpec(
                host=host,
                mode="client",
                distribution=distribution,
                local_source=ROOT,
                repo_url="https://github.com/sengine-team/agent-practice-docs",
                repo_ref=f"v{PLUGIN_VERSION}",
                tool_bin_dir=str(tool_bin_dir),
            ),
            target=target,
        )
        manifest = load_json_object(
            target / "plugins" / "agent-practice-docs" / manifest_dir / "plugin.json"
        )
        server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
        assert server["command"] == str(entry_point)
        assert json_list(server["args"]) == arguments

        env = json_object(server["env"])
        assert env == {
            "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": "shared-cpu",
            "AGENT_PRACTICE_DOCS_EMBED_DEVICE": "cpu",
            "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
            "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
            "AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC": "30",
        }

        # No uv process is launched to serve the client-mode MCP server.
        blob = json.dumps(manifest)
        assert "uvx" not in blob
        assert '"command": "uv"' not in blob
        assert "git+" not in blob
        assert "[semantic]" not in blob


@pytest.mark.parametrize("host", ["codex", "claude"])
def test_client_mode_gpu_plugin_connects_to_the_gpu_owner(tmp_path: Path, host: str) -> None:
    tool_bin_dir = tmp_path / "tool-bin"
    tool_bin_dir.mkdir()
    entry_point = tool_bin_dir / "agent-practice-docs"
    entry_point.write_text("#!/usr/bin/env sh\n", encoding="utf-8")
    entry_point.chmod(0o755)
    target = tmp_path / f"{host}-gpu-client"
    manifest_dir = ".codex-plugin" if host == "codex" else ".claude-plugin"

    build_plugin.build_plugin(
        plugin_spec.PluginBuildSpec(
            host=host,
            mode="client",
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref=f"v{PLUGIN_VERSION}",
            tool_bin_dir=str(tool_bin_dir),
            client_device="gpu",
        ),
        target=target,
    )

    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / manifest_dir / "plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    env = json_object(server["env"])
    assert env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID"] == "shared-gpu"
    assert env["AGENT_PRACTICE_DOCS_EMBED_DEVICE"] == "cuda"


@pytest.mark.parametrize(
    ("client_device", "socket_id", "device"),
    [("cpu", "shared-cpu", "cpu"), ("gpu", "shared-gpu", "cuda")],
)
def test_client_mode_cli_selects_the_requested_daemon(
    tmp_path: Path,
    client_device: str,
    socket_id: str,
    device: str,
) -> None:
    tool_bin_dir = tmp_path / "tool-bin"
    tool_bin_dir.mkdir()
    entry_point = tool_bin_dir / "agent-practice-docs"
    entry_point.write_text("#!/usr/bin/env sh\n", encoding="utf-8")
    entry_point.chmod(0o755)
    target = tmp_path / f"claude-client-{client_device}"

    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "build_plugin.py"),
            "--host",
            "claude",
            "--mode",
            "client",
            "--target",
            str(target),
            "--tool-bin-dir",
            str(tool_bin_dir),
            "--client-device",
            client_device,
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / ".claude-plugin" / "plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    env = json_object(server["env"])
    assert env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID"] == socket_id
    assert env["AGENT_PRACTICE_DOCS_EMBED_DEVICE"] == device


def test_client_mode_rejects_unknown_device_before_replacing_target(tmp_path: Path) -> None:
    target = tmp_path / "existing-client"
    target.mkdir()
    sentinel = target / "preserve-me"
    sentinel.write_text("present", encoding="utf-8")

    with pytest.raises(ValueError, match="client device must be one of cpu, gpu"):
        build_plugin.build_plugin(
            plugin_spec.PluginBuildSpec(
                host="claude",
                mode="client",
                local_source=ROOT,
                repo_url="https://github.com/sengine-team/agent-practice-docs",
                repo_ref=f"v{PLUGIN_VERSION}",
                client_device="accelerator",
            ),
            target=target,
        )

    assert sentinel.read_text(encoding="utf-8") == "present"


def test_client_mode_missing_entry_point_names_the_path_and_install_command(
    tmp_path: Path,
) -> None:
    empty_bin_dir = tmp_path / "empty-tool-bin"
    empty_bin_dir.mkdir()

    with pytest.raises(
        ValueError, match=re.escape(str(empty_bin_dir / "agent-practice-docs"))
    ) as excinfo:
        build_plugin.build_plugin(
            plugin_spec.PluginBuildSpec(
                host="claude",
                mode="client",
                local_source=ROOT,
                repo_url="https://github.com/sengine-team/agent-practice-docs",
                repo_ref=f"v{PLUGIN_VERSION}",
                tool_bin_dir=str(empty_bin_dir),
            ),
            target=tmp_path / "claude-client",
        )
    assert "./install.sh client --host none" in str(excinfo.value)


def test_local_mode_missing_entry_point_names_the_path_and_install_command(
    tmp_path: Path,
) -> None:
    empty_bin_dir = tmp_path / "empty-local-bin"
    empty_bin_dir.mkdir()

    with pytest.raises(
        ValueError, match=re.escape(str(empty_bin_dir / "agent-practice-docs"))
    ) as excinfo:
        build_plugin.build_plugin(
            plugin_spec.PluginBuildSpec(
                host="claude",
                mode="local",
                local_source=ROOT,
                repo_url="https://github.com/sengine-team/agent-practice-docs",
                repo_ref="v0.2.3",
                local_bin_dir=str(empty_bin_dir),
            ),
            target=tmp_path / "claude-local",
        )
    assert "./install.sh local" in str(excinfo.value)


@pytest.mark.parametrize("mode", ["local", "client"])
def test_client_and_local_manifests_never_name_uv_or_uvx(tmp_path: Path, mode: str) -> None:
    """Neither client nor local mode may launch through a uv process (spec Testing step 2)."""
    tool_bin_dir: str | None = None
    if mode == "client":
        client_tool_bin_dir = tmp_path / "tool-bin"
        client_tool_bin_dir.mkdir()
        (client_tool_bin_dir / "agent-practice-docs").write_text(
            "#!/usr/bin/env sh\n", encoding="utf-8"
        )
        tool_bin_dir = str(client_tool_bin_dir)

    target = tmp_path / f"claude-{mode}"
    build_plugin.build_plugin(
        plugin_spec.PluginBuildSpec(
            host="claude",
            mode=mode,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref=f"v{PLUGIN_VERSION}",
            tool_bin_dir=tool_bin_dir,
        ),
        target=target,
    )
    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / ".claude-plugin" / "plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    assert server["command"] not in {"uv", "uvx"}
    assert Path(json_string(server["command"])).is_absolute()
    assert json_list(server["args"]) == ["mcp"]
