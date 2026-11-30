from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence, Set

DEFAULT_EXCLUDES = {".git", ".venv", "node_modules", ".worktrees"}

# Live session-continuity handoffs live here and use kind/status values that are
# NOT valid agent-practice-docs frontmatter enums.  Always exclude regardless of user config.
# The archive at docs/_archive/handoff/ is intentionally NOT matched and remains
# indexable (retired handoffs are normal docs once stripped of their active status).
HARD_EXCLUDE_GLOBS: tuple[str, ...] = ("docs/handoff/**",)

IGNORE_MARKER = "<!-- agent-practice-docs: ignore -->"

_PATH_SEP = "/"
_NON_GLOB_MARKERS = ("*", "?", "[", "]")


@dataclass(frozen=True)
class DocCandidateClassification:
    path: Path
    in_scope: bool
    exists: bool
    included: bool
    excluded: bool
    ignored: bool


def _validate_pattern(pattern: str) -> None:
    i = 0
    while i < len(pattern):
        if pattern[i] == "[":
            j = i + 1
            if j < len(pattern) and pattern[j] in {"!", "^"}:
                j += 1
            if j < len(pattern) and pattern[j] == "]":
                j += 1
            close = pattern.find("]", j)
            if close == -1:
                raise ValueError(f"invalid glob pattern {pattern!r}")
            i = close + 1
            continue
        if pattern[i] == "]":
            raise ValueError(f"invalid glob pattern {pattern!r}")
        i += 1


def _glob_match(path: str, pattern: str) -> bool:
    try:
        path_parts = tuple(part for part in path.split(_PATH_SEP) if part)
        pattern_parts = tuple(part for part in pattern.split(_PATH_SEP) if part)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid glob pattern {pattern!r}") from exc
    return _match_segments(path_parts, pattern_parts)


def _match_segments(path_parts: tuple[str, ...], pattern_parts: tuple[str, ...]) -> bool:
    if not pattern_parts:
        return not path_parts
    head, *tail_list = pattern_parts
    tail = tuple(tail_list)
    if head == "**":
        return _match_segments(path_parts, tail) or (
            bool(path_parts) and _match_segments(path_parts[1:], pattern_parts)
        )
    return (
        bool(path_parts)
        and fnmatch.fnmatchcase(path_parts[0], head)
        and _match_segments(path_parts[1:], tail)
    )


def _normalize_pattern(pattern: str) -> str:
    return pattern.replace("\\", _PATH_SEP).strip()


def _has_glob_magic(pattern: str) -> bool:
    return any(ch in pattern for ch in _NON_GLOB_MARKERS)


def normalize_patterns(patterns: Iterable[object], label: str) -> list[str]:
    normalized: list[str] = []
    for pattern in patterns:
        if not isinstance(pattern, str):
            raise ValueError(f"invalid glob pattern for {label}: {pattern!r}")
        if not pattern:
            continue
        normalized_pattern = _normalize_pattern(pattern)
        _validate_pattern(normalized_pattern)
        normalized.append(normalized_pattern)
    return normalized


def matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(_glob_match(path, pattern) for pattern in patterns)


def _excluded(rel: Path, extra: Set[str]) -> bool:
    rel_posix = rel.as_posix()
    # Hard built-in: always exclude the live handoff directory, independent of
    # user config.  A repo that sets its own exclude list cannot accidentally
    # drop this rule (user config replaces, not extends, the extra set).
    if matches_any(rel_posix, HARD_EXCLUDE_GLOBS):
        return True
    rel_path = PurePosixPath(rel_posix)
    if matches_any(rel_posix, extra):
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


def _under_roots(rel: Path, roots: Sequence[str]) -> bool:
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


def classify_doc_candidate(
    repo_root: Path,
    rel: Path,
    *,
    roots: Sequence[str],
    include: Sequence[str] | None = None,
    exclude: Sequence[str] | None = None,
    check_ignore_marker: bool = True,
) -> DocCandidateClassification:
    include_patterns = normalize_patterns(
        include if include is not None else ["**/*.md"], "include"
    )
    extra = frozenset(normalize_patterns(exclude or [], "exclude"))
    return _classify_doc_candidate_normalized(
        repo_root,
        rel,
        roots=roots,
        include_patterns=include_patterns,
        exclude_patterns=extra,
        check_ignore_marker=check_ignore_marker,
    )


def _classify_doc_candidate_normalized(
    repo_root: Path,
    rel: Path,
    *,
    roots: Sequence[str],
    include_patterns: Sequence[str],
    exclude_patterns: frozenset[str],
    check_ignore_marker: bool,
) -> DocCandidateClassification:
    rel_posix = rel.as_posix()
    exists = (repo_root / rel).exists()
    under_roots = _under_roots(rel, roots)
    included = bool(include_patterns) and matches_any(rel_posix, include_patterns)
    excluded = _excluded(rel, exclude_patterns)
    ignored = False
    if check_ignore_marker and exists and under_roots and included and not excluded:
        ignored = _has_ignore_marker(repo_root / rel)
    return DocCandidateClassification(
        path=rel,
        in_scope=under_roots and included and not excluded and not ignored,
        exists=exists,
        included=included,
        excluded=excluded,
        ignored=ignored,
    )


def discover_docs(
    repo_root: Path,
    roots: Sequence[str],
    mode: str = "git",
    include: Sequence[str] | None = None,
    include_untracked: bool = False,
    exclude: Sequence[str] | None = None,
) -> list[Path]:
    include_patterns = normalize_patterns(
        include if include is not None else ["**/*.md"], "include"
    )
    exclude_patterns = frozenset(normalize_patterns(exclude or [], "exclude"))

    if include_patterns == []:
        return []

    if mode == "git":
        candidates = _git_listed(repo_root, include_untracked)
    else:
        candidates = [p.relative_to(repo_root) for p in repo_root.rglob("*") if p.is_file()]

    out: list[Path] = []
    for rel in candidates:
        classification = _classify_doc_candidate_normalized(
            repo_root,
            rel,
            roots=roots,
            include_patterns=include_patterns,
            exclude_patterns=exclude_patterns,
            check_ignore_marker=True,
        )
        if classification.in_scope and classification.exists:
            out.append(rel)
    return sorted(out)


def _git_listed(repo_root: Path, include_untracked: bool) -> list[Path]:
    args = ["git", "-C", str(repo_root), "ls-files", "--cached"]
    if include_untracked:
        args += ["--others", "--exclude-standard"]
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return [Path(line) for line in result.stdout.splitlines() if line]
