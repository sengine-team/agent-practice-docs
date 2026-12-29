"""Find the Markdown files an index health check covers, without following unsafe paths."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import (
    IGNORE_MARKER,
    DocScope,
    classify_doc_candidate,
    git_listed,
)
from agent_practice_docs.core.globs import normalize_patterns
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_source_path,
)
from agent_practice_docs.workflows.maintenance.health_models import unsafe_source_finding

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.workflows.maintenance.health_models import IndexHealthFinding


@dataclass(frozen=True)
class DiscoveryResult:
    paths: tuple[str, ...]
    findings: tuple[IndexHealthFinding, ...] = ()


def safe_discover_docs(
    repo_root: Path,
    config: Config,
    *,
    roots: list[str],
    include: list[str] | None,
    include_untracked: bool = False,
) -> DiscoveryResult:
    include_patterns = normalize_patterns(
        include if include is not None else ["**/*.md"], "include"
    )
    if not include_patterns:
        return DiscoveryResult(paths=())

    exclude_patterns = normalize_patterns(config.exclude or [], "exclude")
    candidates = _safe_candidates(repo_root, config.mode, include_untracked)
    paths: set[str] = set()
    findings: list[IndexHealthFinding] = []
    for rel in candidates:
        rel_posix = rel.as_posix()
        classification = classify_doc_candidate(
            repo_root,
            rel,
            DocScope(roots, include=include_patterns, exclude=exclude_patterns),
            check_ignore_marker=False,
        )
        if not classification.in_scope:
            continue
        try:
            source = validate_source_path(repo_root, rel_posix)
        except PathSafetyError as exc:
            findings.append(unsafe_source_finding(rel_posix, exc))
            continue
        if _safe_has_ignore_marker(source):
            continue
        paths.add(rel_posix)
    return DiscoveryResult(paths=tuple(sorted(paths)), findings=tuple(findings))


def _safe_candidates(repo_root: Path, mode: str, include_untracked: bool) -> list[Path]:
    if mode == "git":
        return git_listed(repo_root, include_untracked)
    root = repo_root.resolve()
    candidates: list[Path] = []
    for path in root.rglob("*"):
        if not (path.is_file() or path.is_symlink()):
            continue
        try:
            candidates.append(path.relative_to(root))
        except ValueError:
            continue
    return candidates


def _safe_has_ignore_marker(path: Path, *, max_nonblank_lines: int = 10) -> bool:
    nonblank_count = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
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


_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}(\s|$)")
