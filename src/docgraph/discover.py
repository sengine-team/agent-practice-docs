from __future__ import annotations

import subprocess
from pathlib import Path

DEFAULT_EXCLUDES = {".git", ".venv", "node_modules", ".worktrees"}


def _excluded(rel: Path, extra: set[str]) -> bool:
    for part in rel.parts:
        if part in DEFAULT_EXCLUDES or part in extra:
            return True
        if part.startswith(".") and part not in {".", ".."}:
            return True  # dot-directories are noise
    return False


def _under_roots(rel: Path, roots: list[str]) -> bool:
    return any(rel == Path(r) or Path(r) in rel.parents for r in roots)


def discover_docs(
    repo_root: Path,
    roots: list[str],
    mode: str = "git",
    include_untracked: bool = False,
    extra_excludes: list[str] | None = None,
) -> list[Path]:
    extra = set(extra_excludes or [])
    if mode == "git":
        candidates = _git_listed(repo_root, include_untracked)
    else:
        candidates = [
            p.relative_to(repo_root)
            for p in repo_root.rglob("*.md")
            if p.is_file()
        ]
    out = [
        rel
        for rel in candidates
        if rel.suffix == ".md"
        and _under_roots(rel, roots)
        and not _excluded(rel, extra)
    ]
    return sorted(out)


def _git_listed(repo_root: Path, include_untracked: bool) -> list[Path]:
    args = ["git", "-C", str(repo_root), "ls-files", "*.md"]
    if include_untracked:
        args += ["--others", "--exclude-standard"]
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return [Path(line) for line in result.stdout.splitlines() if line]
