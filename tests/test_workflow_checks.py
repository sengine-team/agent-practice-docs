"""Tests for workflow check rules."""

from __future__ import annotations

import subprocess
from pathlib import Path

from docgraph.checks import list_issues
from docgraph.config import Config, WorkflowConfig
from docgraph.indexer import build_index
from tests.conftest import make_git_repo  # a HELPER fn (root, files), NOT a pytest fixture


def test_legacy_unverified_flagged(tmp_path: Path):
    from datetime import date

    from docgraph.model import Provenance, Status

    repo = make_git_repo(
        tmp_path, {"docs/specs/old.md": "# Old\n\nno agent index block\n"}
    )  # -> inferred spec/active
    cfg = Config(roots=["docs"], workflow=WorkflowConfig(enabled=True, legacy_unverified=True))
    idx = build_index(repo, cfg, repo / "i.db", semantic=False)
    node = idx.graph.nodes["docs/specs/old.md"]
    assert (
        node.provenance is Provenance.inferred and node.status is Status.active
    )  # inferred from specs/ path
    # simulate a pre-migration doc not verified in >30d, then exercise the rule predicate
    node.stale_since = date(2020, 1, 1)
    issues = list_issues(idx, types=["legacy_unverified"])
    assert any(i.type == "legacy_unverified" and i.path == "docs/specs/old.md" for i in issues)


def test_required_section_missing(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": "# A\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n\n## Body\n",
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
    )
    idx = build_index(repo, cfg, repo / "i.db", semantic=False)
    issues = list_issues(idx, types=["missing_section"])
    assert any(i.type == "missing_section" and "docs/specs/a.md" in i.path for i in issues)


def test_missing_frontmatter_on_touched(tmp_path: Path):
    # make_git_repo already creates+commits the given files
    repo = make_git_repo(
        tmp_path, {"docs/old.md": "# Old\n\n**Status:** active\n**Last verified:** 2026-06-01\n"}
    )
    # add a NEW doc with no metadata block, staged (so git ls-files + --cached see it)
    (repo / "docs" / "new.md").write_text("# New\n\njust prose\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True, enforce_frontmatter_on_touched=True, frontmatter_base="HEAD"
        ),
    )
    idx = build_index(
        repo, cfg, repo / "i.db", semantic=False
    )  # check gate stays LEXICAL — no embedding
    issues = list_issues(idx, types=["missing_frontmatter"])
    assert any(i.type == "missing_frontmatter" and i.path == "docs/new.md" for i in issues)
    assert not any(i.path == "docs/old.md" for i in issues)  # committed/untouched, exempt


def test_missing_frontmatter_accepts_yaml_metadata(tmp_path: Path):
    repo = make_git_repo(tmp_path, {"docs/old.md": "# Old\n\n**Status:** active\n**Last verified:** 2026-06-01\n"})
    (repo / "docs" / "with-yaml.md").write_text(
        """---
Status: active
Last verified: 2026-06-24
---
# With YAML
"""
    )
    (repo / "docs" / "missing.md").write_text("# Missing\n\njust prose\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True, enforce_frontmatter_on_touched=True, frontmatter_base="HEAD"
        ),
    )
    idx = build_index(
        repo, cfg, repo / "i.db", semantic=False
    )
    issues = list_issues(idx, types=["missing_frontmatter"])
    assert any(i.type == "missing_frontmatter" and i.path == "docs/missing.md" for i in issues)
    assert not any(i.type == "missing_frontmatter" and i.path == "docs/with-yaml.md" for i in issues)


def test_workflow_disabled_emits_no_workflow_issues(tmp_path: Path):
    repo = make_git_repo(tmp_path, {"docs/specs/old.md": "# Old\n\nno metadata\n"})
    cfg = Config(roots=["docs"])  # WorkflowConfig defaults: enabled=False
    idx = build_index(repo, cfg, repo / "i.db", semantic=False)
    issues = list_issues(idx)
    workflow_types = {"missing_frontmatter", "missing_section", "legacy_unverified"}
    assert not any(i.type in workflow_types for i in issues)


def test_required_section_present_no_issue(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": "# A\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n\n## Adversarial Review\n\nattacked.\n",
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
    )
    idx = build_index(repo, cfg, repo / "i.db", semantic=False)
    assert not any(i.type == "missing_section" for i in list_issues(idx))


def test_unresolvable_frontmatter_base_emits_advisory_not_missing_frontmatter(tmp_path: Path):
    """If frontmatter_base doesn't resolve, emit workflow_config advisory, skip per-doc enforcement."""
    repo = make_git_repo(tmp_path, {"docs/spec.md": "# Spec\n\njust prose\n"})
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True,
            enforce_frontmatter_on_touched=True,
            frontmatter_base="nonexistent-branch",
        ),
    )
    idx = build_index(repo, cfg, repo / "i.db", semantic=False)
    issues = list_issues(idx)
    # must emit the advisory
    advisory = [i for i in issues if i.type == "workflow_config"]
    assert advisory, f"Expected workflow_config advisory; got {issues}"
    assert advisory[0].severity == "advisory"
    assert "nonexistent-branch" in advisory[0].detail
    assert "does not resolve" in advisory[0].detail
    # must NOT emit missing_frontmatter (the enforcement is skipped)
    assert not any(i.type == "missing_frontmatter" for i in issues)
