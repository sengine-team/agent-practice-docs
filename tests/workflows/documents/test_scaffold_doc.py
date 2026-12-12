"""TDD tests for the `agent-practice-docs new <kind> <slug>` scaffolder command.

Inject a fixed FIXED_TODAY so tests never depend on real dates.
Typer's CliRunner exposes both ``result.stdout`` (stdout only) and
``result.stderr`` (stderr only), so warnings and error messages can be checked
independently from the normal output even when ``result.output`` is mixed.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_practice_docs.core.model import Status
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.workflows.documents.scaffold_doc import (
    KIND_DIRS,
    KIND_STATUS_DEFAULT,
    InvalidStatusError,
    UnknownKindError,
    render,
)

REAL_REPO = Path(__file__).resolve().parents[3]
FIXED_TODAY = "2024-06-15"

runner = CliRunner()


# ─── Fixture ──────────────────────────────────────────────────────────────────


@pytest.fixture
def template_repo(tmp_path: Path) -> Path:
    """Minimal directory containing P1 TEMPLATE.md files at expected paths."""
    for folder in KIND_DIRS.values():
        src = REAL_REPO / folder / "TEMPLATE.md"
        dst = tmp_path / folder / "TEMPLATE.md"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return tmp_path


# ─── Unknown kind ─────────────────────────────────────────────────────────────


def test_unknown_kind_architecture_raises(template_repo: Path) -> None:
    """architecture IS a real model.Kind but has no P1 template — not a valid `new` target."""
    with pytest.raises(UnknownKindError):
        render("architecture", "my-doc", FIXED_TODAY, None, repo=template_repo)


def test_unknown_kind_frob_raises(template_repo: Path) -> None:
    with pytest.raises(UnknownKindError):
        render("frob", "my-doc", FIXED_TODAY, None, repo=template_repo)


def test_unknown_kind_cli_lists_valid_kinds(template_repo: Path) -> None:
    result = runner.invoke(app, ["new", "frob", "my-doc", "--repo", str(template_repo)])
    assert result.exit_code != 0
    # All six valid `new` kinds must appear in the error message (stderr)
    for k in ("research", "spec", "plan", "runbook", "decision", "issue"):
        assert k in result.stderr


def test_unknown_kind_no_file_written(template_repo: Path) -> None:
    runner.invoke(app, ["new", "frob", "my-doc", "--repo", str(template_repo)])
    for f in template_repo.rglob("*.md"):
        assert f.name == "TEMPLATE.md", f"unexpected file created: {f}"


# ─── Folder-map regression ────────────────────────────────────────────────────


def test_runbook_maps_to_plural_runbooks_folder(template_repo: Path) -> None:
    path, _ = render("runbook", "x", FIXED_TODAY, None, repo=template_repo)
    assert path.as_posix() == f"docs/runbooks/{FIXED_TODAY}-x.md"


def test_spec_maps_to_plural_specs_folder(template_repo: Path) -> None:
    path, _ = render("spec", "x", FIXED_TODAY, None, repo=template_repo)
    assert path.as_posix() == f"docs/specs/{FIXED_TODAY}-x.md"


def test_plan_maps_to_plural_plans_folder(template_repo: Path) -> None:
    path, _ = render("plan", "x", FIXED_TODAY, None, repo=template_repo)
    assert path.as_posix() == f"docs/plans/{FIXED_TODAY}-x.md"


def test_research_maps_to_research_folder(template_repo: Path) -> None:
    path, _ = render("research", "x", FIXED_TODAY, None, repo=template_repo)
    assert path.as_posix() == f"docs/research/{FIXED_TODAY}-x.md"


def test_decision_maps_to_plural_decisions_folder(template_repo: Path) -> None:
    path, _ = render("decision", "x", FIXED_TODAY, None, repo=template_repo)
    assert path.as_posix() == f"docs/decisions/{FIXED_TODAY}-x.md"


def test_issue_maps_to_issues_folder(template_repo: Path) -> None:
    path, _ = render("issue", "x", FIXED_TODAY, None, repo=template_repo)
    assert path.as_posix() == f"docs/issues/{FIXED_TODAY}-x.md"


# ─── Status defaults per kind ─────────────────────────────────────────────────


def test_spec_default_status_is_draft(template_repo: Path) -> None:
    _, text = render("spec", "my-spec", FIXED_TODAY, None, repo=template_repo)
    assert "Status: draft" in text


def test_plan_default_status_is_draft(template_repo: Path) -> None:
    _, text = render("plan", "my-plan", FIXED_TODAY, None, repo=template_repo)
    assert "Status: draft" in text


def test_research_default_status_is_active(template_repo: Path) -> None:
    _, text = render("research", "my-research", FIXED_TODAY, None, repo=template_repo)
    assert "Status: active" in text


def test_runbook_default_status_is_active(template_repo: Path) -> None:
    _, text = render("runbook", "my-runbook", FIXED_TODAY, None, repo=template_repo)
    assert "Status: active" in text


def test_decision_default_status_is_active(template_repo: Path) -> None:
    """Matches config.py's inferred status for decisions/** ("active")."""
    _, text = render("decision", "my-decision", FIXED_TODAY, None, repo=template_repo)
    assert "Status: active" in text


