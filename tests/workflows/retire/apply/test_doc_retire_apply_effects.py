"""Doc-retire apply effects: git-mode apply, moves, reference rewrites, rollback."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.workflows.maintenance import index_health
from agent_practice_docs.workflows.retire import (
    DocRetireError,
    RetentionAction,
    RetirementRequest,
    StrictCheckFailed,
    transaction,
)
from agent_practice_docs.workflows.retire import service as retire_service
from tests.workflows.retire.retire_support import db_with_paths as _db_with_paths
from tests.workflows.retire.retire_support import doc_text as _doc
from tests.workflows.retire.retire_support import indexed_doc as _indexed_doc
from tests.workflows.retire.retire_support import indexed_paths as _indexed_paths
from tests.workflows.retire.retire_support import repo_from_files as _repo
from tests.workflows.retire.retire_support import retire_service_for as _service
from tests.workflows.retire.retire_support import retirement_request as _request

if TYPE_CHECKING:
    from agent_practice_docs.index.store.db_baseline import DbBaseline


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
        "agent_practice_docs.workflows.retire.environment.build_index", forbidden_build_index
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


def test_rollback_restores_the_other_files_when_one_restore_fails(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("a\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("b\n", encoding="utf-8")
    tx = transaction.FileTransaction(tmp_path)
    tx.write_text("a.md", "new a\n", action="rewrite_references")
    tx.write_text("b.md", "new b\n", action="rewrite_references")
    # A directory in the file's place makes that one restore fail.
    (tmp_path / "b.md").unlink()
    (tmp_path / "b.md").mkdir()

    with pytest.raises(DocRetireError, match=r"b\.md: "):
        tx.rollback()

    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "a\n"
