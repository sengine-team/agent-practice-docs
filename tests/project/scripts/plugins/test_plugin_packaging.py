from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import scripts.validate_plugin_artifacts as validate_plugin_artifacts
from scripts import build_plugin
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
PROCESS_DOCS = ("docs/process/context-curation.md", "docs/process/spec-lifecycle.md")
PROCESS_DOC_REF_RE = re.compile(r"`(docs/process/[A-Za-z0-9._/-]+\.md)`")
WORKFLOW_SKILLS = (
    "skills/context-curator/SKILL.md",
    "skills/doc-cleanup/SKILL.md",
    "skills/doc-retirer/SKILL.md",
    "skills/doc-migrator/SKILL.md",
    "skills/superpowers-adapter/SKILL.md",
    "skills/status-reconciler/SKILL.md",
)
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
    assert author["name"] == "sengine-team"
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
    assert "Local\nhost installs should still use `just install-local`" in readme
    assert "minimal `dist/claude-*` and\n`dist/codex-*` marketplace artifacts" in readme
    assert "copy the whole repo" in readme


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
        host="codex",
        mode="repo",
        target=target,
        local_source=ROOT,
        repo_url=repo_url,
        repo_ref=ref,
        distribution=override,
        cachebuster=None,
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
            host=host,
            mode="client",
            distribution=distribution,
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref=f"v{PLUGIN_VERSION}",
            tool_bin_dir=str(tool_bin_dir),
            cachebuster=None,
        )
        manifest = load_json_object(
            target / "plugins" / "agent-practice-docs" / manifest_dir / "plugin.json"
        )
        server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
        assert server["command"] == str(entry_point)
        assert json_list(server["args"]) == arguments

        env = json_object(server["env"])
        assert env == {
            "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": "/cache/shared-ai/embed-daemon",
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
        host=host,
        mode="client",
        target=target,
        local_source=ROOT,
        repo_url="https://github.com/sengine-team/agent-practice-docs",
        repo_ref=f"v{PLUGIN_VERSION}",
        tool_bin_dir=str(tool_bin_dir),
        client_device="gpu",
        cachebuster=None,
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
            host="claude",
            mode="client",
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref=f"v{PLUGIN_VERSION}",
            client_device="accelerator",
            cachebuster=None,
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
            host="claude",
            mode="client",
            target=tmp_path / "claude-client",
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref=f"v{PLUGIN_VERSION}",
            tool_bin_dir=str(empty_bin_dir),
            cachebuster=None,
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
            host="claude",
            mode="local",
            target=tmp_path / "claude-local",
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref="v0.2.3",
            local_bin_dir=str(empty_bin_dir),
            cachebuster=None,
        )
    assert "uv sync --project" in str(excinfo.value)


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
        host="claude",
        mode=mode,
        target=target,
        local_source=ROOT,
        repo_url="https://github.com/sengine-team/agent-practice-docs",
        repo_ref=f"v{PLUGIN_VERSION}",
        tool_bin_dir=tool_bin_dir,
        cachebuster=None,
    )
    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / ".claude-plugin" / "plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    assert server["command"] not in {"uv", "uvx"}
    assert Path(json_string(server["command"])).is_absolute()
    assert json_list(server["args"]) == ["mcp"]


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_plugin_includes_process_docs_referenced_by_skills(tmp_path: Path, mode: str) -> None:
    for host in ("codex", "claude"):
        target = tmp_path / f"{host}-{mode}"
        build_plugin.build_plugin(
            host=host,
            mode=mode,
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref="v0.2.3",
            cachebuster=None,
        )
        plugin_root = target / "plugins" / "agent-practice-docs"

        references = _skill_process_references(plugin_root)
        assert references, f"{host} plugin has no process doc references"
        for reference in references:
            assert (plugin_root / reference).is_file(), f"{host} plugin missing {reference}"

        for reference in PROCESS_DOCS:
            assert (plugin_root / reference).is_file(), (
                f"{host} plugin missing required process doc {reference}"
            )

        for skill_file in WORKFLOW_SKILLS:
            skill_text = (plugin_root / skill_file).read_text(encoding="utf-8")
            assert any(
                match.group(1).startswith("docs/process/")
                for match in PROCESS_DOC_REF_RE.finditer(skill_text)
            )
            if skill_file == "skills/context-curator/SKILL.md":
                assert "spec-retirer" not in skill_text
                assert "doc-retirer" in skill_text
                assert "kind=spec" in skill_text

        assert (plugin_root / ENTRYPOINT_SKILL).is_file()
        assert not (plugin_root / "skills" / "spec-retirer" / "SKILL.md").exists()


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_plugin_copies_using_agent_practice_docs_deferred_discovery_contract(
    tmp_path: Path, mode: str
) -> None:
    """Contract: docs/architecture/mcp-cli-parity.md (deferred tool discovery).

    The deferred-catalog discovery gate must survive packaging into both the
    Codex and Claude artifacts, not just live in the source skill.
    """
    for host in ("codex", "claude"):
        target = tmp_path / f"{host}-{mode}"
        build_plugin.build_plugin(
            host=host,
            mode=mode,
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref="v0.2.3",
            cachebuster=None,
        )
        plugin_root = target / "plugins" / "agent-practice-docs"
        raw = (plugin_root / ENTRYPOINT_SKILL).read_text(encoding="utf-8").lower()
        text = " ".join(raw.split())

        assert "tool_search" in text, f"{host}/{mode} lost the Codex discovery name"
        assert "toolsearch" in text, f"{host}/{mode} lost the Claude discovery name"
        assert "initial tool catalog" in text
        assert "not evidence" in text
        assert "already visible, call them directly" in text
        assert "search the host's deferred tool catalog" in text
        assert "fall back to the `agent-practice-docs` cli only when discovery" in text
        assert "reach for this section only after step 2 of the discovery gate" in text

        # Discovery names a capability, not one tool: the Codex execution
        # wrapper's `ALL_TOOLS` array must survive packaging for both hosts.
        assert "all_tools" in text, f"{host}/{mode} lost the ALL_TOOLS mechanism"