def test_issue_default_status_is_active(template_repo: Path) -> None:
    """Matches config.py's inferred status for issues/** ("active")."""
    _, text = render("issue", "my-issue", FIXED_TODAY, None, repo=template_repo)
    assert "Status: active" in text


@pytest.mark.parametrize("status", Status)
def test_valid_status_override_replaces_default(template_repo: Path, status: Status) -> None:
    _, text = render("spec", "my-spec", FIXED_TODAY, status.value, repo=template_repo)
    assert f"Status: {status.value}" in text
    assert "Status: draft" not in text or status is Status.draft


def test_invalid_status_is_rejected_before_template_lookup(tmp_path: Path) -> None:
    with pytest.raises(InvalidStatusError, match=r"unsupported status 'accepted'.*active"):
        render("spec", "my-spec", FIXED_TODAY, "accepted", repo=tmp_path)


def test_invalid_status_cli_writes_no_file(template_repo: Path) -> None:
    result = runner.invoke(
        app,
        ["new", "spec", "my-spec", "--status", "accepted", "--repo", str(template_repo)],
    )

    assert result.exit_code != 0
    assert "unsupported status 'accepted'" in result.stderr
    assert "active" in result.stderr
    assert all(path.name == "TEMPLATE.md" for path in template_repo.rglob("*.md"))


def test_kind_status_default_map_completeness() -> None:
    """KIND_STATUS_DEFAULT must have an entry for every key in KIND_DIRS."""
    assert set(KIND_STATUS_DEFAULT) == set(KIND_DIRS)


# ─── Existing target refused ──────────────────────────────────────────────────


def test_existing_target_refused_on_second_invoke(template_repo: Path) -> None:
    result1 = runner.invoke(app, ["new", "spec", "my-spec", "--repo", str(template_repo)])
    assert result1.exit_code == 0, result1.output
    path_line = result1.stdout.splitlines()[0].strip()
    out_file = template_repo / path_line
    assert out_file.exists()

    result2 = runner.invoke(app, ["new", "spec", "my-spec", "--repo", str(template_repo)])
    assert result2.exit_code != 0


def test_existing_target_content_not_overwritten(template_repo: Path) -> None:
    from datetime import date

    today = date.today().isoformat()
    out = template_repo / "docs" / "specs"
    out.mkdir(parents=True, exist_ok=True)
    out_file = out / f"{today}-my-spec.md"
    out_file.write_text("ORIGINAL CONTENT")

    result = runner.invoke(app, ["new", "spec", "my-spec", "--repo", str(template_repo)])
    assert result.exit_code != 0
    assert out_file.read_text() == "ORIGINAL CONTENT"


