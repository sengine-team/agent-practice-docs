from __future__ import annotations

# pyright: reportPrivateUsage=false
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Literal, cast

from agent_practice_docs.core.discover import (
    IGNORE_MARKER,
    DocScope,
    classify_doc_candidate,
    git_listed,
)
from agent_practice_docs.core.globs import normalize_patterns
from agent_practice_docs.core.parse import ParsedDoc, parse_markdown
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.index.conflicts import detect_field_conflicts
from agent_practice_docs.index.infer import git_mtime, infer_attrs
from agent_practice_docs.index.store.db_baseline import DbBaseline, read_db_baseline
from agent_practice_docs.workflows.documents.refactor_refs import scan_references
from agent_practice_docs.workflows.maintenance.abandonment import (
    compute_abandonment,
    is_shallow,
    repo_age_days,
    subject_commits_since,
    subject_pathspec,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.issues import IssueSeverity
    from agent_practice_docs.core.model import FieldConflict
    from agent_practice_docs.core.type_defs import AgentAttrs, JsonObject

MissingDetection = Literal["available", "unavailable"]

_DEAD_STATUSES = {"retired", "superseded", "abandoned"}
_LIFECYCLE_CANDIDATE_STATUSES = {"implemented", *_DEAD_STATUSES}
_LIVE_STATUSES = {"active", "draft", "partial", "built", "implemented", "stale"}
_STATUS_VALUES = _LIVE_STATUSES | _DEAD_STATUSES
_METADATA_KEYS = {"kind", "status", "level", "last_verified"}
_BROAD_REFERENCE_INCLUDE = ["*.md", "docs/**/*.md"]
_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}(\s|$)")


@dataclass(frozen=True)
class IndexHealthBaseline:
    available: bool
    db_path: str
    db_identity: str | None
    indexed_count: int
    missing_detection: MissingDetection
    reason: str | None = None

    @classmethod
    def from_db_baseline(cls, baseline: DbBaseline) -> IndexHealthBaseline:
        return cls(
            available=baseline.available,
            db_path=baseline.db_path,
            db_identity=baseline.db_identity,
            indexed_count=len(baseline.doc_paths) if baseline.available else 0,
            missing_detection="available" if baseline.available else "unavailable",
            reason=baseline.reason,
        )

    def to_json(self) -> JsonObject:
        return cast(
            "JsonObject",
            {
                "available": self.available,
                "db_path": self.db_path,
                "db_identity": self.db_identity,
                "indexed_count": self.indexed_count,
                "missing_detection": self.missing_detection,
                "reason": self.reason,
            },
        )


@dataclass(frozen=True)
class IndexHealthFinding:
    type: str
    path: str
    detail: str
    severity: IssueSeverity = "advisory"
    proposed_path: str | None = None
    recommended_tool: str | None = None
    recommended_skill: str | None = None
    requires_confirmation: bool = False
    blocking_reasons: tuple[str, ...] = ()
    source_path: str | None = None
    raw_target: str | None = None
    status: str | None = None
    stale_since: str | None = None

    def to_json(self) -> JsonObject:
        data: JsonObject = {
            "type": self.type,
            "path": self.path,
            "detail": self.detail,
            "severity": self.severity,
            "requires_confirmation": self.requires_confirmation,
            "blocking_reasons": list(self.blocking_reasons),
        }
        if self.proposed_path is not None:
            data["proposed_path"] = self.proposed_path
        if self.recommended_tool is not None:
            data["recommended_tool"] = self.recommended_tool
        if self.recommended_skill is not None:
            data["recommended_skill"] = self.recommended_skill
        if self.source_path is not None:
            data["source_path"] = self.source_path
        if self.raw_target is not None:
            data["raw_target"] = self.raw_target
        if self.status is not None:
            data["status"] = self.status
        if self.stale_since is not None:
            data["stale_since"] = self.stale_since
        return data


