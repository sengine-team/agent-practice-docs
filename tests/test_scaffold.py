"""TDD tests for the context-init scaffold command."""

from pathlib import Path

from typer.testing import CliRunner

from docgraph.cli import app
from docgraph.config import load_config

runner = CliRunner()


def test_context_init_creates_stubs(tmp_path: Path):
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0
    assert (tmp_path / "AGENTS.md").exists()
    assert (tmp_path / "docgraph.toml").exists()
    toml_text = (tmp_path / "docgraph.toml").read_text()
    assert "[workflow]" in toml_text
    assert "enabled = true" in toml_text


def test_context_init_never_overwrites(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("MINE")
    runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert (tmp_path / "AGENTS.md").read_text() == "MINE"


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
        "docs/_archive/**",
        "agent/**",
        "agents/**",
        "skills/**",
        "prompts/**",
        ".claude/**",
        ".codex/**",
        ".cursor/**",
        ".docgraph/**",
    ]
    # [infer] section
    assert "specs/**" in cfg.infer_map
    assert cfg.infer_map["specs/**"]["kind"] == "spec"
    # [workflow] section
    assert cfg.workflow.enabled is True
    assert cfg.workflow.enforce_frontmatter_on_touched is True
    assert cfg.workflow.frontmatter_base == "main"
    assert cfg.workflow.legacy_unverified is True
    assert cfg.workflow.required_sections == {"spec": ["Adversarial Review"]}