def test_validate_skill_payload_rejects_missing_process_docs(tmp_path: Path) -> None:
    plugin_root = tmp_path / "plugin"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "build_plugin.py"),
            "--host",
            "codex",
            "--mode",
            "local",
            "--target",
            str(plugin_root),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    plugin_root = plugin_root / "plugins" / "agent-practice-docs"

    errors: list[str] = []
    validate_plugin_artifacts.validate_skill_payload(plugin_root, errors)
    assert not errors

    (plugin_root / "docs" / "process" / "context-curation.md").unlink()

    errors = []
    validate_plugin_artifacts.validate_skill_payload(plugin_root, errors)
    assert any(
        "missing required skill process doc docs/process/context-curation.md" in error
        for error in errors
    )


def test_validate_skill_payload_requires_new_public_skills_and_rejects_spec_retire(
    tmp_path: Path,
) -> None:
    plugin_root = tmp_path / "plugin"
    process_dir = plugin_root / "docs" / "process"
    process_dir.mkdir(parents=True)
    for process_doc in PROCESS_DOCS:
        (plugin_root / process_doc).write_text("# Process\n", encoding="utf-8")

    for skill_file in validate_plugin_artifacts.REQUIRED_SKILL_FILES:
        path = plugin_root / skill_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Skill\n", encoding="utf-8")

    assert (
        "skills/using-agent-practice-docs/SKILL.md"
        in validate_plugin_artifacts.REQUIRED_SKILL_FILES
    )
    assert "skills/doc-cleanup/SKILL.md" in validate_plugin_artifacts.REQUIRED_SKILL_FILES
    assert "skills/doc-retirer/SKILL.md" in validate_plugin_artifacts.REQUIRED_SKILL_FILES
    assert "skills/spec-retirer/SKILL.md" not in validate_plugin_artifacts.REQUIRED_SKILL_FILES

    errors: list[str] = []
    validate_plugin_artifacts.validate_skill_payload(plugin_root, errors)
    assert not errors

    spec_retirer = plugin_root / "skills" / "spec-retirer" / "SKILL.md"
    spec_retirer.parent.mkdir(parents=True)
    spec_retirer.write_text("# Old public skill\n", encoding="utf-8")

    errors = []
    validate_plugin_artifacts.validate_skill_payload(plugin_root, errors)
    assert any(
        "forbidden public skill payload skills/spec-retirer/SKILL.md" in error for error in errors
    )


