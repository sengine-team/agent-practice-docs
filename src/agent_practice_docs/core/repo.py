from __future__ import annotations

import os
from pathlib import Path


class RepoResolutionError(RuntimeError):
    """Raised when a git repository root cannot be found."""


def _normalize_path(value: str | Path, *, cwd: Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path.resolve(strict=False)
    return (cwd / path).resolve(strict=False)


def _git_ancestor(start: Path) -> Path | None:
    current = start
    if current.is_file():
        current = current.parent

    while True:
        if (current / ".git").exists():
            return current
        if current == current.parent:
            return None
        current = current.parent


def resolve_repo(
    explicit: str | Path | None = None,
    *,
    cwd: Path | None = None,
    default: Path | None = None,
) -> Path:
    """Resolve a git repository root from multiple fallbacks.

    Resolution order:
    1. explicit path
    2. AGENT_PRACTICE_DOCS_REPO env var
    3. server default repo
    4. first git ancestor of cwd
    """

    working_dir = cwd or Path(".")

    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(_normalize_path(explicit, cwd=working_dir))

    env_repo = os.getenv("AGENT_PRACTICE_DOCS_REPO")
    if env_repo:
        candidates.append(_normalize_path(env_repo, cwd=working_dir))

    if default is not None:
        candidates.append(_normalize_path(default, cwd=working_dir))

    for candidate in candidates:
        resolved = _git_ancestor(candidate)
        if resolved is not None:
            return resolved

    resolved = _git_ancestor(working_dir)
    if resolved is not None:
        return resolved

    raise RepoResolutionError("could not resolve git repository root")
