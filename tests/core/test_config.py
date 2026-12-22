from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.config import SCHEMA_VERSION, load_config

if TYPE_CHECKING:
    from pathlib import Path


def test_workflow_abandonment_config_parses(tmp_path: Path):
    from agent_practice_docs.core.config import load_config

    (tmp_path / "agent-practice-docs.toml").write_text(
        "[workflow.abandonment]\nenabled = true\ncommit_floor = 40\nmax_age_days = 200\n"
    )
    cfg = load_config(tmp_path)
    assert cfg.workflow.abandonment.enabled is True
    assert cfg.workflow.abandonment.commit_floor == 40
    assert cfg.workflow.abandonment.max_age_days == 200
    assert cfg.workflow.abandonment.commit_budget == 50  # default preserved


def test_workflow_config_defaults_off(tmp_path: Path):
    from agent_practice_docs.core.config import load_config

    cfg = load_config(tmp_path)
    assert cfg.workflow.enabled is False
    assert cfg.workflow.frontmatter_base == "master"
    assert cfg.workflow.required_sections == {}


def test_workflow_config_parsed(tmp_path: Path):
    from agent_practice_docs.core.config import load_config

    (tmp_path / "agent-practice-docs.toml").write_text(
        "[workflow]\nenabled = true\nenforce_frontmatter_on_touched = true\n"
        'legacy_unverified = true\n[workflow.required_sections]\nspec = ["Adversarial Review"]\n'
    )
    cfg = load_config(tmp_path)
    assert cfg.workflow.enabled is True
    assert cfg.workflow.enforce_frontmatter_on_touched is True
    assert cfg.workflow.required_sections == {"spec": ["Adversarial Review"]}
    assert cfg.checks.required_section_exclude == [
        "docs/_archive/**",
        "docs/feature-requests/**",
        "docs/features/README.md",
    ]
    assert cfg.checks.required_section_dead_status_severity == "advisory"
    assert cfg.checks.orphan_exclude == [
        "README.md",
        "docs/context/**",
        "docs/features/README.md",
        "docs/runbooks/**",
        "docs/process/**",
    ]


def test_defaults_when_absent(tmp_path: Path):
    cfg = load_config(tmp_path)
    assert cfg.roots == ["."]
    assert cfg.mode == "git"
    assert cfg.freshness_days == 30
    assert cfg.include == ["*.md", "docs/**/*.md"]
    assert cfg.exclude == [
        "docs/_archive/**",
        "agent/**",
        "agents/**",
        "skills/**",
        "prompts/**",
        ".claude/**",
        ".codex/**",
        ".cursor/**",
        ".agent-practice-docs/**",
    ]
    assert cfg.checks.required_section_exclude == [
        "docs/_archive/**",
        "docs/feature-requests/**",
        "docs/features/README.md",
    ]
    assert cfg.checks.required_section_dead_status_severity == "advisory"
    assert "retired" in cfg.deprioritize


def test_reference_config_defaults_when_absent(tmp_path: Path):
    cfg = load_config(tmp_path)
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


def test_reference_config_roundtrips_through_toml(tmp_path: Path):
    (tmp_path / "agent-practice-docs.toml").write_text(
        'reference_include = ["**/*.py", "**/*.rs"]\n'
        'reference_exclude = ["vendor/**", ".venv/**"]\n'
    )
    cfg = load_config(tmp_path)
    assert cfg.reference_include == ["**/*.py", "**/*.rs"]
    assert cfg.reference_exclude == ["vendor/**", ".venv/**"]


def test_checks_config_parsed_from_toml(tmp_path: Path):
    (tmp_path / "agent-practice-docs.toml").write_text(
        "[checks]\n"
        'required_section_exclude = ["docs/tmp/**"]\n'
        'required_section_dead_status_severity = "ignore"\n'
        'required_section_live_status_severity = "advisory"\n'
        'orphan_exclude = ["README.md", "docs/context/**"]\n'
    )
    cfg = load_config(tmp_path)
    assert cfg.checks.required_section_exclude == ["docs/tmp/**"]
    assert cfg.checks.required_section_dead_status_severity == "ignore"
    assert cfg.checks.required_section_live_status_severity == "advisory"
    assert cfg.checks.orphan_exclude == ["README.md", "docs/context/**"]


def test_reads_toml_and_detects_skew(tmp_path: Path):
    (tmp_path / "agent-practice-docs.toml").write_text(
        'schema_version = 999\nroots = ["d"]\nfreshness_days = 7\n'
    )
    cfg = load_config(tmp_path)
    assert cfg.roots == ["d"]
    assert cfg.freshness_days == 7
    assert cfg.schema_skew() is True
    assert SCHEMA_VERSION == 1