def test_process_doc_reference_extraction_accepts_markdown_links(tmp_path: Path) -> None:
    plugin_root = tmp_path / "plugin"
    skill_dir = plugin_root / "skills" / "context-curator"
    skill_dir.mkdir(parents=True)
    process_dir = plugin_root / "docs" / "process"
    process_dir.mkdir(parents=True)
    for process_doc in PROCESS_DOCS:
        (plugin_root / process_doc).write_text("# Process\n", encoding="utf-8")

    for skill_file in validate_plugin_artifacts.REQUIRED_SKILL_FILES:
        path = plugin_root / skill_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Skill\n", encoding="utf-8")
    (skill_dir / "SKILL.md").write_text(
        "Read [context curation](docs/process/context-curation.md) "
        "and bare docs/process/spec-lifecycle.md.\n",
        encoding="utf-8",
    )

    references = validate_plugin_artifacts.extract_skill_process_docs(plugin_root, [])

    assert references == set(PROCESS_DOCS)


@pytest.mark.parametrize("host", ["codex", "claude"])
def test_plugin_bundles_license_and_notice(tmp_path: Path, host: str) -> None:
    target = tmp_path / host
    assert build_plugin.main(["--host", host, "--mode", "local", "--target", str(target)]) == 0
    plugin_root = target / "plugins" / "agent-practice-docs"
    manifest = load_json_object(plugin_root / f".{host}-plugin" / "plugin.json")

    assert manifest["license"] == "Apache-2.0"
    for name in ("LICENSE", "NOTICE"):
        assert (plugin_root / name).read_bytes() == (ROOT / name).read_bytes()


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_plugin_bundles_completion_gate_hook(tmp_path: Path, mode: str) -> None:
    for host in ("codex", "claude"):
        target = tmp_path / f"{host}-{mode}"
        build_plugin.build_plugin(
            host=host,
            mode=mode,
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/agent-practice-docs",
            repo_ref="v0.2.3",
            cachebuster=None,
        )
        plugin_root = target / "plugins" / "agent-practice-docs"

        assert (plugin_root / "hooks" / "hooks.json").is_file(), (
            f"{host}/{mode} plugin missing hooks/hooks.json"
        )
        assert (plugin_root / "hooks" / "completion_gate.py").is_file(), (
            f"{host}/{mode} plugin missing hooks/completion_gate.py"
        )


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_codex_completion_gate_hook_command_runs_from_session_cwd(
    tmp_path: Path, mode: str
) -> None:
    target = tmp_path / f"codex-{mode}"
    build_plugin.build_plugin(
        host="codex",
        mode=mode,
        target=target,
        local_source=ROOT,
        repo_url="https://github.com/sengine-team/agent-practice-docs",
        repo_ref="v0.2.3",
        cachebuster=None,
    )
    hooks = json.loads(
        (target / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json").read_text(
            encoding="utf-8"
        )
    )
    session_repo = tmp_path / "session-repo"
    session_repo.mkdir()

    plugin_root = target / "plugins" / "agent-practice-docs"

    for event in ("SessionStart", "Stop"):
        hook = hooks["hooks"][event][0]["hooks"][0]
        assert "args" not in hook
        assert hook["command"].startswith("python3 ")
        assert "${CLAUDE_PLUGIN_ROOT}" in hook["command"]

    stop_hook = hooks["hooks"]["Stop"][0]["hooks"][0]
    result = subprocess.run(
        stop_hook["command"],
        input='{"stop_hook_active":true}',
        text=True,
        cwd=session_repo,
        capture_output=True,
        shell=True,
        check=False,
        env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(plugin_root)},
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_codex_hook_command_carries_no_build_time_absolute_path(tmp_path: Path, mode: str) -> None:
    """The Codex hook must not bake in the path the plugin was built at.

    One directory is mounted at two paths here: containers see the checkout at
    /workspaces/..., the host sees the same files at /mnt/work/projects/....
    A build-time absolute path therefore works on exactly one side. A build inside
    a container wrote /workspaces/... into the SessionStart hook, and on the host
    python3 could not open that file and exited 2 on every new Codex session.
    There is no build that satisfies both sides, so the path has to be resolved
    when the hook runs rather than when it is built.
    """
    target = tmp_path / f"codex-{mode}"
    build_plugin.build_plugin(
        host="codex",
        mode=mode,
        target=target,
        local_source=ROOT,
        repo_url="https://github.com/sengine-team/agent-practice-docs",
        repo_ref="v0.2.3",
        cachebuster=None,
    )
    hooks = json.loads(
        (target / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json").read_text(
            encoding="utf-8"
        )
    )
    for event in ("SessionStart", "Stop"):
        command = hooks["hooks"][event][0]["hooks"][0]["command"]
        assert str(target) not in command
        assert str(tmp_path) not in command


