from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.index.store.db_baseline import DbBaseline
from agent_practice_docs.workflows.maintenance.plan_identity import (
    PlanInputs,
    compute_config_fingerprint,
    compute_plan_id,
    fingerprint_write_set,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject


@dataclass(frozen=True)
class PlanInputSet:
    repo_root: Path
    git_head: str
    config: Config | JsonObject
    db_baseline: DbBaseline | None
    candidate_filters: JsonObject
    operations: tuple[JsonObject, ...]
    destinations: tuple[str, ...]
    write_set_paths: tuple[str | Path, ...]


def _baseline(identity: str) -> DbBaseline:
    return DbBaseline(
        available=True,
        db_path=".agent-practice-docs/index.db",
        db_identity=identity,
        doc_paths=("docs/a.md",),
        reason=None,
    )


def _plan_inputs(repo_root: Path) -> PlanInputSet:
    return PlanInputSet(
        repo_root=repo_root,
        git_head="abc123",
        config=Config(exclude=["docs/_archive/**"]),
        db_baseline=_baseline("sha256:db-a"),
        candidate_filters={"status": ["active"], "kind": ["spec"]},
        operations=({"action": "retire", "path": "docs/a.md"},),
        destinations=("docs/archive/a.md",),
        write_set_paths=("docs/a.md",),
    )


def _compute_plan_id(inputs: PlanInputSet) -> str:
    return compute_plan_id(
        PlanInputs(
            repo_root=inputs.repo_root,
            git_head=inputs.git_head,
            config=inputs.config,
            db_baseline=inputs.db_baseline,
            candidate_filters=inputs.candidate_filters,
            operations=inputs.operations,
            destinations=inputs.destinations,
            write_set_paths=inputs.write_set_paths,
        )
    )


def test_compute_plan_id_is_deterministic(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    inputs = _plan_inputs(tmp_path)

    first = _compute_plan_id(inputs)
    second = _compute_plan_id(inputs)

    assert first == second
    assert len(first) == 64


def test_compute_plan_id_changes_when_identity_inputs_change(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    write_set = tmp_path / "docs" / "a.md"
    write_set.write_text("# A\n", encoding="utf-8")
    base = _plan_inputs(tmp_path)
    original = _compute_plan_id(base)

    variants = [
        replace(base, repo_root=tmp_path / "other"),
        replace(base, git_head="def456"),
        replace(base, config=Config(exclude=["docs/old/**"])),
        replace(base, db_baseline=_baseline("sha256:db-b")),
        replace(base, candidate_filters={"status": ["retired"], "kind": ["spec"]}),
        replace(base, operations=({"action": "move", "path": "docs/a.md"},)),
        replace(base, destinations=("docs/new/a.md",)),
    ]

    for variant in variants:
        assert _compute_plan_id(variant) != original

    write_set.write_text("# A changed\n", encoding="utf-8")
    assert _compute_plan_id(base) != original


def test_compute_config_fingerprint_is_stable_for_equivalent_config_dicts() -> None:
    left = compute_config_fingerprint({"roots": ["."], "exclude": ["docs/_archive/**"]})
    right = compute_config_fingerprint({"exclude": ["docs/_archive/**"], "roots": ["."]})

    assert left == right
    assert left != compute_config_fingerprint({"roots": ["."], "exclude": ["docs/old/**"]})


def test_fingerprint_write_set_rejects_parent_traversal(tmp_path: Path) -> None:
    (tmp_path.parent / "outside.md").write_text("# Outside\n", encoding="utf-8")

    with pytest.raises(PathSafetyError, match=r"\.\."):
        fingerprint_write_set(tmp_path, ["../outside.md"])


def test_compute_plan_id_rejects_absolute_write_set_paths_outside_repo(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-absolute.md"
    outside.write_text("# Outside\n", encoding="utf-8")
    inputs = replace(_plan_inputs(tmp_path), write_set_paths=(outside,))

    with pytest.raises(PathSafetyError, match="escapes repo root"):
        _compute_plan_id(inputs)


def test_fingerprint_write_set_rejects_symlinked_parent_components(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    outside = tmp_path.parent / "outside-write-set"
    outside.mkdir()
    (outside / "secret.md").write_text("# Secret\n", encoding="utf-8")
    (docs / "link").symlink_to(outside, target_is_directory=True)

    with pytest.raises(PathSafetyError, match="symlink"):
        fingerprint_write_set(tmp_path, ["docs/link/secret.md"])


def test_compute_plan_id_rejects_unsafe_destinations(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    outside = tmp_path.parent / f"{tmp_path.name}-outside-destination"
    outside.mkdir()
    (docs / "link").symlink_to(outside, target_is_directory=True)
    unsafe_destinations = (
        "../outside.md",
        str(tmp_path.parent / "absolute-outside.md"),
        "docs/link/secret.md",
    )

    for destination in unsafe_destinations:
        inputs = replace(_plan_inputs(tmp_path), destinations=(destination,))
        with pytest.raises(PathSafetyError):
            _compute_plan_id(inputs)
