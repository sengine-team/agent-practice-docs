from __future__ import annotations

import glob
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path
from pathlib import PurePosixPath
from typing import cast

DEFAULT_EXCLUDES = {".git", ".venv", "node_modules", ".worktrees"}
IGNORE_MARKER = "<!-- docgraph: ignore -->"

_GLOB_CACHE: dict[str, re.Pattern[str]] = {}


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    cached = _GLOB_CACHE.get(pattern)
    if cached is not None:
        return cached
    regex = cast(str, glob.translate(pattern, recursive=True))  # type: ignore[attr-defined]
    compiled: re.Pattern[str] = re.compile(regex)
    _GLOB_CACHE[pattern] = compiled
    return compiled


def _glob_match(path: str, pattern: str) -> bool:
    return bool(_compile_pattern(pattern).fullmatch(path))


def _matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(_glob_match(path, pattern) for pattern in patterns)


def _excluded(rel: Path, extra: set[str]) -> bool:
    rel_posix = rel.as_posix()
    if _matches_any(rel_posix, extra):
        return True
    for part in rel.parts:
        if part in DEFAULT_EXCLUDES:
            return True
        if part.startswith(".") and part not in {".", ".."}:
            return True  # dot-directories/files are noise
    return False


def _under_roots(rel: Path, roots: list[str]) -> bool:
    candidate = PurePosixPath(rel.as_posix())
    for raw_root in roots:
        root = PurePosixPath(raw_root).as_posix()
        if root == ".":
            return True
        root_path = PurePosixPath(root)
        if candidate == root_path or candidate.is_relative_to(root_path):
            return True
    return False


def _is_markdown_heading(line: str) -> bool:
    return bool(re.match(r"^\s{0,3}#{1,6}(\s|$)", line))


def _has_ignore_marker(p: Path, *, max_nonblank_lines: int = 10) -> bool:
    nonblank_count = 0
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        if _is_markdown_heading(line):
            return False
        if IGNORE_MARKER in line:
            return True
        nonblank_count += 1
        if nonblank_count >= max_nonblank_lines:
            return False
    return False


def discover_docs(
    repo_root: Path,
    roots: list[str],
    mode: str = "git",
    include: list[str] | None = None,
    include_untracked: bool = False,
    extra_excludes: list[str] | None = None,
) -> list[Path]:
    include_patterns = include if include is not None else ["**/*.md"]
    include_patterns = [pattern for pattern in include_patterns if pattern]
    if not include_patterns:
        return []

    extra = set(extra_excludes or [])
    if mode == "git":
        candidates = _git_listed(repo_root, include_untracked)
    else:
        candidates = [p.relative_to(repo_root) for p in repo_root.rglob("*") if p.is_file()]

    out = [
        rel
        for rel in candidates
        if _under_roots(rel, roots)
        and _matches_any(rel.as_posix(), include_patterns)
        and not _excluded(rel, extra)
        and not _has_ignore_marker(repo_root / rel)
    ]
    return sorted(out)


def _git_listed(repo_root: Path, include_untracked: bool) -> list[Path]:
    args = ["git", "-C", str(repo_root), "ls-files", "--cached"]
    if include_untracked:
        args += ["--others", "--exclude-standard"]
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return [Path(line) for line in result.stdout.splitlines() if line]
