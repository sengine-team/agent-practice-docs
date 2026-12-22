"""Doc-retire apply regressions: stale offsets, status flips, keep-in-place rewrites."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.workflows.retire import (
    RetentionAction,
    RetirementRequest,
)
from tests.workflows.retire.retire_support import doc_text as _doc
from tests.workflows.retire.retire_support import repo_from_files as _repo
from tests.workflows.retire.retire_support import retire_service_for as _service
from tests.workflows.retire.retire_support import retirement_request as _request

if TYPE_CHECKING:
    from pathlib import Path

# --- Apply-side defects: stale offsets, half-flipped status, plan/apply parity,
# and keep-in-place rewrite policy (docs/architecture/lifecycle-engines.md) ---


def test_reference_rewrite_recomputes_offsets_after_same_file_status_edit(
    tmp_path: Path,
) -> None:
    """Regression for the byte-offset corruption in the doc-retirer apply
    defects report: item A's own status-flip + tombstone edit shrinks its
    file *before* item B's inbound-reference rewrite splices a later byte
    range in that same file. Plan-time byte offsets go stale the moment item
    A writes; apply must recompute against the file's current bytes rather
    than trust them, or the splice lands on the wrong bytes.
    """
    repo = _repo(
        tmp_path,
        {
            "docs/plans/audience-field.md": _doc(
                "Audience Field Plan",
                kind="plan",
                status="implemented",
                body="See [templates and taxonomy](../architecture/templates.md) for context.",
            ),
            "docs/architecture/templates.md": _doc(
                "Templates And Taxonomy",
                kind="architecture",
                status="superseded",
            ),
            "docs/architecture/built.md": _doc(
                "Built Architecture",
                kind="architecture",
                status="built",
            ),
            "docs/architecture/taxonomy.md": _doc(
                "Taxonomy Architecture",
                kind="architecture",
                status="built",
            ),
        },
    )
    service = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    )
    plan = service.plan(
        candidates=[
            _request(
                "docs/plans/audience-field.md",
                target_status="implemented",
                replacement="docs/architecture/built.md",
                delete=False,
            ),
            _request(
                "docs/architecture/templates.md",
                target_status="superseded",
                replacement="docs/architecture/taxonomy.md",
                delete=True,
            ),
        ]
    )
    assert [item.action for item in plan.items] == [
        RetentionAction.RETIRE_KEEP_FILE,
        RetentionAction.DELETE_AFTER_RETIREMENT,
    ]

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    retired = (repo / "docs" / "plans" / "audience-field.md").read_text(encoding="utf-8")
    tombstone_index = retired.index("<!-- agent-practice-docs-retired")
    body, tombstone = retired[:tombstone_index], retired[tombstone_index:]
    assert body == (
        "# Audience Field Plan\n"
        "\n"
        "## Agent Index\n"
        "- **Kind:** plan\n"
        "- **Status:** retired\n"
        "\n"
        "## Notes\n"
        "\n"
        "See [templates and taxonomy](../architecture/taxonomy.md) for context.\n"
        "\n"
    )
    assert "replacement: docs/architecture/built.md" in tombstone
    assert not (repo / "docs" / "architecture" / "templates.md").exists()


def test_retirement_flips_frontmatter_status_alongside_agent_index(tmp_path: Path) -> None:
    """Regression: the status flip only substituted the Agent Index bullet,
    leaving YAML frontmatter `Status:` on its old value and manufacturing the
    exact status `field_conflict` the conflict engine exists to catch. Both
    sources must land on the same value in the same write.
    """
    doc_text = (
        "---\n"
        "Status: implemented\n"
        "Kind: architecture\n"
        "---\n"
        "\n"
        "# Legacy Architecture\n"
        "\n"
        "## Agent Index\n"
        "- **Kind:** architecture\n"
        "- **Status:** implemented\n"
    )
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/legacy.md": doc_text,
            "docs/architecture/built.md": _doc(
                "Built Architecture",
                kind="architecture",
                status="built",
            ),
        },
    )
    service = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    )
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/legacy.md",
                target_status="implemented",
                replacement="docs/architecture/built.md",
                delete=False,
            )
        ]
    )
    assert plan.items[0].action is RetentionAction.RETIRE_KEEP_FILE

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    retired = (repo / "docs" / "architecture" / "legacy.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in retired
    frontmatter = retired.split("---", 2)[1]
    assert "Status: retired" in frontmatter
    assert "Status: implemented" not in frontmatter


def test_retirement_adds_missing_agent_index_with_lint_safe_spacing(tmp_path: Path) -> None:
    """A valid document without an Agent Index must gain a valid one on retirement."""
    doc_text = (
        "---\n"
        "Status: implemented\n"
        "Kind: architecture\n"
        "---\n"
        "\n"
        "# Legacy Architecture\n"
        "\n"
        "The architecture has been replaced.\n"
    )
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/legacy.md": doc_text,
            "docs/architecture/built.md": _doc(
                "Built Architecture",
                kind="architecture",
                status="built",
            ),
        },
    )
    service = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    )
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/legacy.md",
                target_status="implemented",
                replacement="docs/architecture/built.md",
                delete=False,
            )
        ]
    )
    assert plan.items[0].action is RetentionAction.RETIRE_KEEP_FILE

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    retired = (repo / "docs" / "architecture" / "legacy.md").read_text(encoding="utf-8")
    assert "## Agent Index\n\n- **Status:** retired\n" in retired
    assert "- **Status:** retired\n\n<!-- agent-practice-docs-retired\n" in retired


def test_bare_keep_in_place_retirement_plans_clean_and_applies_without_crash(
    tmp_path: Path,
) -> None:
    """Regression: a keep-in-place request with no replacement previously
    planned clean (blockers == ()) but crashed on apply with "reference
    cannot be rewritten" the moment it had any inbound reference, because
    apply attempted a rewrite plan never modeled as required. The retired doc
    keeps its own path, so there is nothing to rewrite: an inbound reference
    is report-only regardless of whether a replacement was ever supplied.
    """
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/legacy.md": _doc(
                "Legacy Architecture",
                kind="architecture",
                status="active",
            ),
            "docs/notes/overview.md": (
                "# Overview\n\nSee [legacy architecture](../architecture/legacy.md).\n"
            ),
        },
    )
    service = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    )
    plan = service.plan(
        candidates=[
            RetirementRequest(
                path="docs/architecture/legacy.md",
                target_status="retired",
                replacement=None,
                delete=False,
            )
        ]
    )
    item = plan.items[0]
    assert item.action is RetentionAction.RETIRE_KEEP_FILE
    assert item.blockers == ()
    assert any(
        reference.source_path == "docs/notes/overview.md"
        and reference.target_path == "docs/architecture/legacy.md"
        for reference in plan.report_only_references
    )

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    overview = (repo / "docs" / "notes" / "overview.md").read_text(encoding="utf-8")
    assert "../architecture/legacy.md" in overview
    retired = (repo / "docs" / "architecture" / "legacy.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in retired


def test_delete_after_retirement_never_rewrites_archived_history(tmp_path: Path) -> None:
    """Regression: apply rewrote every inbound reference for a deleting
    retirement, including docs/_archive/**, turning frozen historical prose
    false. A normal doc's reference is still rewritten (the target genuinely
    disappears); the archived doc is left untouched and reported instead.
    """
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": _doc(
                "Old Architecture",
                kind="architecture",
                status="superseded",
            ),
            "docs/architecture/new.md": _doc(
                "New Architecture",
                kind="architecture",
                status="built",
            ),
            "docs/notes/pointer.md": (
                "# Pointer\n\nSee [old architecture](../architecture/old.md).\n"
            ),
            "docs/_archive/handoff/old-handoff.md": (
                "# Old Handoff\n\nSee [old architecture](../../architecture/old.md).\n"
            ),
        },
    )
    service = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    )
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
            )
        ]
    )
    item = plan.items[0]
    assert item.action is RetentionAction.DELETE_AFTER_RETIREMENT
    assert any(
        reference.source_path == "docs/_archive/handoff/old-handoff.md"
        for reference in plan.report_only_references
    )

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    pointer = (repo / "docs" / "notes" / "pointer.md").read_text(encoding="utf-8")
    assert "../architecture/new.md" in pointer

    archived = (repo / "docs" / "_archive" / "handoff" / "old-handoff.md").read_text(
        encoding="utf-8"
    )
    assert "../../architecture/old.md" in archived
