"""Doc-retire decision records: evidence entries, rollback and byte-stable logs."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import load_config
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.retrieval.payload import DocBodyRequest, build_doc_payload
from agent_practice_docs.workflows.retire import (
    RetentionAction,
    StrictCheckFailed,
)
from tests.workflows.retire.retire_support import doc_text as _doc
from tests.workflows.retire.retire_support import repo_from_files as _repo
from tests.workflows.retire.retire_support import retire_service_for as _service
from tests.workflows.retire.retire_support import retirement_request as _request

if TYPE_CHECKING:
    from pathlib import Path


def test_delete_after_retirement_writes_decision_evidence_before_deleting(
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
    plan = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    ).plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
                residual_intent="Keep rollout constraints.",
            )
        ]
    )

    result = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    ).apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert not (repo / "docs" / "architecture" / "old.md").exists()
    decisions = (repo / "docs" / "context" / "decisions.md").read_text(encoding="utf-8")
    assert plan.plan_id in decisions
    assert "docs/architecture/old.md" in decisions
    assert "docs/architecture/new.md" in decisions
    assert "Keep rollout constraints." in decisions
    assert any(operation.action == "append_decision" for operation in result.manifest.operations)
    assert any(operation.action == "delete" for operation in result.manifest.operations)


def test_two_retirements_have_unique_retrievable_decision_sections(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/one/legacy.md": _doc(
                "First Legacy",
                kind="architecture",
                status="superseded",
            ),
            "docs/two/legacy.md": _doc(
                "Second Legacy",
                kind="architecture",
                status="superseded",
            ),
            "docs/architecture/replacement.md": _doc(
                "Replacement",
                kind="architecture",
                status="built",
            ),
            "docs/context/decisions.md": "# Decisions\n\n### Existing Decision\n\nPreserved history.\n",
        },
    )
    requests = [
        _request(
            path,
            target_status="superseded",
            replacement="docs/architecture/replacement.md",
            delete=False,
            decision=f"Retire {path} after replacement.",
            residual_intent=f"Retain the evidence for {path}.",
        )
        for path in ("docs/one/legacy.md", "docs/two/legacy.md")
    ]
    service = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    )
    plan = service.plan(candidates=requests)

    result = service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)
    decisions_path = repo / "docs" / "context" / "decisions.md"
    decisions = decisions_path.read_text(encoding="utf-8")
    assert decisions.startswith("# Decisions\n\n### Existing Decision\n\nPreserved history.\n")
    assert any(operation.action == "append_decision" for operation in result.manifest.operations)

    index = build_index(
        repo,
        load_config(repo),
        repo / ".agent-practice-docs" / "index.db",
        BuildOptions(semantic=False),
    )
    for path in ("docs/one/legacy.md", "docs/two/legacy.md"):
        heading = f"{date.today().isoformat()} Retired: {path}"
        assert decisions.count(f"### {heading}") == 1
        section = build_doc_payload(
            index, "docs/context/decisions.md", DocBodyRequest(body_mode="section", heading=heading)
        )
        assert section["heading_text"] == heading
        body = section["body"]
        assert isinstance(body, str)
        assert f"- Plan ID: `{plan.plan_id}`" in body
        assert f"- Retired: `{path}`" in body
        assert "- Action: `retire_with_decision`" in body
        assert "- Replacement: `docs/architecture/replacement.md`" in body
        assert f"- Decision: Retire {path} after replacement." in body
        assert f"- Residual intent: Retain the evidence for {path}." in body
        assert "- Retained evidence: `docs/architecture/replacement.md`" in body


def test_two_retirements_roll_back_decision_entries_after_strict_check_failure(
    tmp_path: Path,
) -> None:
    original_decisions = "# Decisions\n\n### Existing Decision\n\nPreserved history.\n"
    repo = _repo(
        tmp_path,
        {
            "docs/one/legacy.md": _doc("First Legacy", kind="architecture", status="superseded"),
            "docs/two/legacy.md": _doc("Second Legacy", kind="architecture", status="superseded"),
            "docs/architecture/replacement.md": _doc(
                "Replacement",
                kind="architecture",
                status="built",
            ),
            "docs/context/decisions.md": original_decisions,
        },
    )
    original_docs = {
        path: (repo / path).read_text(encoding="utf-8")
        for path in ("docs/one/legacy.md", "docs/two/legacy.md")
    }

    def fail_strict_check(_repo: Path) -> None:
        raise StrictCheckFailed("forced strict-check failure")

    plan = _service(repo, strict_check_fn=fail_strict_check).plan(
        candidates=[
            _request(
                path,
                target_status="superseded",
                replacement="docs/architecture/replacement.md",
                delete=False,
            )
            for path in ("docs/one/legacy.md", "docs/two/legacy.md")
        ]
    )

    with pytest.raises(StrictCheckFailed, match="forced strict-check failure"):
        _service(repo, strict_check_fn=fail_strict_check).apply(
            plan,
            apply=True,
            confirm=True,
            reviewed_plan_id=plan.plan_id,
        )

    assert (repo / "docs" / "context" / "decisions.md").read_text(
        encoding="utf-8"
    ) == original_decisions
    for path, original in original_docs.items():
        assert (repo / path).read_text(encoding="utf-8") == original


def test_no_self_link_when_replacement_references_target(tmp_path: Path) -> None:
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
                body="Implements [the feature spec](../specs/feature.md).",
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
    assert item.action is RetentionAction.RETIRE_KEEP_FILE

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    built = (repo / "docs" / "architecture" / "built.md").read_text(encoding="utf-8")
    # The replacement doc's link to the retired spec must survive verbatim, never
    # rewritten into a self-link pointing at the replacement itself.
    assert "../specs/feature.md" in built
    assert "(built.md)" not in built
    assert all(
        reference.source_path != "docs/architecture/built.md"
        for reference in item.inbound_references
    )


def test_retire_keeps_decisions_log_byte_identical(tmp_path: Path) -> None:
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
            "docs/context/decisions.md": (
                "# Decisions\n\n## Earlier Decision\n\n"
                "We adopted [the feature spec](../specs/feature.md).\n"
            ),
        },
    )
    decisions_path = repo / "docs" / "context" / "decisions.md"
    original_decisions = decisions_path.read_bytes()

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
    assert plan.items[0].action is RetentionAction.RETIRE_KEEP_FILE
    assert any(
        reference.source_path == "docs/context/decisions.md"
        and reference.target_path == "docs/specs/feature.md"
        for reference in plan.report_only_references
    )

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert decisions_path.read_bytes() == original_decisions
