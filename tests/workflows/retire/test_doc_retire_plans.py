"""Doc-retire plan profile: implemented plans retire through promote-to-architecture."""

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

# --- Plan promotion profile (kind=plan retires through promote-to-architecture) ---
#
# Promotion of durable content into the replacement architecture doc is
# human-authored for plans exactly as it is for specs: the replacement arch doc
# must pre-exist (or the item DEFERs via _replacement_missing). These tests cover
# the profile gating, evidence discipline, and tombstone-with-replacement
# behavior; the engine does not auto-extract a plan's prose.

PLAN_WITH_CHECKLIST = """\
# Token Budget Plan

## Agent Index
- **Kind:** plan
- **Status:** implemented
- **Evidence:** [Evidence](../architecture/built.md)

## Design

The retirement service promotes durable plan prose into the architecture doc.

## TDD Steps

- [ ] Write the failing test for the budget cap
- [ ] Implement the cap
- [x] Run the full gate
"""


def test_implemented_plan_retires_through_promotion_profile(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/plans/token-budget.md": PLAN_WITH_CHECKLIST,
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
                "docs/plans/token-budget.md",
                target_status="implemented",
                replacement="docs/architecture/built.md",
                delete=False,
            )
        ]
    )
    item = plan.items[0]

    # A plan is a first-class promotion candidate, and unlike a spec it does NOT
    # require an `## Adversarial Review` section to retire.
    assert item.action is RetentionAction.RETIRE_KEEP_FILE
    assert "missing_adversarial_review" not in item.blockers
    assert item.blockers == ()

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    retired = (repo / "docs" / "plans" / "token-budget.md").read_text(encoding="utf-8")
    assert "<!-- agent-practice-docs-retired" in retired
    tombstone = retired[retired.index("<!-- agent-practice-docs-retired") :]
    assert "replacement: docs/architecture/built.md" in tombstone
    assert "- **Status:** retired" in retired


def test_retained_evidence_records_repo_root_relative_bare_token(tmp_path: Path) -> None:
    """A bare Evidence token that exists only at the repo root (not under the
    retiring doc's own directory) must be recorded repo-root-relative in both
    the tombstone `evidence:` line and the decisions.md "Retained evidence:"
    line -- matching the indexer's shape-based evidence resolution -- rather
    than doc-dir-joined into a nonexistent path like
    `docs/plans/src/pkg/mod.py`.
    """
    repo = _repo(
        tmp_path,
        {
            "docs/plans/token-budget.md": _doc(
                "Token Budget Plan",
                kind="plan",
                status="implemented",
                evidence="src/pkg/mod.py",
            ),
            "docs/architecture/built.md": _doc(
                "Built Architecture",
                kind="architecture",
                status="built",
            ),
            "src/pkg/mod.py": "value = 1\n",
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
                "docs/plans/token-budget.md",
                target_status="implemented",
                replacement="docs/architecture/built.md",
                delete=False,
                decision="Promoted; no unique durable content beyond the promotion.",
            )
        ]
    )
    item = plan.items[0]
    assert item.action is RetentionAction.RETIRE_WITH_DECISION
    assert item.retained_knowledge.evidence_paths == (
        "src/pkg/mod.py",
        "docs/architecture/built.md",
    )

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    retired = (repo / "docs" / "plans" / "token-budget.md").read_text(encoding="utf-8")
    tombstone = retired[retired.index("<!-- agent-practice-docs-retired") :]
    assert "evidence: src/pkg/mod.py, docs/architecture/built.md" in tombstone
    assert "docs/plans/src/pkg/mod.py" not in tombstone

    decisions = (repo / "docs" / "context" / "decisions.md").read_text(encoding="utf-8")
    assert "Retained evidence: `src/pkg/mod.py`, `docs/architecture/built.md`" in decisions
    assert "docs/plans/src/pkg/mod.py" not in decisions


def test_spec_retirement_capture_unchanged_regression(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/feature.md": _doc(
                "Feature Spec",
                kind="spec",
                status="implemented",
                review=True,
            ),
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
                "docs/specs/feature.md",
                target_status="implemented",
                replacement="docs/architecture/built.md",
                delete=False,
            )
        ]
    )
    item = plan.items[0]

    # Spec retirement is unchanged: keep-file retirement that still captures the
    # Adversarial Review section verbatim.
    assert item.action is RetentionAction.RETIRE_KEEP_FILE
    assert item.retained_knowledge.sections == {
        "adversarial_review": "Reviewed against implementation."
    }


def test_plan_retires_with_tombstone_pointing_at_spec_arch_doc(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/plans/redundant.md": _doc(
                "Redundant Plan",
                kind="plan",
                status="implemented",
            ),
            "docs/architecture/spec-built.md": _doc(
                "Spec Architecture",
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
                "docs/plans/redundant.md",
                target_status="implemented",
                replacement="docs/architecture/spec-built.md",
                delete=False,
            )
        ]
    )
    item = plan.items[0]

    # A plan whose durable content is wholly covered by the spec's architecture
    # doc retires against that arch doc; the human authors no redundant doc.
    assert item.action is RetentionAction.RETIRE_KEEP_FILE

    arch_docs_before = sorted(p.name for p in (repo / "docs" / "architecture").glob("*.md"))
    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)
    arch_docs_after = sorted(p.name for p in (repo / "docs" / "architecture").glob("*.md"))

    assert arch_docs_before == arch_docs_after == ["spec-built.md"]
    retired = (repo / "docs" / "plans" / "redundant.md").read_text(encoding="utf-8")
    tombstone = retired[retired.index("<!-- agent-practice-docs-retired") :]
    assert "replacement: docs/architecture/spec-built.md" in tombstone


def test_implemented_plan_without_replacement_or_evidence_requires_owner_decision(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/plans/loose.md": _doc(
                "Loose Plan",
                kind="plan",
                status="implemented",
            ),
        },
    )
    item = (
        _service(repo)
        .plan(
            candidates=[
                _request(
                    "docs/plans/loose.md",
                    target_status="implemented",
                    replacement=None,
                    delete=False,
                )
            ]
        )
        .items[0]
    )

    assert item.action is RetentionAction.REQUIRES_OWNER_DECISION
    assert "missing_replacement_evidence" in item.owner_decision_reasons


def test_active_plan_is_untouched(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/plans/active.md": _doc(
                "Active Plan",
                kind="plan",
                status="active",
            ),
        },
    )
    item = (
        _service(repo)
        .plan(
            candidates=[
                RetirementRequest(
                    path="docs/plans/active.md",
                    target_status=None,
                )
            ]
        )
        .items[0]
    )

    assert item.action is RetentionAction.KEEP_CURRENT
    assert item.blockers == ()