# ─── Dry-run ──────────────────────────────────────────────────────────────────


def test_dry_run_writes_no_file(template_repo: Path) -> None:
    result = runner.invoke(
        app, ["new", "spec", "my-spec", "--repo", str(template_repo), "--dry-run"]
    )
    assert result.exit_code == 0
    for f in template_repo.rglob("*.md"):
        assert f.name == "TEMPLATE.md", f"unexpected file created: {f}"


def test_dry_run_prints_rendered_content(template_repo: Path) -> None:
    result = runner.invoke(
        app, ["new", "plan", "my-plan", "--repo", str(template_repo), "--dry-run"]
    )
    assert result.exit_code == 0
    # Frontmatter delimiter present
    assert "---" in result.stdout
    # All tokens substituted
    assert "{{" not in result.stdout


# ─── Happy path ───────────────────────────────────────────────────────────────


def test_happy_path_file_written(template_repo: Path) -> None:
    result = runner.invoke(app, ["new", "research", "my-study", "--repo", str(template_repo)])
    assert result.exit_code == 0, result.output
    path_line = result.stdout.splitlines()[0].strip()
    out_file = template_repo / path_line
    assert out_file.exists()


def test_happy_path_date_in_created_and_last_verified(template_repo: Path) -> None:
    _, text = render("research", "my-study", FIXED_TODAY, None, repo=template_repo)
    assert f"Created: {FIXED_TODAY}" in text
    assert f"Last verified: {FIXED_TODAY}" in text


def test_happy_path_kind_in_frontmatter(template_repo: Path) -> None:
    _, text = render("spec", "my-spec", FIXED_TODAY, None, repo=template_repo)
    assert "Kind: spec" in text


def test_happy_path_h1_title_from_slug(template_repo: Path) -> None:
    _, text = render("plan", "my-cool-plan", FIXED_TODAY, None, repo=template_repo)
    assert "# My Cool Plan" in text


def test_happy_path_no_raw_tokens_remain(template_repo: Path) -> None:
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        assert "{{" not in text, f"unreplaced token in {kind!r} template"


def test_happy_path_ignore_marker_stripped(template_repo: Path) -> None:
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        assert "<!-- agent-practice-docs: ignore -->" not in text, (
            f"ignore marker not stripped in {kind!r} template"
        )


def test_happy_path_copy_comment_stripped(template_repo: Path) -> None:
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        # The word "TEMPLATE" appears only in the copy-instruction comment header
        assert "TEMPLATE" not in text, f"copy-instruction comment not stripped in {kind!r} template"


def test_happy_path_rendered_starts_with_frontmatter(template_repo: Path) -> None:
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        assert text.startswith("---"), f"{kind!r} rendered text does not start with frontmatter"


def test_happy_path_frontmatter_status_matches_agent_index(template_repo: Path) -> None:
    """Invariant: no field_conflict — frontmatter Status == Agent Index Status."""
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        default_status = KIND_STATUS_DEFAULT[kind]
        assert f"Status: {default_status}" in text
        assert f"**Status:** {default_status}" in text


def test_happy_path_frontmatter_kind_matches_agent_index(template_repo: Path) -> None:
    """Invariant: no field_conflict — frontmatter Kind == Agent Index Kind."""
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        assert f"Kind: {kind}" in text
        assert f"**Kind:** {kind}" in text


def test_happy_path_agent_index_last_verified_matches_date(template_repo: Path) -> None:
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        assert f"**Last verified:** {FIXED_TODAY}" in text


def test_happy_path_cli_prints_path_then_followup(template_repo: Path) -> None:
    result = runner.invoke(app, ["new", "spec", "test-spec", "--repo", str(template_repo)])
    assert result.exit_code == 0, result.output
    lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
    assert len(lines) >= 2, "expected at least 2 stdout lines (path + followup)"
    path_line = lines[0]
    followup = lines[1]
    assert "git add" in followup
    assert path_line in followup
    assert "agent-practice-docs reindex" in followup
    assert "agent-practice-docs check --strict" in followup


