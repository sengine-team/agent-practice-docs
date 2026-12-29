from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.index.indexer import (
    BuildOptions,
    build_index,
)
from agent_practice_docs.workflows.maintenance.cleanup import (
    CleanupApplyError,
    CleanupReview,
    apply_cleanup_plan,
    build_cleanup_plan,
    cleanup_manifest_relpath,
)
from tests.conftest import git_run, load_json_object, make_git_repo


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def test_cleanup_discovery_includes_untracked_docs_like_the_index(tmp_path: Path) -> None:
    """cleanup.discover_doc_paths must see the same doc set the index does (index_untracked),
    or it would rewrite/flag references inconsistently for freshly authored, uncommitted docs."""
    from agent_practice_docs.workflows.maintenance.cleanup import discover_doc_paths

    repo = make_git_repo(tmp_path, {"docs/committed.md": "# Committed\n"})
    (repo / "docs" / "untracked.md").write_text("# Untracked\n", encoding="utf-8")
    cfg = load_config(repo)
    assert cfg.index_untracked is True
    paths = discover_doc_paths(repo, cfg)
    assert "docs/committed.md" in paths
    assert "docs/untracked.md" in paths  # was excluded before the index_untracked consistency fix


def _commit_all(repo: Path) -> None:
    git_run(repo, "add", "-A")
    git_run(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "update")


def _indexed_paths(repo: Path) -> list[str]:
    connection = sqlite3.connect(repo / ".agent-practice-docs" / "index.db")
    try:
        rows = connection.execute("SELECT path FROM docs ORDER BY path").fetchall()
    finally:
        connection.close()
    return [row[0] for row in rows]


def test_dry_run_proposes_moves_for_all_superpowers_subtree_kinds(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# Plan A\n",
            "docs/superpowers/specs/b.md": "# Spec B\n",
            "docs/superpowers/notes/c.md": "# Note C\n",
            "docs/superpowers/research/2026/deep.md": "# Deep Research\n",
            "docs/superpowers/readme.md": "# Readme\n",
            "docs/plans/keep.md": "# Keep\n",
        },
    )

    plan = build_cleanup_plan(repo)

    moves = {(operation.from_path, operation.to_path) for operation in plan.proposed_operations}
    assert moves == {
        ("docs/superpowers/plans/a.md", "docs/plans/a.md"),
        ("docs/superpowers/specs/b.md", "docs/specs/b.md"),
        ("docs/superpowers/notes/c.md", "docs/notes/c.md"),
        ("docs/superpowers/research/2026/deep.md", "docs/research/2026/deep.md"),
        ("docs/superpowers/readme.md", "docs/readme.md"),
    }
    assert plan.queued_doc_retirements == []
    assert plan.blocking_reasons == []
    assert plan.applied is False


def test_dry_run_strips_nested_superpowers_segments_in_one_pass(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/superpowers/x.md": "# Nested\n",
            "docs/superpowers/superpowers/superpowers/y.md": "# Deeply Nested\n",
        },
    )

    plan = build_cleanup_plan(repo)

    moves = {(operation.from_path, operation.to_path) for operation in plan.proposed_operations}
    assert moves == {
        ("docs/superpowers/superpowers/x.md", "docs/x.md"),
        ("docs/superpowers/superpowers/superpowers/y.md", "docs/y.md"),
    }
    assert plan.blocking_reasons == []


def test_apply_rewrites_references_to_moved_non_plan_spec_doc(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/notes/c.md": "# Note C\n",
            "docs/topics/ref.md": "See [C](../superpowers/notes/c.md).\n",
        },
    )
    plan = build_cleanup_plan(repo)

    result = apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert result.applied is True
    assert not (repo / "docs/superpowers/notes/c.md").exists()
    assert (repo / "docs/notes/c.md").read_text(encoding="utf-8") == "# Note C\n"
    assert (repo / "docs/topics/ref.md").read_text(encoding="utf-8") == (
        "See [C](../notes/c.md).\n"
    )
    assert [(item.path, item.replacements) for item in result.references_updated] == [
        ("docs/topics/ref.md", 1)
    ]


