"""Tests for workflow check rules."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import CheckConfig, Config, WorkflowConfig
from agent_practice_docs.core.issues import make_issue_id
from agent_practice_docs.index.indexer import (
    BuildOptions,
    build_index,
)
from agent_practice_docs.workflows.documents.checks import has_blocking, list_issues
from tests.conftest import make_git_repo  # a HELPER fn (root, files), NOT a pytest fixture

if TYPE_CHECKING:
    from pathlib import Path


def test_legacy_unverified_flagged(tmp_path: Path):
    repo = make_git_repo(
        tmp_path, {"docs/specs/old.md": "# Old\n\nno agent index block\n"}
    )  # -> inferred spec/active
    cfg = Config(roots=["docs"], workflow=WorkflowConfig(enabled=True, legacy_unverified=True))
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["legacy_unverified"])
    assert any(
        i.type == "legacy_unverified"
        and i.path == "docs/specs/old.md"
        and i.detail == "inferred-live status: verify and declare status"
        and i.severity == "advisory"
        for i in issues
    )


def test_legacy_unverified_not_fired_for_dead_status(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/archive/old.md": "# Old\n\ninferred archived doc\n",
            "docs/specs/retired.md": (
                "# Retired\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n"
            ),
        },
    )
    cfg = Config(roots=["docs"], workflow=WorkflowConfig(enabled=True, legacy_unverified=True))
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["legacy_unverified"])
    assert not any(i.type == "legacy_unverified" for i in issues)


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
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert any(
        i.type == "missing_section" and i.path == "docs/specs/a.md" and i.severity == "error"
        for i in issues
    )


def test_missing_section_live_advisory_is_not_blocking(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n\n## Body\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
        checks=CheckConfig(required_section_live_status_severity="advisory"),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert any(
        i.type == "missing_section" and i.path == "docs/specs/a.md" and i.severity == "advisory"
        for i in issues
    )
    assert not has_blocking(issues)


def test_advisory_required_sections_for_authored_kinds_do_not_block(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/research/a.md": "# A\n\n## Agent Index\n- **Kind:** research\n- **Status:** active\n\n## Summary\n",
            "docs/plans/a.md": "# A\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\n## Goal\n",
            "docs/runbooks/a.md": "# A\n\n## Agent Index\n- **Kind:** runbook\n- **Status:** active\n\n## Steps\n",
            "docs/decisions/a.md": "# A\n\n## Agent Index\n- **Kind:** decision\n- **Status:** active\n\n## Context\n",
            "docs/issues/a.md": "# A\n\n## Agent Index\n- **Kind:** issue\n- **Status:** active\n\n## Summary\n",
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True,
            required_sections={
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
            },
        ),
        checks=CheckConfig(required_section_live_status_severity="advisory"),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert issues
    assert {i.path for i in issues} == {
        "docs/research/a.md",
        "docs/plans/a.md",
        "docs/runbooks/a.md",
        "docs/decisions/a.md",
        "docs/issues/a.md",
    }
    assert {i.severity for i in issues} == {"advisory"}
    assert not has_blocking(issues)


def test_missing_section_ids_are_unique_per_required_heading(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": "# A\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n",
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True,
            required_sections={"spec": ["Adversarial Review", "Resolution"]},
        ),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert {i.target for i in issues} == {"Adversarial Review", "Resolution"}
    assert len({make_issue_id(i) for i in issues}) == len(issues)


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
        repo, cfg, repo / "i.db", BuildOptions(semantic=False)
    )  # check gate stays LEXICAL — no embedding
    issues = list_issues(idx, types=["missing_frontmatter"])
    assert any(i.type == "missing_frontmatter" and i.path == "docs/new.md" for i in issues)
    assert not any(i.path == "docs/old.md" for i in issues)  # committed/untouched, exempt


def test_missing_frontmatter_accepts_yaml_metadata(tmp_path: Path):
    repo = make_git_repo(
        tmp_path, {"docs/old.md": "# Old\n\n**Status:** active\n**Last verified:** 2026-06-01\n"}
    )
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
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_frontmatter"])
    assert any(i.type == "missing_frontmatter" and i.path == "docs/missing.md" for i in issues)
    assert not any(
        i.type == "missing_frontmatter" and i.path == "docs/with-yaml.md" for i in issues
    )


def test_workflow_disabled_emits_no_workflow_issues(tmp_path: Path):
    repo = make_git_repo(tmp_path, {"docs/specs/old.md": "# Old\n\nno metadata\n"})
    cfg = Config(roots=["docs"])  # WorkflowConfig defaults: enabled=False
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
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
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    assert not any(i.type == "missing_section" for i in list_issues(idx))


def test_missing_section_dead_default_advisory(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/old.md": (
                "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert any(
        i.type == "missing_section" and i.path == "docs/specs/old.md" and i.severity == "advisory"
        for i in issues
    )


def test_missing_section_dead_ignore(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/old.md": (
                "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
        checks=CheckConfig(required_section_dead_status_severity="ignore"),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    assert not any(i.type == "missing_section" for i in list_issues(idx, types=["missing_section"]))


def test_required_section_exclude_suppresses_archive_docs(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/_archive/old.md": (
                "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        exclude=[],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    assert not any(i.type == "missing_section" for i in list_issues(idx, types=["missing_section"]))


def test_required_section_exclude_suppresses_feature_request_issue_subtype(
    tmp_path: Path,
) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/feature-requests/request.md": (
                "# Request\n\n"
                "## Agent Index\n"
                "- **Kind:** issue\n"
                "- **Status:** active\n\n"
                "## Summary\n\n"
                "## User Need / Problem\n\n"
                "## Proposed Behavior\n\n"
                "## Acceptance Criteria\n\n"
                "## Resolution\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True,
            required_sections={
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
            },
        ),
        checks=CheckConfig(required_section_live_status_severity="advisory"),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    assert not any(i.type == "missing_section" for i in list_issues(idx, types=["missing_section"]))


def test_advisory_dead_missing_section_is_not_blocking(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/old.md": (
                "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** abandoned\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
    )
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert not has_blocking(issues)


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
    idx = build_index(repo, cfg, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx)
    # must emit the advisory
    advisory = [i for i in issues if i.type == "workflow_config"]
    assert advisory, f"Expected workflow_config advisory; got {issues}"
    assert advisory[0].severity == "advisory"
    assert "nonexistent-branch" in advisory[0].detail
    assert "does not resolve" in advisory[0].detail
    # must NOT emit missing_frontmatter (the enforcement is skipped)
    assert not any(i.type == "missing_frontmatter" for i in issues)


def test_conformance_migration_batch_then_error_flip_stays_clean(tmp_path: Path) -> None:
    """D6 arc: stub the missing sections, then flipping to "error" stays clean."""
    nonconforming = (
        "# A\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\n## Goal\ntext\n"
    )
    repo = make_git_repo(tmp_path, {"docs/plans/a.md": nonconforming})
    workflow = WorkflowConfig(
        enabled=True,
        required_sections={"plan": ["Goal", "Architecture"]},
    )
    advisory = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(required_section_live_status_severity="advisory"),
    )
    idx = build_index(repo, advisory, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert [i for i in issues if i.severity == "advisory" and i.target == "Architecture"]
    assert not has_blocking(issues)

    # The batch apply: add the missing section stub (the profile's edit shape).
    (repo / "docs/plans/a.md").write_text(nonconforming + "\n## Architecture\nstub\n")
    idx = build_index(repo, advisory, repo / "i.db", BuildOptions(semantic=False))
    assert not list_issues(idx, types=["missing_section"])

    # The lock-in flip: severity "error" on a conforming corpus emits nothing.
    locked = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(required_section_live_status_severity="error"),
    )
    idx = build_index(repo, locked, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert not issues
    assert not has_blocking(issues)


def test_conformance_lock_in_carve_outs_keep_partial_debt_nonblocking(tmp_path: Path) -> None:
    """D6 incremental lock-in: "error" + exclude carve-outs for remaining debt."""
    repo = make_git_repo(
        tmp_path,
        {
            "docs/plans/done.md": (
                "# Done\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n"
                "\n## Goal\nt\n\n## Architecture\nt\n"
            ),
            "docs/plans/debt.md": (
                "# Debt\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\n## Goal\nt\n"
            ),
        },
    )
    workflow = WorkflowConfig(
        enabled=True,
        required_sections={"plan": ["Goal", "Architecture"]},
    )

    # Without a carve-out the remaining debt blocks under "error"...
    locked = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(required_section_live_status_severity="error"),
    )
    idx = build_index(repo, locked, repo / "i.db", BuildOptions(semantic=False))
    issues = list_issues(idx, types=["missing_section"])
    assert has_blocking(issues)
    assert {i.path for i in issues if i.severity == "error"} == {"docs/plans/debt.md"}

    # ...and the carve-out keeps the flip safe while the batch is worked off.
    carved = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(
            required_section_live_status_severity="error",
            required_section_exclude=["docs/plans/debt.md"],
        ),
    )
    idx = build_index(repo, carved, repo / "i.db", BuildOptions(semantic=False))
    assert not list_issues(idx, types=["missing_section"])
