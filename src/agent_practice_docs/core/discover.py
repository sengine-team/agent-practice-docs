from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from agent_practice_docs.core.globs import (
    PATH_SEP,
    has_glob_magic,
    matches_any,
    normalize_patterns,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence, Set

DEFAULT_EXCLUDES = {".git", ".venv", "node_modules", ".worktrees"}

# Live session-continuity handoffs live here and use kind/status values that are
# NOT valid agent-practice-docs frontmatter enums.  Always exclude regardless of user config.
# The archive at docs/_archive/handoff/ is intentionally NOT matched and remains
# indexable (retired handoffs are normal docs once stripped of their active status).
HARD_EXCLUDE_GLOBS: tuple[str, ...] = ("docs/handoff/**",)

IGNORE_MARKER = "<!-- agent-practice-docs: ignore -->"


@dataclass(frozen=True)
class DocScope:
    """Which documents count: the roots to look under and the include/exclude globs."""

    roots: Sequence[str]
    include: Iterable[str] | None = None
    exclude: Iterable[str] | None = None


@dataclass(frozen=True)
class DocCandidateClassification:
    path: Path
    in_scope: bool
    exists: bool
    included: bool
    excluded: bool
    ignored: bool


def is_excluded(rel: Path, extra: Set[str]) -> bool:
    rel_posix = rel.as_posix()
    # Hard built-in: always exclude the live handoff directory, independent of
    # user config.  A repo that sets its own exclude list cannot accidentally
    # drop this rule (user config replaces, not extends, the extra set).
    if matches_any(rel_posix, HARD_EXCLUDE_GLOBS) or matches_any(rel_posix, extra):
        return True
    # A pattern without glob characters also excludes everything beneath that path.
    literals = (p.rstrip(PATH_SEP) for p in extra)
    if any(PurePosixPath(rel_posix).is_relative_to(p) for p in literals if not has_glob_magic(p)):
        return True
    # Dot-directories and dot-files are noise.
    return any(
        part in DEFAULT_EXCLUDES or (part.startswith(".") and part not in {".", ".."})
        for part in rel.parts
    )


def _under_roots(rel: Path, roots: Sequence[str]) -> bool:
    candidate = PurePosixPath(rel.as_posix())
    return any(candidate.is_relative_to(PurePosixPath(root)) for root in roots)


_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}(\s|$)")


def _has_ignore_marker(p: Path, *, max_nonblank_lines: int = 10) -> bool:
    nonblank_count = 0
    with p.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            if _MARKDOWN_HEADING_RE.match(line):
                return False
            if IGNORE_MARKER in line:
                return True
            nonblank_count += 1
            if nonblank_count >= max_nonblank_lines:
                return False
    return False


def _normalized(scope: DocScope) -> DocScope:
    include = scope.include if scope.include is not None else ["**/*.md"]
    return DocScope(
        scope.roots,
        normalize_patterns(include, "include"),
        frozenset(normalize_patterns(scope.exclude or [], "exclude")),
    )


def classify_doc_candidate(
    repo_root: Path, rel: Path, scope: DocScope, *, check_ignore_marker: bool = True
) -> DocCandidateClassification:
    return _classify_normalized(repo_root, rel, _normalized(scope), check_ignore_marker)


def _classify_normalized(
    repo_root: Path,
    rel: Path,
    scope: DocScope,
    check_ignore_marker: bool,
    *,
    stat_out_of_scope: bool = True,
) -> DocCandidateClassification:
    under_roots = _under_roots(rel, scope.roots)
    included = bool(scope.include) and matches_any(rel.as_posix(), scope.include or ())
    excluded = is_excluded(rel, frozenset(scope.exclude or ()))
    eligible = under_roots and included and not excluded
    exists = (repo_root / rel).exists() if (eligible or stat_out_of_scope) else False
    ignored = check_ignore_marker and eligible and exists and _has_ignore_marker(repo_root / rel)
    return DocCandidateClassification(
        path=rel,
        in_scope=eligible and not ignored,
        exists=exists,
        included=included,
        excluded=excluded,
        ignored=ignored,
    )


def discover_docs(
    repo_root: Path, scope: DocScope, mode: str = "git", *, include_untracked: bool = False
) -> list[Path]:
    normalized = _normalized(scope)
    if not normalized.include:
        return []
    candidates = (
        git_listed(repo_root, include_untracked)
        if mode == "git"
        else [p.relative_to(repo_root) for p in repo_root.rglob("*") if p.is_file()]
    )
    out: list[Path] = []
    for rel in candidates:
        c = _classify_normalized(repo_root, rel, normalized, True, stat_out_of_scope=False)
        if c.in_scope and c.exists:
            out.append(rel)
    return sorted(out)


def git_listed(repo_root: Path, include_untracked: bool) -> list[Path]:
    args = ["git", "-C", str(repo_root), "ls-files", "--cached"]
    if include_untracked:
        args += ["--others", "--exclude-standard"]
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return [Path(line) for line in result.stdout.splitlines() if line]