def test_cleanup_queues_lifecycle_candidates_without_move(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/implemented.md": (
                "# Implemented\n\n## Agent Index\n- **Kind:** plan\n- **Status:** implemented\n"
            ),
        },
    )

    plan = build_cleanup_plan(repo)

    assert plan.proposed_operations == []
    assert [item.path for item in plan.queued_doc_retirements] == [
        "docs/superpowers/plans/implemented.md"
    ]
    assert "implemented lifecycle candidate" in plan.queued_doc_retirements[0].reason


def test_non_interactive_apply_without_confirmation_fails_without_mutation(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = build_cleanup_plan(repo)

    with pytest.raises(CleanupApplyError, match="confirmation"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=False))

    assert (repo / "docs/superpowers/plans/a.md").is_file()
    assert not (repo / "docs/plans/a.md").exists()


@pytest.mark.parametrize("changed_path", ["docs/superpowers/plans/a.md", "docs/ref.md"])
def test_apply_with_stale_plan_id_fails_after_source_or_reference_file_changes(
    tmp_path: Path,
    changed_path: str,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n",
            "docs/ref.md": "See [A](superpowers/plans/a.md).\n",
        },
    )
    plan = build_cleanup_plan(repo)
    (repo / changed_path).write_text("changed\n", encoding="utf-8")

    with pytest.raises(CleanupApplyError, match="plan id"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").exists()
    assert not (repo / "docs/plans/a.md").exists()


def test_apply_with_stale_plan_id_fails_after_head_changes(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = build_cleanup_plan(repo)
    (repo / "notes.txt").write_text("new commit\n", encoding="utf-8")
    _commit_all(repo)

    with pytest.raises(CleanupApplyError, match="plan id"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").exists()
    assert not (repo / "docs/plans/a.md").exists()


def test_apply_with_stale_plan_id_fails_after_config_changes(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = build_cleanup_plan(repo)
    (repo / "agent-practice-docs.toml").write_text(
        'exclude = ["docs/superpowers/**"]\n', encoding="utf-8"
    )

    with pytest.raises(CleanupApplyError, match="plan id"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").exists()
    assert not (repo / "docs/plans/a.md").exists()


def test_apply_with_stale_plan_id_fails_after_db_baseline_changes(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = build_cleanup_plan(repo)
    db_path = repo / ".agent-practice-docs" / "index.db"
    db_path.parent.mkdir()
    build_index(repo, load_config(repo), db_path, BuildOptions(semantic=False))

    with pytest.raises(CleanupApplyError, match="plan id"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").exists()
    assert not (repo / "docs/plans/a.md").exists()


def test_apply_with_stale_plan_id_fails_after_candidate_list_changes(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = build_cleanup_plan(repo)
    new_candidate = repo / "docs/superpowers/specs/b.md"
    new_candidate.parent.mkdir(parents=True)
    new_candidate.write_text("# B\n", encoding="utf-8")
    _commit_all(repo)

    with pytest.raises(CleanupApplyError, match="plan id"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").exists()
    assert not (repo / "docs/plans/a.md").exists()


@pytest.mark.parametrize("dirty_path", ["docs/superpowers/plans/a.md", "docs/ref.md"])
def test_apply_refuses_dirty_write_set_files_that_were_dirty_before_planning(
    tmp_path: Path,
    dirty_path: str,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n",
            "docs/ref.md": "See [A](superpowers/plans/a.md).\n",
        },
    )
    if dirty_path == "docs/ref.md":
        (repo / dirty_path).write_text(
            "Dirty ref still points at [A](superpowers/plans/a.md).\n",
            encoding="utf-8",
        )
    else:
        (repo / dirty_path).write_text("# A dirty before review\n", encoding="utf-8")
    plan = build_cleanup_plan(repo)

    with pytest.raises(CleanupApplyError, match="dirty write-set"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").exists()
    assert not (repo / "docs/plans/a.md").exists()


@pytest.mark.parametrize("target_kind", ["inside", "outside"])
def test_cleanup_rejects_symlink_source_files(tmp_path: Path, target_kind: str) -> None:
    repo = _repo(tmp_path, {"docs/real.md": "# Real\n"})
    source_parent = repo / "docs/superpowers/plans"
    source_parent.mkdir(parents=True)
    if target_kind == "inside":
        (source_parent / "a.md").symlink_to(Path("..", "..", "real.md"))
    else:
        outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
        outside.write_text("# Outside\n", encoding="utf-8")
        (source_parent / "a.md").symlink_to(outside)
    _commit_all(repo)

    with pytest.raises(PathSafetyError, match="symlink"):
        build_cleanup_plan(repo)


def test_cleanup_rejects_symlink_destination_parent(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    outside = tmp_path.parent / f"{tmp_path.name}-dest"
    outside.mkdir()
    (repo / "docs/plans").symlink_to(outside, target_is_directory=True)
    _commit_all(repo)

    with pytest.raises(PathSafetyError, match="symlink"):
        build_cleanup_plan(repo)


def test_cleanup_rejects_symlink_manifest_path(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = build_cleanup_plan(repo)
    manifest = repo / cleanup_manifest_relpath(plan.plan_id)
    manifest.parent.mkdir(parents=True)
    outside_manifest = tmp_path.parent / f"{tmp_path.name}-manifest.json"
    outside_manifest.write_text("{}", encoding="utf-8")
    manifest.symlink_to(outside_manifest)

    with pytest.raises(PathSafetyError, match="symlink"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").is_file()
    assert not (repo / "docs/plans/a.md").exists()


def test_cleanup_rejects_db_path_outside_repo_agent_practice_docs(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    bad_paths = [
        Path("../outside.db"),
        Path("index.db"),
        tmp_path.parent / f"{tmp_path.name}-outside.db",
    ]

    for bad_path in bad_paths:
        with pytest.raises(PathSafetyError):
            build_cleanup_plan(repo, db_path=bad_path)


@pytest.mark.parametrize("destination_body", ["# A\n", "# Existing\n"])
def test_destination_collision_always_blocks_apply(
    tmp_path: Path,
    destination_body: str,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n",
            "docs/plans/a.md": destination_body,
        },
    )
    plan = build_cleanup_plan(repo)

    assert any("destination exists: docs/plans/a.md" in reason for reason in plan.blocking_reasons)
    with pytest.raises(CleanupApplyError, match="blocking"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").read_text(encoding="utf-8") == "# A\n"
    assert (repo / "docs/plans/a.md").read_text(encoding="utf-8") == destination_body


def test_apply_rewrites_relative_references_from_sibling_directories(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n",
            "docs/topics/ref.md": "See [A](../superpowers/plans/a.md).\n",
        },
    )
    plan = build_cleanup_plan(repo)

    result = apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert result.applied is True
    assert not (repo / "docs/superpowers/plans/a.md").exists()
    assert (repo / "docs/plans/a.md").read_text(encoding="utf-8") == "# A\n"
    assert (repo / "docs/topics/ref.md").read_text(encoding="utf-8") == (
        "See [A](../plans/a.md).\n"
    )
    assert [(item.path, item.replacements) for item in result.references_updated] == [
        ("docs/topics/ref.md", 1)
    ]


def test_apply_accepts_persisted_reviewed_plan_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = build_cleanup_plan(repo)
    plan_file = tmp_path / "cleanup-plan.json"
    plan_file.write_text(plan.model_dump_json(), encoding="utf-8")

    result = apply_cleanup_plan(
        repo, CleanupReview(plan_file=plan_file, plan_id=plan.plan_id, confirm=True)
    )

    assert result.applied is True
    assert (repo / "docs/plans/a.md").is_file()


def test_apply_reports_a_plan_file_that_is_not_json(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan_file = tmp_path / "cleanup-plan.json"
    plan_file.write_text("{not json", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        apply_cleanup_plan(repo, CleanupReview(plan_file=plan_file, plan_id="x", confirm=True))


def test_plan_id_changes_when_queued_lifecycle_candidate_status_changes(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/lifecycle.md": (
                "# Lifecycle\n\n## Agent Index\n- **Kind:** plan\n- **Status:** implemented\n"
            ),
        },
    )
    implemented_plan = build_cleanup_plan(repo)

    (repo / "docs/superpowers/plans/lifecycle.md").write_text(
        "# Lifecycle\n\n## Agent Index\n- **Kind:** plan\n- **Status:** retired\n",
        encoding="utf-8",
    )
    retired_plan = build_cleanup_plan(repo)

    assert implemented_plan.queued_doc_retirements[0].reason == "implemented lifecycle candidate"
    assert retired_plan.queued_doc_retirements[0].reason == "retired lifecycle candidate"
    assert retired_plan.plan_id != implemented_plan.plan_id


def test_strict_check_failure_rolls_back_files_and_reindexes_db(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n\nSee [Topic](../../topic.md).\n",
            "docs/topic.md": "# Topic\n",
            "docs/ref.md": "See [A](superpowers/plans/a.md).\n",
        },
    )
    plan = build_cleanup_plan(repo)

    with pytest.raises(CleanupApplyError, match="strict check failed"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").read_text(encoding="utf-8") == (
        "# A\n\nSee [Topic](../../topic.md).\n"
    )
    assert not (repo / "docs/plans/a.md").exists()
    assert (repo / "docs/ref.md").read_text(encoding="utf-8") == (
        "See [A](superpowers/plans/a.md).\n"
    )
    assert "docs/superpowers/plans/a.md" in _indexed_paths(repo)
    assert "docs/plans/a.md" not in _indexed_paths(repo)


def test_forced_strict_check_failure_rolls_back_reference_rewrites_and_moves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n",
            "docs/topics/ref.md": "See [A](../superpowers/plans/a.md).\n",
        },
    )
    plan = build_cleanup_plan(repo)

    def fail_post_apply_checks(repo_root: Path, db_path: Path) -> object:
        raise CleanupApplyError("forced strict check failure")

    monkeypatch.setattr(
        "agent_practice_docs.workflows.maintenance.cleanup._run_post_apply_checks",
        fail_post_apply_checks,
    )

    with pytest.raises(CleanupApplyError, match="forced strict check failure"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/superpowers/plans/a.md").read_text(encoding="utf-8") == "# A\n"
    assert not (repo / "docs/plans/a.md").exists()
    assert (repo / "docs/topics/ref.md").read_text(encoding="utf-8") == (
        "See [A](../superpowers/plans/a.md).\n"
    )
    manifest = load_json_object(repo / cleanup_manifest_relpath(plan.plan_id))
    assert manifest["phase"] == "rolled_back"
    assert manifest["rollback_result"] == "completed"


def test_failure_between_reference_rewrites_restores_the_files_already_written(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = "See [A](superpowers/plans/a.md).\n"
    repo = _repo(
        tmp_path,
        {"docs/superpowers/plans/a.md": "# A\n", "docs/one.md": link, "docs/two.md": link},
    )
    plan = build_cleanup_plan(repo)
    calls: list[bytes] = []

    def fail_second_rewrite(original: bytes, edits: object) -> bytes:
        calls.append(original)
        if len(calls) > 1:
            raise OSError("disk full")
        return b"rewritten\n"

    monkeypatch.setattr(
        "agent_practice_docs.workflows.maintenance.cleanup_transaction.apply_edits",
        fail_second_rewrite,
    )

    with pytest.raises(CleanupApplyError, match="disk full"):
        apply_cleanup_plan(repo, CleanupReview(plan=plan, plan_id=plan.plan_id, confirm=True))

    assert (repo / "docs/one.md").read_text(encoding="utf-8") == link
    assert (repo / "docs/two.md").read_text(encoding="utf-8") == link
