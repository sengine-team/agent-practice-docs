"""Find the repository, index file and baseline an MCP call names."""

from __future__ import annotations

from pathlib import Path

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.path_safety import (
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_repo_relative_path,
)
from agent_practice_docs.core.repo import RepoResolutionError, resolve_repo, resolve_workspace


def index_db_path(repo: Path) -> Path:
    return repo / ".agent-practice-docs" / "index.db"


def default_db_path(repo: Path) -> Path:
    db = index_db_path(repo)
    ensure_agent_practice_docs_dir(repo)
    return db


def repo_parts(
    repo: str | Path | None,
    *,
    default: Path | None,
    sidecar: Path | None = None,
    create_db_parent: bool = True,
) -> tuple[Path, Config, Path]:
    resolved_repo = resolve_workspace(
        repo, sidecar=sidecar, default=default, require_git=True
    ).docs_root
    cfg = load_config(resolved_repo)
    db = default_db_path(resolved_repo) if create_db_parent else index_db_path(resolved_repo)
    return resolved_repo, cfg, db


def memory_repo_path(repo: str | None, *, default: Path, sidecar: Path | None = None) -> Path:
    """Resolve a Git root when present while allowing user-only memory off-repository."""
    if repo is None:
        try:
            return resolve_workspace(
                None, sidecar=sidecar, default=default, require_git=True
            ).docs_root
        except RepoResolutionError:
            return default.resolve(strict=False)
    candidate = Path(repo).resolve(strict=False)
    try:
        return resolve_repo(candidate, sidecar=sidecar, cwd=Path("/"))
    except RepoResolutionError:
        return candidate


def baseline_path(repo: Path, baseline: str | Path) -> Path:
    rel = validate_repo_relative_path(baseline)
    if rel == ".agent-practice-docs" or not rel.startswith(".agent-practice-docs/"):
        raise ValueError(
            "baseline updates must use a repo-relative path under .agent-practice-docs/"
        )
    return validate_destination_path(repo, rel)
