from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.index.store.backend import SqliteFtsBackend
from agent_practice_docs.index.store.db_baseline import DbBaseline
from agent_practice_docs.retrieval.search import build_doc_payload
from agent_practice_docs.workflows.maintenance import index_health
from agent_practice_docs.workflows.retire import (
    ApplyConfirmationError,
    DocRetireService,
    PlanChangedError,
    RetentionAction,
    RetirementRequest,
    RetirementRequestError,
    StrictCheckFailed,
    WorktreeState,
    retirement_request_from_json,
    retirement_requests_from_json,
)
from agent_practice_docs.workflows.retire import service as retire_service
from tests.conftest import git_run, make_git_repo


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def _doc(
    title: str,
    *,
    kind: str,
    status: str,
    review: bool = False,
    evidence: str | None = None,
    body: str = "",
) -> str:
    lines = [
        f"# {title}",
        "",
        "## Agent Index",
        f"- **Kind:** {kind}",
        f"- **Status:** {status}",
    ]
    if evidence is not None:
        lines.append(f"- **Evidence:** [Evidence]({evidence})")
    if review:
        lines.extend(["", "## Adversarial Review", "", "Reviewed against implementation."])
    if body:
        lines.extend(["", "## Notes", "", body])
    return "\n".join(lines) + "\n"


def _service(
    repo: Path,
    *,
    strict_check_fn: Callable[[Path], None] | None = None,
    reindex_fn: Callable[[Path, Path], None] | None = None,
) -> DocRetireService:
    return DocRetireService(
        repo_root=repo,
        db_path=repo / ".agent-practice-docs" / "index.db",
        worktree_state_fn=lambda _repo: WorktreeState(
            clean=True,
            isolated=True,
            detail="test worktree",
        ),
        strict_check_fn=strict_check_fn,
        reindex_fn=reindex_fn,
    )


def _db_with_paths(repo: Path, paths: list[str]) -> None:
    db_path = repo / ".agent-practice-docs" / "index.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    backend = SqliteFtsBackend(db_path)
    try:
        nodes = [Node(path=path, title=path, status=Status.active) for path in paths]
        backend.index(nodes, {path: f"# {path}\n" for path in paths})
    finally:
        backend.con.close()


def _indexed_paths(repo: Path) -> list[str]:
    con = sqlite3.connect(repo / ".agent-practice-docs" / "index.db")
    try:
        return [
            str(row[0]) for row in con.execute("SELECT path FROM docs ORDER BY path").fetchall()
        ]
    finally:
        con.close()


def _indexed_doc(repo: Path, path: str) -> tuple[str, str]:
    con = sqlite3.connect(repo / ".agent-practice-docs" / "index.db")
    try:
        row = con.execute("SELECT status, body FROM docs WHERE path = ?", (path,)).fetchone()
    finally:
        con.close()
    if row is None:
        raise AssertionError(f"{path} was not indexed")
    return str(row[0]), str(row[1])


def _request(
    path: str,
    *,
    target_status: str,
    replacement: str | None = None,
    delete: bool = True,
    decision: str | None = None,
    residual_intent: str | None = None,
) -> RetirementRequest:
    return RetirementRequest(
        path=path,
        target_status=target_status,
        replacement=replacement,
        delete=delete,
        decision=decision,
        residual_intent=residual_intent,
    )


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


def test_retirement_request_normalization_preserves_printable_unicode_paths() -> None:
    request = retirement_request_from_json(
        {
            "path": "docs/architecture/Δ-design.md",
            "replacement": "docs/architecture/café.md",
            "move_to": "docs/archive/文書.md",
        }
    )

    assert request.path == "docs/architecture/Δ-design.md"
    assert request.replacement == "docs/architecture/café.md"
    assert request.move_to == "docs/archive/文書.md"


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
        repo, load_config(repo), repo / ".agent-practice-docs" / "index.db", semantic=False
    )
    for path in ("docs/one/legacy.md", "docs/two/legacy.md"):
        heading = f"{date.today().isoformat()} Retired: {path}"
        assert decisions.count(f"### {heading}") == 1
        section = build_doc_payload(
            index,
            "docs/context/decisions.md",
            body_mode="section",
            heading=heading,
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


def test_delete_after_retirement_applies_under_default_git_mode(tmp_path: Path) -> None:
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

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert not (repo / "docs" / "architecture" / "old.md").exists()
    assert "docs/architecture/old.md" not in _indexed_paths(repo)
    assert (repo / "docs" / "context" / "decisions.md").is_file()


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


def test_move_only_applies_under_default_git_mode(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/notes/source.md": _doc(
                "Source",
                kind="process",
                status="active",
            ),
        },
    )
    service = _service(repo)
    plan = service.plan(
        candidates=[
            RetirementRequest(
                path="docs/notes/source.md",
                target_status="active",
                move_to="docs/notes/moved.md",
            )
        ]
    )
    assert plan.items[0].action is RetentionAction.MOVE_ONLY

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert not (repo / "docs" / "notes" / "source.md").exists()
    assert (repo / "docs" / "notes" / "moved.md").is_file()
    paths = _indexed_paths(repo)
    assert "docs/notes/source.md" not in paths
    assert "docs/notes/moved.md" in paths