# ─── Missing template ─────────────────────────────────────────────────────────


def test_missing_repository_template_uses_shipped_default(tmp_path: Path) -> None:
    """A fresh repository can scaffold a first document from the shipped template."""
    result = runner.invoke(app, ["new", "spec", "my-spec", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    output_path = tmp_path / result.stdout.splitlines()[0]
    assert output_path.is_file()
    assert "## Adversarial Review" in output_path.read_text(encoding="utf-8")


def test_directory_override_reports_read_error(tmp_path: Path) -> None:
    (tmp_path / "docs/runbooks/TEMPLATE.md").mkdir(parents=True)
    with pytest.raises(IsADirectoryError):
        render("runbook", "restore", FIXED_TODAY, None, repo=tmp_path)


@pytest.mark.parametrize("kind", KIND_DIRS)
def test_shipped_defaults_render_each_supported_kind(tmp_path: Path, kind: str) -> None:
    """Every documented kind works before a repository supplies an override."""
    path, text = render(kind, "first-document", FIXED_TODAY, None, repo=tmp_path)
    assert path.parent == Path(KIND_DIRS[kind])
    assert text.startswith("---\n")
    assert "{{" not in text


# ─── --link behaviour ─────────────────────────────────────────────────────────


def test_link_missing_target_warns_on_stderr(template_repo: Path) -> None:
    result = runner.invoke(
        app,
        ["new", "spec", "my-spec", "--repo", str(template_repo), "--link", "docs/plans/missing.md"],
    )
    assert result.exit_code == 0, result.output
    # Warning must appear on stderr; Typer's CliRunner exposes result.stderr separately
    warn = result.stderr.lower()
    assert "warn" in warn or "not exist" in warn or "missing" in warn or "cannot" in warn


def test_link_missing_target_still_writes_doc(template_repo: Path) -> None:
    result = runner.invoke(
        app,
        ["new", "spec", "my-spec", "--repo", str(template_repo), "--link", "docs/plans/missing.md"],
    )
    assert result.exit_code == 0, result.output
    # result.stdout has only the path + followup (warning is on stderr)
    path_line = result.stdout.splitlines()[0].strip()
    assert (template_repo / path_line).exists()


def test_link_existing_target_appended(template_repo: Path) -> None:
    governed = template_repo / "docs" / "plans" / "2024-01-01-my-plan.md"
    governed.parent.mkdir(parents=True, exist_ok=True)
    governed.write_text("# My Plan\n\n## Agent Index\n\n- **Kind:** plan\n")

    result = runner.invoke(
        app,
        [
            "new",
            "spec",
            "my-spec",
            "--repo",
            str(template_repo),
            "--link",
            "docs/plans/2024-01-01-my-plan.md",
        ],
    )
    assert result.exit_code == 0, result.output
    governed_text = governed.read_text()
    assert "my-spec" in governed_text


# ─── Structural invariants (round-trip) ──────────────────────────────────────


def test_render_has_agent_index_section(template_repo: Path) -> None:
    for kind in KIND_DIRS:
        _, text = render(kind, "test-slug", FIXED_TODAY, None, repo=template_repo)
        assert "## Agent Index" in text, f"{kind!r} missing Agent Index section"


def test_spec_render_has_adversarial_review_section(template_repo: Path) -> None:
    """spec templates require 'Adversarial Review' section (workflow.required_sections)."""
    _, text = render("spec", "test-slug", FIXED_TODAY, None, repo=template_repo)
    assert "## Adversarial Review" in text


def test_decision_render_has_required_sections(template_repo: Path) -> None:
    """decision templates must carry every section agent-practice-docs.toml's
    workflow.required_sections["decision"] demands, or a freshly scaffolded
    doc immediately fails `agent-practice-docs check --strict` with missing_section.
    """
    _, text = render("decision", "test-slug", FIXED_TODAY, None, repo=template_repo)
    for heading in ("Context", "Decision", "Consequences", "Supersedes / Superseded-by"):
        assert f"## {heading}" in text


def test_issue_render_has_required_sections(template_repo: Path) -> None:
    """issue templates must carry every section agent-practice-docs.toml's
    workflow.required_sections["issue"] demands, or a freshly scaffolded
    doc immediately fails `agent-practice-docs check --strict` with missing_section.
    """
    _, text = render("issue", "test-slug", FIXED_TODAY, None, repo=template_repo)
    for heading in (
        "Summary",
        "Impact",
        "Environment / versions",
        "Evidence",
        "Root-cause hypotheses",
        "Defects to fix",
        "Next steps",
        "Resolution",
    ):
        assert f"## {heading}" in text


def test_decision_scaffolded_doc_passes_check_strict_missing_section(tmp_path: Path) -> None:
    """End-to-end: a freshly scaffolded decision doc must not trip `missing_section`
    under `agent-practice-docs check --strict` against the real governed agent-practice-docs.toml, which
    is the failure mode this task exists to close (decision was left off `new`
    while agent-practice-docs.toml already required its four sections).

    Scoped to --types missing_section: every P1 template's Agent Index carries an
    unfilled ``[<governed doc>](<relative/path.md>)`` placeholder that check
    flags as a dangling link / orphan until the author links a real doc — that is
    pre-existing across all P1 kinds (not decision-specific) and out of scope here.
    """
    from tests.conftest import make_git_repo

    template_text = (REAL_REPO / "docs" / "decisions" / "TEMPLATE.md").read_text(encoding="utf-8")
    toml_text = (REAL_REPO / "agent-practice-docs.toml").read_text(encoding="utf-8")
    make_git_repo(
        tmp_path,
        {
            "docs/decisions/TEMPLATE.md": template_text,
            "agent-practice-docs.toml": toml_text,
        },
    )

    result = runner.invoke(app, ["new", "decision", "adopt-widget", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output

    check_result = runner.invoke(
        app,
        ["check", "--strict", "--types", "missing_section", "--repo", str(tmp_path)],
    )
    assert check_result.exit_code == 0, check_result.output


def test_issue_scaffolded_doc_passes_check_strict_missing_section(tmp_path: Path) -> None:
    """End-to-end: a freshly scaffolded issue doc must not trip `missing_section`
    under `agent-practice-docs check --strict` against the real governed agent-practice-docs.toml —
    `issue` was left off `new` while agent-practice-docs.toml already required its eight
    sections, and `docs/issues/TEMPLATE.md` carried no `{{TOKEN}}` placeholders
    at all before this task.

    Scoped to --types missing_section: every P1 template's Agent Index carries an
    unfilled ``[<governed doc>](<relative/path.md>)`` placeholder that check
    flags as a dangling link / orphan until the author links a real doc — that is
    pre-existing across all P1 kinds (not issue-specific) and out of scope here.
    """
    from tests.conftest import make_git_repo

    template_text = (REAL_REPO / "docs" / "issues" / "TEMPLATE.md").read_text(encoding="utf-8")
    toml_text = (REAL_REPO / "agent-practice-docs.toml").read_text(encoding="utf-8")
    make_git_repo(
        tmp_path,
        {
            "docs/issues/TEMPLATE.md": template_text,
            "agent-practice-docs.toml": toml_text,
        },
    )

    result = runner.invoke(app, ["new", "issue", "widget-crashes", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output

    check_result = runner.invoke(
        app,
        ["check", "--strict", "--types", "missing_section", "--repo", str(tmp_path)],
    )
    assert check_result.exit_code == 0, check_result.output