def test_codex_hook_still_runs_after_the_plugin_tree_moves(tmp_path: Path) -> None:
    """The real failure, reduced: build in one place, run from another.

    This is what crossing the host and container mount boundary looks like, and
    what a build-time absolute path cannot survive.
    """
    target = tmp_path / "built-here"
    build_plugin.build_plugin(
        host="codex",
        mode="local",
        target=target,
        local_source=ROOT,
        repo_url="https://github.com/sengine-team/agent-practice-docs",
        repo_ref="v0.2.3",
        cachebuster=None,
    )
    moved = tmp_path / "running-there"
    shutil.move(str(target), str(moved))
    session_repo = tmp_path / "session-repo"
    session_repo.mkdir()

    stop_hook = json.loads(
        (moved / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json").read_text(
            encoding="utf-8"
        )
    )["hooks"]["Stop"][0]["hooks"][0]
    result = subprocess.run(
        stop_hook["command"],
        input='{"stop_hook_active":true}',
        text=True,
        cwd=session_repo,
        capture_output=True,
        shell=True,
        check=False,
        env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(moved / "plugins" / "agent-practice-docs")},
    )
    assert result.returncode == 0, result.stderr


def test_build_plugin_runs_without_the_agent_practice_docs_package_installed(
    tmp_path: Path,
) -> None:
    """The script that builds the distribution must not need it already installed.

    The checkout's .venv sits inside the repo and is shared across the same two
    mount paths, and agent-practice-docs is installed into it as an editable pointing at the
    host path. Inside a container that path does not exist, so `import agent_practice_docs`
    fails and the plugin install dies with ModuleNotFoundError before it builds
    anything. Nothing in the builder needs the package at runtime.
    """
    target = tmp_path / "codex-local"
    script = ROOT / "scripts" / "build_plugin.py"
    program = "\n".join(
        [
            "import runpy, sys",
            "sys.modules['agent-practice-docs'] = None",
            "sys.modules['agent_practice_docs.core.type_defs'] = None",
            "sys.argv = ['build_plugin.py', '--host', 'codex', '--mode', 'local',"
            f" '--target', {str(target)!r}, '--local-source', {str(ROOT)!r}]",
            f"runpy.run_path({str(script)!r}, run_name='__main__')",
        ]
    )
    result = subprocess.run(
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (target / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json").is_file()


def _skill_process_references(plugin_root: Path) -> set[str]:
    references: set[str] = set()
    for path in WORKFLOW_SKILLS:
        skill_path = plugin_root / path
        references.update(PROCESS_DOC_REF_RE.findall(skill_path.read_text(encoding="utf-8")))
    return references
