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
_PATH_SEP = "/"
_NON_GLOB_MARKERS = ("*", "?", "[", "]")


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    cached = _GLOB_CACHE.get(pattern)
    if cached is not None:
        return cached
    try:
        regex = cast(str, glob.translate(pattern, recursive=True))  # type: ignore[attr-defined]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid glob pattern {pattern!r}") from exc
    try:
        compiled: re.Pattern[str] = re.compile(regex)
    except re.error as exc:
        raise ValueError(f"invalid glob pattern {pattern!r}") from exc
    _GLOB_CACHE[pattern] = compiled
    return compiled


def _normalize_pattern(pattern: str) -> str:
    return pattern.replace("\\", _PATH_SEP).strip()


def _has_glob_magic(pattern: str) -> bool:
    return any(ch in pattern for ch in _NON_GLOB_MARKERS)


def _glob_match(path: str, pattern: str) -> bool:
    return bool(_compile_pattern(pattern).fullmatch(path))


def _normalize_patterns(patterns: Iterable[object], label: str) -> list[str]:
    normalized: list[str] = []
    for pattern in patterns:
        if not isinstance(pattern, str):
            raise ValueError(f"invalid glob pattern for {label}: {pattern!r}")
        if not pattern:
            continue
        normalized_pattern = _normalize_pattern(pattern)
        normalized.append(normalized_pattern)
        if _has_glob_magic(normalized_pattern):
            # Pre-compile to surface malformed globs early and keep errors
            # easy-to-interpret for callers.
            _compile_pattern(normalized_pattern)
    return normalized


def _matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(_glob_match(path, pattern) for pattern in patterns)


def _excluded(rel: Path, extra: set[str]) -> bool:
    rel_posix = rel.as_posix()
    rel_path = PurePosixPath(rel_posix)
    if _matches_any(rel_posix, extra):
        return True
    for pattern in extra:
        pattern_posix = pattern.rstrip(_PATH_SEP)
        if not _has_glob_magic(pattern_posix):
            try:
                pattern_path = PurePosixPath(pattern_posix)
            except Exception:
                continue
            if rel_path == pattern_path or rel_path.is_relative_to(pattern_path):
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
    include_patterns = _normalize_patterns(include if include is not None else ["**/*.md"], "include")
    if not include_patterns:
        return []

    extra = set(_normalize_patterns(extra_excludes or [], "exclude"))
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