@dataclass(frozen=True)
class IndexHealthReport:
    ok: bool
    repo: str
    db_baseline: IndexHealthBaseline
    counts: dict[str, int]
    findings: tuple[IndexHealthFinding, ...] = field(default_factory=tuple)

    def to_json(self) -> JsonObject:
        return cast(
            "JsonObject",
            {
                "ok": self.ok,
                "repo": self.repo,
                "db_baseline": self.db_baseline.to_json(),
                "counts": dict(self.counts),
                "findings": [finding.to_json() for finding in self.findings],
            },
        )


@dataclass(frozen=True)
class _DocHealth:
    path: str
    parsed: ParsedDoc
    status: str | None
    provenance: Literal["declared", "inferred"]
    last_verified: date | None
    stale_since: date | None
    kind: str | None = None
    field_conflicts: tuple[FieldConflict, ...] = ()


@dataclass(frozen=True)
class _DiscoveryResult:
    paths: tuple[str, ...]
    findings: tuple[IndexHealthFinding, ...] = ()


@dataclass(frozen=True)
class _AbandonmentContext:
    enabled: bool
    velocity: float
    pathspec: list[str]


def _abandonment_context(repo_root: Path, config: Config) -> _AbandonmentContext:
    ab_cfg = config.workflow.abandonment
    ab_enabled = config.workflow.enabled and ab_cfg.enabled and not is_shallow(repo_root)
    ab_pathspec = list(ab_cfg.subject_paths) or subject_pathspec(config.roots)
    if not ab_enabled:
        return _AbandonmentContext(enabled=False, velocity=0.0, pathspec=ab_pathspec)
    today = date.today()
    window_start = today - timedelta(days=ab_cfg.velocity_window_days)
    age = repo_age_days(repo_root, today)
    window_commits = subject_commits_since(repo_root, window_start, ab_pathspec)
    divisor = (
        min(ab_cfg.velocity_window_days, age) if age and age > 0 else ab_cfg.velocity_window_days
    )
    return _AbandonmentContext(
        enabled=True,
        velocity=window_commits / max(divisor, 1),
        pathspec=ab_pathspec,
    )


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


def _abandonment_finding(
    repo_root: Path,
    path: str,
    doc: _DocHealth,
    config: Config,
    ab: _AbandonmentContext,
) -> IndexHealthFinding | None:
    if (
        not ab.enabled
        or (doc.kind or "").lower() not in ("spec", "plan")
        or doc.status is None
        or doc.status in _LIFECYCLE_CANDIDATE_STATUSES
    ):
        return None
    anchor = doc.last_verified if doc.last_verified is not None else git_mtime(repo_root, path)
    if anchor is None:
        return None
    ab_cfg = config.workflow.abandonment
    churn = subject_commits_since(repo_root, anchor, ab.pathspec)
    metric = compute_abandonment(
        doc_anchor=anchor,
        age_days=(date.today() - anchor).days,
        subject_churn=churn,
        subject_velocity=ab.velocity,
        cfg=ab_cfg,
        freshness_days=config.freshness_days,
    )
    if not metric.candidate:
        return None
    return IndexHealthFinding(
        type="abandonment_candidate",
        path=path,
        detail=(
            f"subject_churn={metric.subject_churn} (floor {ab_cfg.commit_floor}); "
            f"age={metric.age_days}d > X={metric.x_days}d at {metric.velocity:.2f}/day"
        ),
        severity="advisory",
        recommended_skill="doc-retirer",
        status=doc.status,
    )