def test_move_only_rewrites_inbound_markdown_reference_before_move(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/context/current-state.md": (
                "# Current State\n\nSee [source note](../notes/source.md).\n"
            ),
            "docs/notes/source.md": _doc(
                "Source",
                kind="process",
                status="active",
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
                path="docs/notes/source.md",
                target_status="active",
                move_to="docs/notes/moved.md",
            )
        ]
    )
    item = plan.items[0]
    assert item.action is RetentionAction.MOVE_ONLY
    assert item.inbound_references[0].source_path == "docs/context/current-state.md"
    assert item.inbound_references[0].replacement_text == "../notes/moved.md"

    service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    current_state = (repo / "docs" / "context" / "current-state.md").read_text(encoding="utf-8")
    assert "../notes/source.md" not in current_state
    assert "../notes/moved.md" in current_state
    assert not (repo / "docs" / "notes" / "source.md").exists()
    assert (repo / "docs" / "notes" / "moved.md").is_file()


def test_reference_rewrite_uses_atomic_replace_not_direct_write_text(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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
            )
        ]
    )
    rewritten_path = repo / "docs" / "context" / "current-state.md"
    original_write_text = Path.write_text

    def reject_direct_rewrite(
        path: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        if path == rewritten_path:
            raise AssertionError("rewritten markdown must use atomic replace")
        return original_write_text(path, data, encoding=encoding, errors=errors, newline=newline)

    monkeypatch.setattr(Path, "write_text", reject_direct_rewrite)

    _service(
        repo,
        reindex_fn=lambda _repo, _db: None,
        strict_check_fn=lambda _repo: None,
    ).apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert "../architecture/new.md" in rewritten_path.read_text(encoding="utf-8")


def test_default_health_uses_index_health_without_rebuilding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/present.md": _doc("Present Doc", kind="process", status="active"),
        },
    )
    _db_with_paths(repo, ["docs/present.md", "docs/db-only.md"])

    def forbidden_build_index(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("doc-retirer plan must capture health before any rebuild")

    baseline_reads: list[Path] = []
    real_read_db_baseline = index_health.read_db_baseline

    def counted_read_db_baseline(db_path: Path) -> DbBaseline:
        baseline_reads.append(db_path)
        return real_read_db_baseline(db_path)

    monkeypatch.setattr(
        "agent_practice_docs.workflows.retire.service.build_index", forbidden_build_index
    )
    monkeypatch.setattr(
        "agent_practice_docs.workflows.maintenance.index_health.read_db_baseline",
        counted_read_db_baseline,
    )

    plan = _service(repo).plan()

    # The service reads the database baseline only through build_index_health.
    assert not hasattr(retire_service, "read_db_baseline")
    assert len(baseline_reads) == 1
    assert plan.index_health.db_baseline.available is True
    assert plan.index_health.missing_db_only_docs == ("docs/db-only.md",)
    assert plan.index_health.checked_before_rebuild is True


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

    with pytest.raises(PlanChangedError, match="plan_payload|plan_id"):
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


def test_strict_check_failure_rolls_back_tombstone_decision_and_reference_writes(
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
            "docs/architecture/new.md": _doc(
                "New Architecture",
                kind="architecture",
                status="built",
            ),
        },
    )
    original_current = (repo / "docs" / "context" / "current-state.md").read_text(encoding="utf-8")
    original_old = (repo / "docs" / "architecture" / "old.md").read_text(encoding="utf-8")

    def fail_strict_check(_repo: Path) -> None:
        raise StrictCheckFailed("forced strict-check failure")

    plan = _service(repo, strict_check_fn=fail_strict_check).plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
                delete=False,
                decision="Retire old architecture in favor of the built design.",
                residual_intent="Keep rollout constraints.",
            )
        ]
    )
    assert plan.items[0].action is RetentionAction.RETIRE_WITH_DECISION

    with pytest.raises(StrictCheckFailed, match="forced strict-check failure"):
        _service(repo, strict_check_fn=fail_strict_check).apply(
            plan,
            apply=True,
            confirm=True,
            reviewed_plan_id=plan.plan_id,
        )

    assert (repo / "docs" / "architecture" / "old.md").read_text(encoding="utf-8") == original_old
    assert (repo / "docs" / "context" / "current-state.md").read_text(
        encoding="utf-8"
    ) == original_current
    assert not (repo / "docs" / "context" / "decisions.md").exists()


