"""Doc-retire planning: which documents may be retired, deferred or deleted."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.workflows.retire import (
    RetentionAction,
)
from tests.workflows.retire.retire_support import db_with_paths as _db_with_paths
from tests.workflows.retire.retire_support import doc_text as _doc
from tests.workflows.retire.retire_support import repo_from_files as _repo
from tests.workflows.retire.retire_support import retire_service_for as _service
from tests.workflows.retire.retire_support import retirement_request as _request

if TYPE_CHECKING:
    from pathlib import Path


def test_implemented_spec_without_adversarial_review_is_blocked(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/implemented.md": _doc(
                "Implemented Spec",
                kind="spec",
                status="implemented",
            ),
            "docs/architecture/built.md": _doc(
                "Built Evidence",
                kind="architecture",
                status="built",
            ),
        },
    )

    plan = _service(repo).plan(
        candidates=[
            _request(
                "docs/specs/implemented.md",
                target_status="implemented",
                replacement="docs/architecture/built.md",
            )
        ]
    )

    item = plan.items[0]
    assert item.action is RetentionAction.DEFER
    assert "missing_adversarial_review" in item.blockers


def test_implemented_spec_with_review_but_no_replacement_evidence_requires_owner_decision(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/implemented.md": _doc(
                "Implemented Spec",
                kind="spec",
                status="implemented",
                review=True,
                body="Preserve rollout constraints.",
            ),
        },
    )

    plan = _service(repo).plan(
        candidates=[
            _request(
                "docs/specs/implemented.md",
                target_status="implemented",
                residual_intent="Preserve rollout constraints.",
            )
        ]
    )

    item = plan.items[0]
    assert item.action is RetentionAction.REQUIRES_OWNER_DECISION
    assert "missing_replacement_evidence" in item.owner_decision_reasons
    assert item.retained_knowledge.title == "Implemented Spec"
    assert item.retained_knowledge.kind == "spec"
    assert item.retained_knowledge.status == "implemented"
    assert item.retained_knowledge.residual_intent == "Preserve rollout constraints."
    assert item.retained_knowledge.sections["adversarial_review"] == (
        "Reviewed against implementation."
    )


def test_superseded_non_spec_with_replacement_and_no_inbound_refs_can_delete(
    tmp_path: Path,
) -> None:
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
        },
    )

    plan = _service(repo).plan(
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
    assert item.blockers == ()
    assert item.retained_knowledge.replacement == "docs/architecture/new.md"


def test_missing_replacement_defers_destructive_retirement(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": _doc(
                "Old Architecture",
                kind="architecture",
                status="superseded",
            ),
        },
    )

    item = (
        _service(repo)
        .plan(
            candidates=[
                _request(
                    "docs/architecture/old.md",
                    target_status="superseded",
                    replacement="docs/architecture/missing.md",
                )
            ]
        )
        .items[0]
    )

    assert item.action is RetentionAction.DEFER
    assert "replacement_missing" in item.blockers


def test_delete_without_replacement_or_retained_evidence_is_refused(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": _doc(
                "Old Architecture",
                kind="architecture",
                status="superseded",
            ),
        },
    )

    item = (
        _service(repo)
        .plan(
            candidates=[
                _request(
                    "docs/architecture/old.md",
                    target_status="superseded",
                    replacement=None,
                )
            ]
        )
        .items[0]
    )

    assert item.action is RetentionAction.DEFER
    assert "missing_retained_evidence" in item.blockers


def test_inbound_reference_blocks_deletion_until_rewrite_target_exists(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/context/current-state.md": (
                "# Current State\n\nSee [old architecture](../architecture/old.md).\n"
            ),
            "docs/architecture/old.md": _doc(
                "Old Architecture",
                kind="architecture",
                status="superseded",
            ),
        },
    )
    service = _service(repo)
    request = _request(
        "docs/architecture/old.md",
        target_status="superseded",
        replacement="docs/architecture/new.md",
    )

    blocked = service.plan(candidates=[request]).items[0]
    assert blocked.action is RetentionAction.DEFER
    assert "rewrite_target_missing" in blocked.blockers
    assert len(blocked.inbound_references) == 1
    reference = blocked.inbound_references[0]
    assert reference.source_path == "docs/context/current-state.md"
    assert reference.rewrite_target_exists is False
    assert reference.replacement_text == "../architecture/new.md"

    new_path = repo / "docs" / "architecture" / "new.md"
    new_path.write_text(
        _doc("New Architecture", kind="architecture", status="built"),
        encoding="utf-8",
    )

    rewritable = service.plan(candidates=[request]).items[0]
    assert rewritable.action is RetentionAction.DELETE_AFTER_RETIREMENT
    assert rewritable.blockers == ()
    assert rewritable.inbound_references[0].rewrite_target_exists is True


def test_config_hidden_inbound_reference_blocks_deletion(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/_archive/governance.md": ("# Governance\n\nSee [old](../architecture/old.md).\n"),
            "docs/architecture/old.md": _doc(
                "Old Architecture",
                kind="architecture",
                status="superseded",
            ),
        },
    )

    item = (
        _service(repo)
        .plan(
            candidates=[
                _request(
                    "docs/architecture/old.md",
                    target_status="superseded",
                    replacement=None,
                )
            ]
        )
        .items[0]
    )

    assert item.action is RetentionAction.DEFER
    assert "unrewritable_references" in item.blockers
    assert [reference.source_path for reference in item.inbound_references] == [
        "docs/_archive/governance.md"
    ]


def test_nested_tracked_markdown_inbound_reference_blocks_deletion(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": _doc(
                "Old Architecture",
                kind="architecture",
                status="superseded",
            ),
            "packages/service/README.md": (
                "# Service\n\nSee [old architecture](../../docs/architecture/old.md).\n"
            ),
        },
    )

    item = (
        _service(repo)
        .plan(
            candidates=[
                _request(
                    "docs/architecture/old.md",
                    target_status="superseded",
                    replacement=None,
                )
            ]
        )
        .items[0]
    )

    assert item.action is RetentionAction.DEFER
    assert "unrewritable_references" in item.blockers
    assert [reference.source_path for reference in item.inbound_references] == [
        "packages/service/README.md"
    ]


def test_stale_docs_are_report_only_unless_included_and_health_reports_db_only_docs(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/stale.md": _doc("Stale Doc", kind="process", status="stale"),
            "docs/active.md": _doc("Active Doc", kind="process", status="active"),
        },
    )
    _db_with_paths(repo, ["docs/stale.md", "docs/db-only.md"])
    service = _service(repo)

    report_only = service.plan(include_stale=False)
    assert [doc.path for doc in report_only.report_only] == ["docs/stale.md"]
    assert report_only.items == ()
    assert report_only.index_health.missing_db_only_docs == ("docs/db-only.md",)

    included = service.plan(include_stale=True)
    assert [item.path for item in included.items] == ["docs/stale.md"]
    assert included.report_only == ()
