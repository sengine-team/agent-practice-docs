"""TDD tests for the context-init scaffold command."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from agentic_docs.cli import app
from agentic_docs.config import load_config

runner = CliRunner()


def test_context_init_creates_stubs(tmp_path: Path):
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0
    assert (tmp_path / "AGENTS.md").exists()
    assert (tmp_path / "CLAUDE.md").exists()
    assert (tmp_path / "CLAUDE.md").is_symlink()
    assert (tmp_path / "CLAUDE.md").readlink() == Path("AGENTS.md")
    assert not (tmp_path / "CODEX.md").exists()
    assert (tmp_path / "AGENTIC-DOCS.md").exists()
    assert (tmp_path / "agentic-docs.toml").exists()
    toml_text = (tmp_path / "agentic-docs.toml").read_text()
    assert "[workflow]" in toml_text
    assert "enabled = true" in toml_text


def test_context_init_delegates_canonical_agent_file_to_agentic_docs_rules(tmp_path: Path):
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0, res.output

    agentic_docs_text = (tmp_path / "AGENTIC-DOCS.md").read_text()
    assert "## Retrieval — fallback ladder" in agentic_docs_text
    assert "## Lifecycle semantics" in agentic_docs_text
    assert "## Write-safety rules" in agentic_docs_text
    assert "doc-retirer" in agentic_docs_text
    assert "doc-cleanup" in agentic_docs_text
    assert "spec-retirer" not in agentic_docs_text
    assert "multiple-choice question" in " ".join(agentic_docs_text.split())

    text = (tmp_path / "AGENTS.md").read_text()
    assert "Read `AGENTIC-DOCS.md` before agentic-docs work" in text
    assert "## Retrieval — fallback ladder" not in text
    assert "## Write-safety rules" not in text
    assert (tmp_path / "CLAUDE.md").read_text() == text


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


def test_context_init_never_overwrites(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("MINE")
    (tmp_path / "CLAUDE.md").write_text("CLAUDE MINE")
    (tmp_path / "CODEX.md").write_text("CODEX MINE")
    (tmp_path / "AGENTIC-DOCS.md").write_text("AGENTIC_DOCS MINE")
    (tmp_path / "agentic-docs.toml").write_text("schema_version = 1\nroots = ['docs']\n")
    runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert (tmp_path / "AGENTS.md").read_text() == "MINE"
    assert (tmp_path / "CLAUDE.md").read_text() == "CLAUDE MINE"
    assert (tmp_path / "CODEX.md").read_text() == "CODEX MINE"
    assert (tmp_path / "AGENTIC-DOCS.md").read_text() == "AGENTIC_DOCS MINE"
    assert (tmp_path / "agentic-docs.toml").read_text() == "schema_version = 1\nroots = ['docs']\n"


def test_context_init_preserves_broken_symlinks(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").symlink_to("missing-agent-guidance.md")

    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])

    assert res.exit_code == 0, res.output
    assert (tmp_path / "CLAUDE.md").is_symlink()
    assert (tmp_path / "CLAUDE.md").readlink() == Path("missing-agent-guidance.md")


def test_context_init_omits_archive_conventions(tmp_path: Path) -> None:
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0, res.output

    agentic_docs_text = (tmp_path / "AGENTIC-DOCS.md").read_text()
    toml_text = (tmp_path / "agentic-docs.toml").read_text()

    assert "docs/_archive" not in agentic_docs_text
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
        ".agentic-docs/**",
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
        ".agentic-docs/**",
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
    assert cfg.workflow.frontmatter_base == "main"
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
