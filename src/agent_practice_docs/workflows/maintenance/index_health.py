from __future__ import annotations

# pyright: reportPrivateUsage=false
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
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.index.store.db_baseline import DbBaseline, read_db_baseline
from agent_practice_docs.workflows.documents.refactor_refs import scan_references
from agent_practice_docs.workflows.maintenance.doc_health import (
    abandonment_context,
    doc_health_findings,
    load_docs,
)
from agent_practice_docs.workflows.maintenance.health_models import (
    IndexHealthBaseline as IndexHealthBaseline,
)
from agent_practice_docs.workflows.maintenance.health_models import (
    IndexHealthFinding as IndexHealthFinding,
)
from agent_practice_docs.workflows.maintenance.health_models import (
    IndexHealthReport as IndexHealthReport,
)
from agent_practice_docs.workflows.maintenance.health_models import unsafe_source_finding

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config


_BROAD_REFERENCE_INCLUDE = ["*.md", "docs/**/*.md"]
_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}(\s|$)")


@dataclass(frozen=True)
class _DiscoveryResult:
    paths: tuple[str, ...]
    findings: tuple[IndexHealthFinding, ...] = ()


def _append_baseline_findings(
    repo_root: Path,
    baseline: DbBaseline,
    discovered_set: set[str],
    findings: list[IndexHealthFinding],
    action_targets: set[str],
) -> dict[str, int]:
    if not baseline.available:
        return {}
    db_paths = set(baseline.doc_paths)
    db_only_paths = db_paths - discovered_set
    missing_paths = {path for path in db_only_paths if not _repo_entry_exists(repo_root, path)}
    hidden_paths = db_only_paths - missing_paths
    action_targets.update(missing_paths)
    findings.extend(
        IndexHealthFinding(
            type="missing_from_files",
            path=path,
            detail="indexed in DB baseline but absent from discovered files",
            severity="warning",
        )
        for path in sorted(missing_paths)
    )
    findings.extend(
        IndexHealthFinding(
            type="config_hidden_indexed",
            path=path,
            detail="indexed in DB baseline but hidden by current discovery configuration",
            severity="advisory",
        )
        for path in sorted(hidden_paths)
    )
    findings.extend(
        IndexHealthFinding(
            type="new_unindexed",
            path=path,
            detail="discovered on disk but absent from DB baseline",
            severity="advisory",
        )
        for path in sorted(discovered_set - db_paths)
    )
    return {
        "missing_from_files": len(missing_paths),
        "config_hidden_indexed": len(hidden_paths),
        "new_unindexed": len(discovered_set - db_paths),
    }


def _append_misplaced_findings(
    discovered: tuple[str, ...],
    findings: list[IndexHealthFinding],
    action_targets: set[str],
) -> None:
    for path in discovered:
        proposed_path = _misplaced_superpowers_proposal(path)
        if proposed_path is None:
            continue
        action_targets.add(path)
        findings.append(
            IndexHealthFinding(
                type="misplaced_superpowers_doc",
                path=path,
                detail=f"move to {proposed_path}",
                proposed_path=proposed_path,
                recommended_tool="agent_practice_docs_cleanup",
                requires_confirmation=True,
            )
        )


def build_index_health(repo: Path, config: Config, db_path: Path) -> IndexHealthReport:
    repo_root = repo.resolve()
    baseline = read_db_baseline(db_path)
    db_baseline = IndexHealthBaseline.from_db_baseline(baseline)
    discovery = _safe_discover_docs(
        repo_root,
        config,
        roots=config.roots,
        include=config.include,
        include_untracked=config.index_untracked,
    )
    discovered = discovery.paths
    findings: list[IndexHealthFinding] = list(discovery.findings)
    counts = _empty_counts()
    action_targets: set[str] = set()

    counts.update(
        _append_baseline_findings(repo_root, baseline, set(discovered), findings, action_targets)
    )
    docs, load_findings = load_docs(repo_root, discovered, config)
    findings.extend(load_findings)
    ab = abandonment_context(repo_root, config)
    _append_misplaced_findings(discovered, findings, action_targets)
    health = doc_health_findings(repo_root, docs, config, ab)
    findings.extend(health)
    action_targets.update(f.path for f in health if f.type == "lifecycle_candidate")

    reference_discovery = _safe_discover_docs(
        repo_root,
        config,
        roots=["."],
        include=_BROAD_REFERENCE_INCLUDE,
        include_untracked=True,
    )
    findings.extend(reference_discovery.findings)
    findings.extend(
        _inbound_reference_findings(repo_root, reference_discovery.paths, action_targets)
    )
    findings = _dedupe_findings(findings)

    counts["misplaced"] = _count_type(findings, "misplaced_superpowers_doc")
    counts["lifecycle_candidates"] = _count_type(findings, "lifecycle_candidate")
    counts["stale_report_only"] = _count_type(findings, "stale_report_only")
    counts["inbound_references"] = _count_type(findings, "inbound_reference")
    counts["legacy_unverified"] = _count_type(findings, "legacy_unverified")
    counts["unsafe_markdown_sources"] = _count_type(findings, "unsafe_markdown_source")
    counts["blocked"] = sum(1 for finding in findings if finding.blocking_reasons)
    counts["field_conflicts"] = _count_type(findings, "field_conflict")
    counts["abandonment_candidates"] = _count_type(findings, "abandonment_candidate")

    return IndexHealthReport(
        ok=True,
        repo=str(repo_root),
        db_baseline=db_baseline,
        counts=counts,
        findings=tuple(sorted(findings, key=_finding_sort_key)),
    )


