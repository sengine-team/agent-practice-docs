"""Doc-retire apply guards: plan identity, confirmation and tamper refusal."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.workflows.retire import (
    ApplyConfirmationError,
    DocRetireService,
    PlanChangedError,
    RetentionAction,
    RetirementRequest,
    RetirementRequestError,
)
from tests.conftest import git_run
from tests.workflows.retire.retire_support import db_with_paths as _db_with_paths
from tests.workflows.retire.retire_support import doc_text as _doc
from tests.workflows.retire.retire_support import repo_from_files as _repo
from tests.workflows.retire.retire_support import retire_service_for as _service
from tests.workflows.retire.retire_support import retirement_request as _request

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "unsafe_path",
    ["docs/architecture/legacy\n### forged.md", "docs/architecture/legacy\u2028forged.md"],
)
def test_plan_rejects_control_path_before_mutating_decisions(
    tmp_path: Path, unsafe_path: str
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/legacy.md": _doc(
                "Legacy Architecture",
                kind="architecture",
                status="superseded",
            ),
        },
    )
    source = repo / "docs" / "architecture" / "legacy.md"
    original = source.read_bytes()

    with pytest.raises(RetirementRequestError, match="control or line-separator"):
        _service(repo).plan(
            candidates=[
                _request(
                    unsafe_path,
                    target_status="superseded",
                    replacement="docs/architecture/replacement.md",
                )
            ]
        )

    assert source.read_bytes() == original
    assert not (repo / "docs" / "context" / "decisions.md").exists()


def test_apply_rejects_stale_plan_when_governance_ref_is_added_after_review(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Governance\n\nNo retirement references yet.\n",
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
    service = _service(repo)
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
            )
        ]
    )
    (repo / "AGENT-PRACTICE-DOCS.md").write_text(
        "# Governance\n\nNew ref to [old architecture](docs/architecture/old.md).\n",
        encoding="utf-8",
    )

    with pytest.raises(PlanChangedError, match="current_plan"):
        service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert (repo / "docs" / "architecture" / "old.md").is_file()


def test_service_rejects_db_path_outside_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/present.md": "# Present\n"})

    with pytest.raises(PathSafetyError, match="escapes repo root"):
        DocRetireService(
            repo_root=repo,
            db_path=tmp_path.parent / "outside-index.db",
        )


@pytest.mark.parametrize(
    ("mutation", "expected_reason"),
    [
        ("head", "git_head"),
        ("config", "config"),
        ("db", "db_baseline"),
        ("write_set", "write_set"),
    ],
)
def test_apply_refuses_when_plan_identity_inputs_change(
    tmp_path: Path,
    mutation: str,
    expected_reason: str,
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
    _db_with_paths(repo, ["docs/architecture/old.md"])
    service = _service(repo)
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
            )
        ]
    )

    if mutation == "head":
        (repo / "docs" / "unrelated.md").write_text("# unrelated\n", encoding="utf-8")
        git_run(repo, "add", "docs/unrelated.md")
        git_run(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "change-head")
    elif mutation == "config":
        (repo / "agent-practice-docs.toml").write_text("freshness_days = 7\n", encoding="utf-8")
    elif mutation == "db":
        con = sqlite3.connect(repo / ".agent-practice-docs" / "index.db")
        try:
            con.execute(
                "INSERT INTO docs(path, status, title, terms, body) VALUES (?,?,?,?,?)",
                ("docs/db-only.md", "active", "DB only", "", "# DB only\n"),
            )
            con.commit()
        finally:
            con.close()
    else:
        (repo / "docs" / "architecture" / "old.md").write_text(
            _doc("Changed Architecture", kind="architecture", status="superseded"),
            encoding="utf-8",
        )

    with pytest.raises(PlanChangedError, match=expected_reason):
        service.apply(
            plan,
            apply=True,
            confirm=True,
            reviewed_plan_id=plan.plan_id,
        )


def test_apply_refuses_dirty_write_set_for_non_spec_retirement(tmp_path: Path) -> None:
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
    (repo / "docs" / "architecture" / "old.md").write_text(
        _doc("Dirty Architecture", kind="architecture", status="superseded"),
        encoding="utf-8",
    )
    service = _service(repo)
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
            )
        ]
    )
    assert plan.items[0].action is RetentionAction.DELETE_AFTER_RETIREMENT

    with pytest.raises(PlanChangedError, match="dirty_write_set"):
        service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert (repo / "docs" / "architecture" / "old.md").is_file()


def test_apply_requires_apply_confirm_and_reviewed_plan_id(tmp_path: Path) -> None:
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
    service = _service(repo)
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
            )
        ]
    )

    with pytest.raises(ApplyConfirmationError, match="apply"):
        service.apply(plan, apply=False, confirm=True, reviewed_plan_id=plan.plan_id)
    with pytest.raises(ApplyConfirmationError, match="confirm"):
        service.apply(plan, apply=True, confirm=False, reviewed_plan_id=plan.plan_id)
    with pytest.raises(ApplyConfirmationError, match="reviewed_plan_id"):
        service.apply(plan, apply=True, confirm=True, reviewed_plan_id="not-the-plan")


def test_apply_rejects_tampered_plan_items_under_old_plan_id(tmp_path: Path) -> None:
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
    service = _service(repo)
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
            )
        ]
    )
    tampered = replace(plan, items=())

    with pytest.raises(PlanChangedError, match="plan_payload"):
        service.apply(
            tampered,
            apply=True,
            confirm=True,
            reviewed_plan_id=plan.plan_id,
        )


def test_apply_rejects_tampered_request_content_under_old_plan_id(tmp_path: Path) -> None:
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
    service = _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    )
    plan = service.plan(
        candidates=[
            RetirementRequest(
                path="docs/architecture/old.md",
                target_status="superseded",
                delete=False,
                decision="Reviewed decision.",
                residual_intent="Preserve original rollout note.",
            )
        ]
    )
    assert plan.items[0].action is RetentionAction.RETIRE_WITH_DECISION
    tampered_request = replace(
        plan.items[0].request,
        decision="Tampered decision.",
    )
    tampered_item = replace(plan.items[0], request=tampered_request)
    tampered = replace(plan, items=(tampered_item,))

    with pytest.raises(PlanChangedError, match=r"plan_payload|plan_id"):
        service.apply(
            tampered,
            apply=True,
            confirm=True,
            reviewed_plan_id=plan.plan_id,
        )

    assert not (repo / "docs" / "context" / "decisions.md").exists()


def test_include_stale_plan_rejects_new_stale_candidate_after_review(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "agent-practice-docs.toml": 'mode = "filesystem"\n',
            "docs/stale-a.md": _doc("Stale A", kind="process", status="stale"),
        },
    )
    service = _service(repo)
    plan = service.plan(include_stale=True)
    assert [item.path for item in plan.items] == ["docs/stale-a.md"]

    (repo / "docs" / "stale-b.md").write_text(
        _doc("Stale B", kind="process", status="stale"),
        encoding="utf-8",
    )

    with pytest.raises(PlanChangedError, match="current_plan"):
        service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)