def test_strict_check_failure_after_reindex_rolls_back_db_to_file_state(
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
    original_old = (repo / "docs" / "architecture" / "old.md").read_text(encoding="utf-8")

    def fail_strict_check(_repo: Path) -> None:
        raise StrictCheckFailed("forced strict check failure after reindex")

    service = _service(repo, strict_check_fn=fail_strict_check)
    plan = service.plan(
        candidates=[
            _request(
                "docs/architecture/old.md",
                target_status="superseded",
                replacement="docs/architecture/new.md",
                delete=False,
            )
        ]
    )
    assert plan.items[0].action is RetentionAction.RETIRE_KEEP_FILE

    with pytest.raises(StrictCheckFailed, match="forced strict check failure after reindex"):
        service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan.plan_id)

    assert (repo / "docs" / "architecture" / "old.md").read_text(encoding="utf-8") == original_old
    status, body = _indexed_doc(repo, "docs/architecture/old.md")
    assert status == "superseded"
    assert "agent-practice-docs-retired" not in body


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


def test_retirement_request_from_json_parses_all_fields() -> None:
    request = retirement_request_from_json(
        {
            "path": "docs/architecture/old.md",
            "target_status": "retired",
            "replacement": "docs/architecture/new.md",
            "delete": True,
            "move_to": "docs/architecture/moved.md",
            "decision": "Superseded by the new architecture doc.",
            "residual_intent": "Historical cross-reference only.",
        }
    )
    assert request == RetirementRequest(
        path="docs/architecture/old.md",
        target_status="retired",
        replacement="docs/architecture/new.md",
        delete=True,
        move_to="docs/architecture/moved.md",
        decision="Superseded by the new architecture doc.",
        residual_intent="Historical cross-reference only.",
    )


def test_retirement_request_from_json_defaults_optional_fields() -> None:
    request = retirement_request_from_json({"path": "docs/a.md"})
    assert request == RetirementRequest(path="docs/a.md")


def test_retirement_request_from_json_rejects_unknown_field_naming_it() -> None:
    with pytest.raises(RetirementRequestError, match="unknown field.*taget_status"):
        retirement_request_from_json({"path": "docs/a.md", "taget_status": "retired"})


def test_retirement_request_from_json_rejects_multiple_unknown_fields() -> None:
    with pytest.raises(RetirementRequestError, match="foo, oops"):
        retirement_request_from_json({"path": "docs/a.md", "oops": 1, "foo": 2})


def test_retirement_request_from_json_requires_path() -> None:
    with pytest.raises(RetirementRequestError, match="requires path"):
        retirement_request_from_json({"target_status": "retired"})


def test_retirement_request_from_json_rejects_non_string_field() -> None:
    with pytest.raises(RetirementRequestError, match="'target_status'.*string"):
        retirement_request_from_json({"path": "docs/a.md", "target_status": 1})


def test_retirement_request_from_json_rejects_non_bool_delete() -> None:
    with pytest.raises(RetirementRequestError, match="'delete'.*boolean"):
        retirement_request_from_json({"path": "docs/a.md", "delete": "yes"})


def test_retirement_requests_from_json_none_returns_empty_list() -> None:
    assert retirement_requests_from_json(None) == []


def test_retirement_requests_from_json_parses_each_candidate() -> None:
    requests = retirement_requests_from_json(
        [{"path": "docs/a.md"}, {"path": "docs/b.md", "delete": True}]
    )
    assert requests == [
        RetirementRequest(path="docs/a.md"),
        RetirementRequest(path="docs/b.md", delete=True),
    ]
