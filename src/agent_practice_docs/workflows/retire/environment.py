from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
)
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.index.store.db_baseline import DbBaseline
from agent_practice_docs.workflows.documents.checks import has_blocking, list_issues
from agent_practice_docs.workflows.maintenance.index_health import build_index_health
from agent_practice_docs.workflows.maintenance.plan_identity import current_git_head
from agent_practice_docs.workflows.retire.models import (
    IndexHealthSnapshot,
    StrictCheckFailed,
    WorktreeState,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


def default_index_health(repo_root: Path, config: Config, db_path: Path) -> IndexHealthSnapshot:
    report = build_index_health(repo_root, config, db_path)
    missing = tuple(
        sorted(finding.path for finding in report.findings if finding.type == "missing_from_files")
    )
    baseline = DbBaseline(
        available=report.db_baseline.available,
        db_path=report.db_baseline.db_path,
        db_identity=report.db_baseline.db_identity,
        doc_paths=missing,
        reason=report.db_baseline.reason,
    )
    return IndexHealthSnapshot(
        db_baseline=baseline,
        missing_db_only_docs=missing,
        checked_before_rebuild=True,
    )


def default_worktree_state(repo_root: Path) -> WorktreeState:
    try:
        git_dir = _git_stdout(repo_root, "rev-parse", "--git-dir")
        git_common = _git_stdout(repo_root, "rev-parse", "--git-common-dir")
        superproject = _git_stdout(
            repo_root,
            "rev-parse",
            "--show-superproject-working-tree",
            check=False,
        )
        status = _git_stdout(repo_root, "status", "--porcelain")
    except subprocess.CalledProcessError as exc:
        return WorktreeState(
            clean=False,
            isolated=False,
            detail=f"git state unavailable: {exc}",
        )
    isolated = (repo_root / git_dir).resolve() != (
        repo_root / git_common
    ).resolve() and not superproject
    clean = status.strip() == ""
    return WorktreeState(
        clean=clean,
        isolated=isolated,
        detail=f"clean={clean} isolated={isolated}",
    )


@dataclass(frozen=True)
class RetireHooks:
    """The repository probes and post-apply steps a retirement depends on; tests replace them."""

    config_loader: Callable[[Path], Config] = load_config
    index_health_fn: Callable[[Path, Config, Path], IndexHealthSnapshot] = default_index_health
    reindex_fn: Callable[[Path, Path], None] | None = None
    strict_check_fn: Callable[[Path], None] | None = None
    worktree_state_fn: Callable[[Path], WorktreeState] = default_worktree_state
    git_head_fn: Callable[[Path], str] = current_git_head


def run_reindex(repo_root: Path, db_path: Path, hooks: RetireHooks) -> None:
    if hooks.reindex_fn is not None:
        hooks.reindex_fn(repo_root, db_path)
        return
    config = _post_apply_config(hooks.config_loader(repo_root))
    index = build_index(repo_root, config, db_path, BuildOptions(semantic=False))
    _close_backend(index.backend)


def run_strict_check(repo_root: Path, db_path: Path, hooks: RetireHooks) -> None:
    if hooks.strict_check_fn is not None:
        hooks.strict_check_fn(repo_root)
        return
    config = _post_apply_config(hooks.config_loader(repo_root))
    index = build_index(repo_root, config, db_path, BuildOptions(semantic=False))
    try:
        issues = list_issues(index)
        if has_blocking(issues):
            details = ", ".join(f"{issue.type}:{issue.path}" for issue in issues)
            raise StrictCheckFailed(f"strict check failed: {details}")
    finally:
        _close_backend(index.backend)


def _post_apply_config(config: Config) -> Config:
    return config.model_copy(update={"mode": "filesystem"})


def dirty_write_set(repo_root: Path, write_set_paths: Sequence[str]) -> tuple[str, ...]:
    if not write_set_paths:
        return ()
    result = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain", "--", *write_set_paths],
        check=True,
        capture_output=True,
        text=True,
    )
    return tuple(line for line in result.stdout.splitlines() if line.strip())


def normalize_db_path(repo_root: Path, db_path: Path | None) -> Path:
    root = repo_root.resolve()
    candidate = db_path if db_path is not None else root / ".agent-practice-docs" / "index.db"
    path = Path(candidate)
    if path.is_absolute():
        try:
            rel_path = path.resolve().relative_to(root).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"db_path escapes repo root: {path}") from exc
    else:
        rel_path = validate_repo_relative_path(path)
    return validate_destination_path(root, rel_path)


def _git_stdout(repo_root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=check,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _close_backend(backend: object) -> None:
    connection = getattr(backend, "con", None)
    close = getattr(connection, "close", None)
    if callable(close):
        close()
