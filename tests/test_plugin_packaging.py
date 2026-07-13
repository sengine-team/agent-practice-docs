from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import scripts.validate_plugin_artifacts as validate_plugin_artifacts
from docgraph.type_defs import JsonObject
from scripts import build_plugin
from tests.conftest import json_list, json_object, json_string, load_json_object

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]
SEMANTIC_UVX_FROM = (
    f"docgraph-mcp[semantic] @ git+https://github.com/sengine-team/docgraph-mcp@v{PLUGIN_VERSION}"
)
SEMANTIC_MCP_ARGS = ["--python", "3.13", "--from", SEMANTIC_UVX_FROM, "docgraph-mcp"]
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
ENTRYPOINT_SKILL = "skills/using-docgraph/SKILL.md"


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


def test_docgraph_plugin_includes_using_docgraph_entrypoint_skill() -> None:
    skill_path = ROOT / ENTRYPOINT_SKILL

    assert skill_path.is_file()
    text = skill_path.read_text(encoding="utf-8")
    assert "name: using-docgraph" in text
    assert "Use when starting work in a repo containing DOCGRAPH.md or docgraph.toml" in text
    assert "Read `DOCGRAPH.md`" in text
    assert "doc-retirer" in text
    assert "doc-cleanup" in text
    assert "docgraph check" in text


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


def test_client_mode_plugin_uses_find_links_base_wheel(tmp_path: Path) -> None:
    """Client mode wires the MCP server to the owner-published base wheel.

    Isolated client containers cannot reach the private repo, so the command must
    resolve docgraph-mcp from a shared --find-links dir (no git, no [semantic]/torch).
    """
    wheel_dir = "/cache/shared-ai/docgraph-dist"
    for host in ("codex", "claude"):
        target = tmp_path / f"{host}-client"
        manifest_dir = ".codex-plugin" if host == "codex" else ".claude-plugin"
        build_plugin.build_plugin(
            host=host,
            mode="client",
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/docgraph-mcp",
            repo_ref=f"v{PLUGIN_VERSION}",
            wheel_dir=wheel_dir,
            cachebuster=None,
        )
        manifest = load_json_object(
            target / "plugins" / "docgraph" / manifest_dir / "plugin.json"
        )
        server = json_object(json_object(manifest["mcpServers"])["docgraph"])
        assert server["command"] == "uvx"
        assert json_list(server["args"]) == [
            "--python",
            "3.13",
            "--find-links",
            wheel_dir,
            "--from",
            "docgraph-mcp",
            "docgraph-mcp",
        ]
        # No repo dependency and no torch extra in the client command.
        joined = " ".join(json_string(arg) for arg in json_list(server["args"]))
        assert "git+" not in joined
        assert "[semantic]" not in joined


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_plugin_includes_process_docs_referenced_by_skills(tmp_path: Path, mode: str) -> None:
    for host in ("codex", "claude"):
        target = tmp_path / f"{host}-{mode}"
        build_plugin.build_plugin(
            host=host,
            mode=mode,
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/docgraph-mcp",
            repo_ref="v0.2.3",
            cachebuster=None,
        )
        plugin_root = target / "plugins" / "docgraph"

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
    plugin_root = plugin_root / "plugins" / "docgraph"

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

    assert "skills/using-docgraph/SKILL.md" in validate_plugin_artifacts.REQUIRED_SKILL_FILES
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


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_plugin_bundles_completion_gate_hook(tmp_path: Path, mode: str) -> None:
    for host in ("codex", "claude"):
        target = tmp_path / f"{host}-{mode}"
        build_plugin.build_plugin(
            host=host,
            mode=mode,
            target=target,
            local_source=ROOT,
            repo_url="https://github.com/sengine-team/docgraph-mcp",
            repo_ref="v0.2.3",
            cachebuster=None,
        )
        plugin_root = target / "plugins" / "docgraph"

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
        repo_url="https://github.com/sengine-team/docgraph-mcp",
        repo_ref="v0.2.3",
        cachebuster=None,
    )
    hooks = json.loads(
        (target / "plugins" / "docgraph" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    )
    session_repo = tmp_path / "session-repo"
    session_repo.mkdir()

    for event in ("SessionStart", "Stop"):
        hook = hooks["hooks"][event][0]["hooks"][0]
        assert "args" not in hook
        assert hook["command"].startswith("python3 ")
        assert (
            str(target / "plugins" / "docgraph" / "hooks" / "completion_gate.py") in hook["command"]
        )
        assert "${CLAUDE_PLUGIN_ROOT}" not in json.dumps(hook)

    stop_hook = hooks["hooks"]["Stop"][0]["hooks"][0]
    result = subprocess.run(
        stop_hook["command"],
        input='{"stop_hook_active":true}',
        text=True,
        cwd=session_repo,
        capture_output=True,
        shell=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _skill_process_references(plugin_root: Path) -> set[str]:
    references: set[str] = set()
    for path in WORKFLOW_SKILLS:
        skill_path = plugin_root / path
        references.update(PROCESS_DOC_REF_RE.findall(skill_path.read_text(encoding="utf-8")))
    return references