def _empty_counts() -> dict[str, int]:
    return {
        "missing_from_files": 0,
        "new_unindexed": 0,
        "config_hidden_indexed": 0,
        "misplaced": 0,
        "lifecycle_candidates": 0,
        "stale_report_only": 0,
        "inbound_references": 0,
        "legacy_unverified": 0,
        "unsafe_markdown_sources": 0,
        "blocked": 0,
        "field_conflicts": 0,
        "abandonment_candidates": 0,
    }


def _safe_discover_docs(
    repo_root: Path,
    config: Config,
    *,
    roots: list[str],
    include: list[str] | None,
    include_untracked: bool = False,
) -> _DiscoveryResult:
    include_patterns = normalize_patterns(
        include if include is not None else ["**/*.md"], "include"
    )
    if not include_patterns:
        return _DiscoveryResult(paths=())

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
    return _DiscoveryResult(paths=tuple(sorted(paths)), findings=tuple(findings))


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


def _repo_entry_exists(repo_root: Path, rel_path: str) -> bool:
    try:
        rel = validate_repo_relative_path(rel_path)
    except PathSafetyError:
        return False
    path = repo_root / rel
    return path.exists() or path.is_symlink()


def _misplaced_superpowers_proposal(path: str) -> str | None:
    prefix = "docs/superpowers/"
    if not path.startswith(prefix):
        return None
    suffix = path.removeprefix(prefix)
    while suffix.startswith("superpowers/"):
        suffix = suffix.removeprefix("superpowers/")
    return f"docs/{suffix}" if suffix else None


def _inbound_reference_findings(
    repo_root: Path, paths: tuple[str, ...], action_targets: set[str]
) -> list[IndexHealthFinding]:
    if not action_targets:
        return []
    findings: list[IndexHealthFinding] = []
    seen: set[tuple[str, str, str]] = set()
    for source_path in paths:
        try:
            occurrences = scan_references(repo_root, source_path)
        except PathSafetyError as exc:
            findings.append(unsafe_source_finding(source_path, exc))
            continue
        for occurrence in occurrences:
            target = occurrence.resolved_repo_path
            if target is None or target not in action_targets or source_path == target:
                continue
            key = (target, source_path, occurrence.raw_target)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                IndexHealthFinding(
                    type="inbound_reference",
                    path=target,
                    detail=f"referenced by {source_path}",
                    severity="warning",
                    source_path=source_path,
                    raw_target=occurrence.raw_target,
                    blocking_reasons=("inbound_reference",),
                )
            )
    return findings


def _dedupe_findings(findings: list[IndexHealthFinding]) -> list[IndexHealthFinding]:
    deduped: list[IndexHealthFinding] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for finding in findings:
        key = (
            finding.type,
            finding.path,
            finding.detail,
            finding.source_path or "",
            finding.raw_target or "",
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(finding)
    return deduped


def _count_type(findings: list[IndexHealthFinding], finding_type: str) -> int:
    return sum(1 for finding in findings if finding.type == finding_type)


def _finding_sort_key(finding: IndexHealthFinding) -> tuple[str, str, str, str]:
    return (
        finding.type,
        finding.path,
        finding.source_path or "",
        finding.raw_target or "",
    )
