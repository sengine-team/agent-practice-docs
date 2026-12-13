"""TDD tests for the context-init scaffold command."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_practice_docs.core.config import load_config
from agent_practice_docs.interfaces.cli import app
from tests.conftest import git_run

runner = CliRunner()

_BOOTSTRAP_FILES = ("AGENTS.md", "CLAUDE.md", "AGENT-PRACTICE-DOCS.md", "agent-practice-docs.toml")


@pytest.fixture(autouse=True)
def git_repo_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """context-init only writes into a git work-tree root, so each target starts as one."""
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_HOST_CWD", raising=False)
    git_run(tmp_path, "init")


def _plain_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    plain = tmp_path_factory.mktemp("plain")
    assert not any((p / ".git").exists() for p in (plain, *plain.parents))
    return plain


def _assert_nothing_written(path: Path) -> None:
    assert not any((path / name).exists() for name in _BOOTSTRAP_FILES)
    assert not (path / "docs").exists()


def test_context_init_refuses_non_git_directory(tmp_path_factory: pytest.TempPathFactory) -> None:
    plain = _plain_dir(tmp_path_factory)
    res = runner.invoke(app, ["context-init", "--repo", str(plain)])
    assert res.exit_code == 1
    assert "not a git work tree" in res.output
    assert "--allow-non-git" in res.output
    _assert_nothing_written(plain)


def test_context_init_allow_non_git_writes_into_plain_directory(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    plain = _plain_dir(tmp_path_factory)
    res = runner.invoke(app, ["context-init", "--repo", str(plain), "--allow-non-git"])
    assert res.exit_code == 0, res.output
    assert (plain / "AGENT-PRACTICE-DOCS.md").is_file()


def test_context_init_refuses_repo_subdirectory_and_names_root(tmp_path: Path) -> None:
    sub = tmp_path / "pkg" / "inner"
    sub.mkdir(parents=True)
    res = runner.invoke(app, ["context-init", "--repo", str(sub)])
    assert res.exit_code == 1
    assert f"inside the git repository {tmp_path.resolve()}" in res.output
    _assert_nothing_written(sub)
    _assert_nothing_written(tmp_path)


def test_context_init_default_repo_uses_host_cwd(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher_cwd = _plain_dir(tmp_path_factory)
    monkeypatch.chdir(launcher_cwd)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_HOST_CWD", str(tmp_path))
    res = runner.invoke(app, ["context-init"])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "AGENT-PRACTICE-DOCS.md").is_file()
    _assert_nothing_written(launcher_cwd)


def test_context_init_default_repo_refuses_rewritten_non_git_cwd(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A launcher that moved the process into a non-git parent must not get files there."""
    launcher_cwd = _plain_dir(tmp_path_factory)
    monkeypatch.chdir(launcher_cwd)
    res = runner.invoke(app, ["context-init"])
    assert res.exit_code == 1
    _assert_nothing_written(launcher_cwd)
    _assert_nothing_written(tmp_path)


def test_context_init_creates_stubs(tmp_path: Path):
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0
    assert (tmp_path / "AGENTS.md").exists()
    assert (tmp_path / "CLAUDE.md").exists()
    assert (tmp_path / "CLAUDE.md").is_symlink()
    assert (tmp_path / "CLAUDE.md").readlink() == Path("AGENTS.md")
    assert not (tmp_path / "CODEX.md").exists()
    assert (tmp_path / "AGENT-PRACTICE-DOCS.md").exists()
    assert (tmp_path / "agent-practice-docs.toml").exists()
    toml_text = (tmp_path / "agent-practice-docs.toml").read_text(encoding="utf-8")
    assert "[workflow]" in toml_text
    assert "enabled = true" in toml_text


def test_context_init_delegates_canonical_agent_file_to_agent_practice_docs_rules(tmp_path: Path):
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0, res.output

    agent_practice_docs_text = (tmp_path / "AGENT-PRACTICE-DOCS.md").read_text(encoding="utf-8")
    assert "## Retrieval — fallback ladder" in agent_practice_docs_text
    assert "## Lifecycle semantics" in agent_practice_docs_text
    assert "## Write-safety rules" in agent_practice_docs_text
    assert "doc-retirer" in agent_practice_docs_text
    assert "doc-cleanup" in agent_practice_docs_text
    assert "spec-retirer" not in agent_practice_docs_text
    routing = " ".join(agent_practice_docs_text.split())
    assert "Retirement disposition and authority" in routing
    assert "only on their answer" not in routing
    assert "the user agrees" not in routing

    text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "Read `AGENT-PRACTICE-DOCS.md` before agent-practice-docs work" in text
    assert "## Retrieval — fallback ladder" not in text
    assert "## Write-safety rules" not in text
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == text


def test_context_init_creates_minimal_doc_and_agent_memory_folders(tmp_path: Path):
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0, res.output

    assert (tmp_path / "docs" / "plans").is_dir()
    assert (tmp_path / "docs" / "specs").is_dir()
    assert (tmp_path / "docs" / "context").is_dir()
    assert not (tmp_path / ".claude").exists()
    assert not (tmp_path / ".codex").exists()
    assert not (tmp_path / "docs" / "archive").exists()
    assert not (tmp_path / "docs" / "superpowers").exists()