def _append_doc_health_findings(
    repo_root: Path,
    docs: dict[str, _DocHealth],
    config: Config,
    ab: _AbandonmentContext,
    findings: list[IndexHealthFinding],
    action_targets: set[str],
) -> None:
    for path, doc in docs.items():
        candidate_status = _lifecycle_candidate_status(doc, config)
        if candidate_status is not None:
            action_targets.add(path)
            detail = f"{candidate_status} lifecycle candidate"
            if any(c.field == "status" for c in doc.field_conflicts):
                detail += " (status conflict — reconcile before acting)"
            findings.append(
                IndexHealthFinding(
                    type="lifecycle_candidate",
                    path=path,
                    detail=detail,
                    recommended_tool="agent_practice_docs_doc_retirer_plan",
                    requires_confirmation=True,
                    status=candidate_status,
                )
            )
        if doc.stale_since is not None:
            findings.append(
                IndexHealthFinding(
                    type="stale_report_only",
                    path=path,
                    detail=f"stale_since={doc.stale_since.isoformat()}",
                    severity="advisory",
                    status=doc.status,
                    stale_since=doc.stale_since.isoformat(),
                )
            )
        if _is_legacy_unverified(doc, config):
            findings.append(
                IndexHealthFinding(
                    type="legacy_unverified",
                    path=path,
                    detail="inferred-live status: verify and declare status",
                    severity="advisory",
                    status=doc.status,
                )
            )
        findings.extend(
            IndexHealthFinding(
                type="field_conflict",
                path=path,
                detail=(
                    f"{conflict.field}: agent_index={conflict.agent_index!r} "
                    f"vs frontmatter={conflict.frontmatter!r}"
                ),
                severity="advisory",
                recommended_skill="status-reconciler",
            )
            for conflict in doc.field_conflicts
        )
        ab_finding = _abandonment_finding(repo_root, path, doc, config, ab)
        if ab_finding is not None:
            findings.append(ab_finding)


def build_index_health(repo: Path, config: Config, db_path: Path) -> IndexHealthReport:
    repo_root = repo.resolve()
    baseline = read_db_baseline(db_path)
    db_baseline = IndexHealthBaseline.from_db_baseline(baseline)
    discovery = _safe_discover_docs(
        repo_root,
        roots=config.roots,
        mode=config.mode,
        include=config.include,
        exclude=config.exclude,
        include_untracked=config.index_untracked,
    )
    discovered = discovery.paths
    findings: list[IndexHealthFinding] = list(discovery.findings)
    counts = _empty_counts()
    action_targets: set[str] = set()

    counts.update(
        _append_baseline_findings(repo_root, baseline, set(discovered), findings, action_targets)
    )
    docs, load_findings = _load_docs(repo_root, discovered, config)
    findings.extend(load_findings)
    ab = _abandonment_context(repo_root, config)
    _append_misplaced_findings(discovered, findings, action_targets)
    _append_doc_health_findings(repo_root, docs, config, ab, findings, action_targets)

    reference_discovery = _safe_discover_docs(
        repo_root,
        roots=["."],
        mode=config.mode,
        include=_BROAD_REFERENCE_INCLUDE,
        include_untracked=True,
        exclude=config.exclude,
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
    *,
    roots: list[str],
    mode: str,
    include: list[str] | None,
    exclude: list[str] | None,
    include_untracked: bool = False,
) -> _DiscoveryResult:
    include_patterns = normalize_patterns(
        include if include is not None else ["**/*.md"], "include"
    )
    if not include_patterns:
        return _DiscoveryResult(paths=())

    exclude_patterns = normalize_patterns(exclude or [], "exclude")
    candidates = _safe_candidates(repo_root, mode, include_untracked)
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
            findings.append(_unsafe_source_finding(rel_posix, exc))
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


def _load_docs(
    repo_root: Path, paths: tuple[str, ...], config: Config
) -> tuple[dict[str, _DocHealth], list[IndexHealthFinding]]:
    docs: dict[str, _DocHealth] = {}
    findings: list[IndexHealthFinding] = []
    for path in paths:
        try:
            source = validate_source_path(repo_root, path)
        except PathSafetyError as exc:
            findings.append(_unsafe_source_finding(path, exc))
            continue
        text = source.read_text(encoding="utf-8", errors="replace")
        parsed = parse_markdown(text)
        docs[path] = _doc_health(path, parsed, repo_root, config)
    return docs, findings


