"""Bundled plugin skills, process docs, license files and completion-gate hooks."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import scripts.validate_plugin_artifacts as validate_plugin_artifacts
from scripts import build_plugin
from scripts.plugin_build import plugin_spec
from tests.conftest import load_json_object

ROOT = Path(__file__).resolve().parents[4]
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
_SAMPLE_REPO_URL = "https://github.com/sengine-team/agent-practice-docs"


def _build(host: str, mode: str, target: Path) -> Path:
    build_plugin.build_plugin(
        plugin_spec.PluginBuildSpec(
            host=host,
            mode=mode,
            local_source=ROOT,
            repo_url=_SAMPLE_REPO_URL,
            repo_ref="v0.2.3",
        ),
        target=target,
    )
    return target / "plugins" / "agent-practice-docs"


def _skill_process_references(plugin_root: Path) -> set[str]:
    references: set[str] = set()
    for path in WORKFLOW_SKILLS:
        skill_path = plugin_root / path
        references.update(PROCESS_DOC_REF_RE.findall(skill_path.read_text(encoding="utf-8")))
    return references


@pytest.mark.parametrize("mode", ["local", "repo"])
def test_plugin_includes_process_docs_referenced_by_skills(tmp_path: Path, mode: str) -> None:
    for host in ("codex", "claude"):
        plugin_root = _build(host, mode, tmp_path / f"{host}-{mode}")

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
    """Deferred-catalog discovery gate survives packaging into Codex and Claude artifacts."""
    for host in ("codex", "claude"):
        plugin_root = _build(host, mode, tmp_path / f"{host}-{mode}")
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
    (plugin_root / "docs" / "process").mkdir(parents=True)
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
    (plugin_root / "docs" / "process").mkdir(parents=True)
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
        plugin_root = _build(host, mode, tmp_path / f"{host}-{mode}")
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
    plugin_root = _build("codex", mode, tmp_path / f"codex-{mode}")
    hooks = json.loads((plugin_root / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    session_repo = tmp_path / "session-repo"
    session_repo.mkdir()

    for event in ("SessionStart", "Stop"):
        hook = hooks["hooks"][event][0]["hooks"][0]
        assert "args" not in hook
        assert hook["command"].startswith("python3 ")
        assert "${CLAUDE_PLUGIN_ROOT}" in hook["command"]

    stop_hook = hooks["hooks"]["Stop"][0]["hooks"][0]
    command = (
        stop_hook["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(plugin_root))
        if os.name == "nt"
        else stop_hook["command"]
    )
    result = subprocess.run(
        command,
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
    """The Codex hook resolves its script at run time via CLAUDE_PLUGIN_ROOT, never at build time."""
    target = tmp_path / f"codex-{mode}"
    plugin_root = _build("codex", mode, target)
    hooks = json.loads((plugin_root / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    for event in ("SessionStart", "Stop"):
        command = hooks["hooks"][event][0]["hooks"][0]["command"]
        assert str(target) not in command
        assert str(tmp_path) not in command


def test_codex_hook_still_runs_after_the_plugin_tree_moves(tmp_path: Path) -> None:
    """Build in one place, move the tree, and verify the Codex hook still runs."""
    target = tmp_path / "built-here"
    _build("codex", "local", target)
    moved = tmp_path / "running-there"
    shutil.move(str(target), str(moved))
    session_repo = tmp_path / "session-repo"
    session_repo.mkdir()

    moved_plugin = moved / "plugins" / "agent-practice-docs"
    stop_hook = json.loads((moved_plugin / "hooks" / "hooks.json").read_text(encoding="utf-8"))[
        "hooks"
    ]["Stop"][0]["hooks"][0]
    command = (
        stop_hook["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(moved_plugin))
        if os.name == "nt"
        else stop_hook["command"]
    )
    result = subprocess.run(
        command,
        input='{"stop_hook_active":true}',
        text=True,
        cwd=session_repo,
        capture_output=True,
        shell=True,
        check=False,
        env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(moved_plugin)},
    )
    assert result.returncode == 0, result.stderr


def test_build_plugin_runs_without_the_agent_practice_docs_package_installed(
    tmp_path: Path,
) -> None:
    """build_plugin.py must run cleanly when agent_practice_docs is not importable."""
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