def test_context_init_then_new_runbook_uses_shipped_template(tmp_path: Path) -> None:
    initialized = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert initialized.exit_code == 0, initialized.output

    created = runner.invoke(app, ["new", "runbook", "restore", "--repo", str(tmp_path)])
    assert created.exit_code == 0, created.output
    output_path = tmp_path / created.stdout.splitlines()[0]
    text = output_path.read_text(encoding="utf-8")
    assert "## Trigger" in text
    assert "## Rollback" in text


def test_context_init_never_overwrites(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("MINE", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("CLAUDE MINE", encoding="utf-8")
    (tmp_path / "CODEX.md").write_text("CODEX MINE", encoding="utf-8")
    (tmp_path / "AGENT-PRACTICE-DOCS.md").write_text("AGENT_PRACTICE_DOCS MINE", encoding="utf-8")
    (tmp_path / "agent-practice-docs.toml").write_text(
        "schema_version = 1\nroots = ['docs']\n", encoding="utf-8"
    )
    runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == "MINE"
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == "CLAUDE MINE"
    assert (tmp_path / "CODEX.md").read_text(encoding="utf-8") == "CODEX MINE"
    assert (tmp_path / "AGENT-PRACTICE-DOCS.md").read_text(
        encoding="utf-8"
    ) == "AGENT_PRACTICE_DOCS MINE"
    assert (tmp_path / "agent-practice-docs.toml").read_text(
        encoding="utf-8"
    ) == "schema_version = 1\nroots = ['docs']\n"


def test_context_init_preserves_broken_symlinks(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").symlink_to("missing-agent-guidance.md")

    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])

    assert res.exit_code == 0, res.output
    assert (tmp_path / "CLAUDE.md").is_symlink()
    assert (tmp_path / "CLAUDE.md").readlink() == Path("missing-agent-guidance.md")


def test_context_init_omits_archive_conventions(tmp_path: Path) -> None:
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0, res.output

    agent_practice_docs_text = (tmp_path / "AGENT-PRACTICE-DOCS.md").read_text(encoding="utf-8")
    toml_text = (tmp_path / "agent-practice-docs.toml").read_text(encoding="utf-8")

    assert "docs/_archive" not in agent_practice_docs_text
    assert "docs/_archive" not in toml_text
    assert "archive/**" not in toml_text

    cfg = load_config(tmp_path)
    assert "issues/**" in cfg.infer_map
    assert cfg.infer_map["issues/**"]["kind"] == "issue"
    assert cfg.infer_map["issues/**"]["status"] == "active"
    assert "decisions/**" in cfg.infer_map
    assert cfg.infer_map["decisions/**"]["kind"] == "decision"
    assert cfg.infer_map["decisions/**"]["status"] == "active"


def test_scaffold_toml_roundtrips_through_load_config(tmp_path: Path):
    """Scaffold emits keys that load_config actually reads (no silent ignore)."""
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0, res.output
    cfg = load_config(tmp_path)
    # top-level keys
    assert cfg.roots == ["."]
    assert cfg.mode == "git"
    assert cfg.include == ["*.md", "docs/**/*.md"]
    assert cfg.convention == "agent-index"
    assert cfg.freshness_days == 30
    assert cfg.exclude == [
        "agent/**",
        "agents/**",
        "skills/**",
        "prompts/**",
        ".claude/**",
        ".codex/**",
        ".cursor/**",
        ".agent-practice-docs/**",
    ]
    # reference scanning fields
    assert cfg.reference_include == [
        "**/*.py",
        "**/*.ts",
        "**/*.tsx",
        "**/*.js",
        "**/*.jsx",
        "**/*.go",
        "**/*.rs",
        "**/*.toml",
        "**/*.yaml",
        "**/*.yml",
        "**/*.json",
    ]
    assert cfg.reference_exclude == [
        "agent/**",
        "agents/**",
        "skills/**",
        "prompts/**",
        ".claude/**",
        ".codex/**",
        ".cursor/**",
        ".agent-practice-docs/**",
        ".venv/**",
        "node_modules/**",
    ]
    # [infer] section
    assert "specs/**" in cfg.infer_map
    assert cfg.infer_map["specs/**"]["kind"] == "spec"
    assert "archive/**" not in cfg.infer_map
    # [workflow] section
    assert cfg.workflow.enabled is True
    assert cfg.workflow.enforce_frontmatter_on_touched is True
    assert cfg.workflow.frontmatter_base == "master"
    assert cfg.workflow.legacy_unverified is True
    assert cfg.checks.required_section_live_status_severity == "advisory"
    assert cfg.workflow.required_sections == {
        "spec": ["Adversarial Review"],
        "research": [
            "Goal",
            "Method",
            "Evidence",
            "Conclusions",
            "Next steps",
            "What this does NOT establish",
        ],
        "plan": ["Goal", "Architecture", "Tech Stack", "Global Constraints"],
        "runbook": ["Trigger", "Preconditions", "Steps", "Verification", "Rollback"],
        "decision": ["Context", "Decision", "Consequences", "Supersedes / Superseded-by"],
        "issue": [
            "Summary",
            "Impact",
            "Environment / versions",
            "Evidence",
            "Root-cause hypotheses",
            "Defects to fix",
            "Next steps",
            "Resolution",
        ],
    }