def _doc_health(path: str, parsed: ParsedDoc, repo_root: Path, config: Config) -> _DocHealth:
    block = parsed.agent_index if config.convention == "agent-index" else None
    metadata = parsed.metadata
    inferred = infer_attrs(path, config.infer_map)
    provenance: Literal["declared", "inferred"] = (
        "declared" if _has_declared_metadata(block, metadata) else "inferred"
    )
    status = _coerce_status(_first_key("status", block, metadata, inferred))
    last_verified = _last_verified(path, repo_root, block, metadata, inferred)
    stale_since = (
        last_verified
        if last_verified is not None
        and date.today() - last_verified > timedelta(days=config.freshness_days)
        else None
    )
    kind = _first_key("kind", block, metadata, inferred)
    field_conflicts = tuple(detect_field_conflicts(block, metadata))
    return _DocHealth(
        path=path,
        parsed=parsed,
        status=status,
        provenance=provenance,
        last_verified=last_verified,
        stale_since=stale_since,
        kind=kind,
        field_conflicts=field_conflicts,
    )


def _has_declared_metadata(block: AgentAttrs | None, metadata: AgentAttrs | None) -> bool:
    return any(
        source is not None and bool(_METADATA_KEYS & set(source)) for source in (block, metadata)
    )


def _first_key(
    field: str,
    agent_index: AgentAttrs | None,
    metadata: AgentAttrs | None,
    inferred_attrs: AgentAttrs,
) -> str | None:
    if agent_index is not None and field in agent_index:
        return agent_index.get(field)
    if metadata is not None and field in metadata:
        return metadata.get(field)
    return inferred_attrs.get(field)


def _first_declared_key(
    field: str,
    agent_index: AgentAttrs | None,
    metadata: AgentAttrs | None,
) -> str | None:
    if agent_index is not None and field in agent_index:
        return agent_index.get(field)
    if metadata is not None and field in metadata:
        return metadata.get(field)
    return None


def _last_verified(
    path: str,
    repo_root: Path,
    agent_index: AgentAttrs | None,
    metadata: AgentAttrs | None,
    inferred_attrs: AgentAttrs,
) -> date | None:
    raw = _first_key("last_verified", agent_index, metadata, inferred_attrs)
    if raw:
        try:
            return date.fromisoformat(str(raw))
        except ValueError:
            return None
    if _first_declared_key("last_verified", agent_index, metadata) is None:
        return git_mtime(repo_root, path)
    return None


def _lifecycle_candidate_status(doc: _DocHealth, config: Config) -> str | None:
    block = doc.parsed.agent_index if config.convention == "agent-index" else None
    declared: list[str] = []
    for source in (block, doc.parsed.metadata):
        if source is not None and "status" in source:
            coerced = _coerce_status(source.get("status"))
            if coerced is not None:
                declared.append(coerced)
    for candidate in (doc.status, *declared):
        if candidate in _LIFECYCLE_CANDIDATE_STATUSES:
            return candidate
    return None


def _coerce_status(raw: str | None) -> str | None:
    if not raw:
        return None
    for token in re.findall(r"[A-Za-z0-9]+", raw):
        normalized = token.lower()
        if normalized in _STATUS_VALUES:
            return normalized
    return None


def _misplaced_superpowers_proposal(path: str) -> str | None:
    prefix = "docs/superpowers/"
    if not path.startswith(prefix):
        return None
    suffix = path.removeprefix(prefix)
    while suffix.startswith("superpowers/"):
        suffix = suffix.removeprefix("superpowers/")
    return f"docs/{suffix}" if suffix else None


def _is_legacy_unverified(doc: _DocHealth, config: Config) -> bool:
    return (
        config.workflow.enabled
        and config.workflow.legacy_unverified
        and doc.provenance == "inferred"
        and doc.status is not None
        and doc.status not in _DEAD_STATUSES
    )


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
            findings.append(_unsafe_source_finding(source_path, exc))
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


def _unsafe_source_finding(path: str, exc: PathSafetyError) -> IndexHealthFinding:
    return IndexHealthFinding(
        type="unsafe_markdown_source",
        path=path,
        detail=str(exc),
        severity="warning",
        blocking_reasons=("unsafe_markdown_source",),
    )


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
