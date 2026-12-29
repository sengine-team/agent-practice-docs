"""Read each document's lifecycle metadata and report what it implies."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.core.parse import ParsedDoc, parse_markdown
from agent_practice_docs.core.path_safety import PathSafetyError, validate_source_path
from agent_practice_docs.index.conflicts import detect_field_conflicts
from agent_practice_docs.index.infer import git_mtime, infer_attrs
from agent_practice_docs.workflows.maintenance.abandonment import (
    compute_abandonment,
    is_shallow,
    repo_age_days,
    subject_commits_since,
    subject_pathspec,
)
from agent_practice_docs.workflows.maintenance.health_models import (
    IndexHealthFinding,
    unsafe_source_finding,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.model import FieldConflict
    from agent_practice_docs.core.type_defs import AgentAttrs

_DEAD_STATUSES = {"retired", "superseded", "abandoned"}


_LIFECYCLE_CANDIDATE_STATUSES = {"implemented", *_DEAD_STATUSES}


_LIVE_STATUSES = {"active", "draft", "partial", "built", "implemented", "stale"}


_STATUS_VALUES = _LIVE_STATUSES | _DEAD_STATUSES


_METADATA_KEYS = {"kind", "status", "level", "last_verified"}


@dataclass(frozen=True)
class DocHealth:
    path: str
    parsed: ParsedDoc
    status: str | None
    provenance: Literal["declared", "inferred"]
    last_verified: date | None
    stale_since: date | None
    kind: str | None = None
    field_conflicts: tuple[FieldConflict, ...] = ()


@dataclass(frozen=True)
class AbandonmentContext:
    enabled: bool
    velocity: float
    pathspec: list[str]


def abandonment_context(repo_root: Path, config: Config) -> AbandonmentContext:
    ab_cfg = config.workflow.abandonment
    ab_enabled = config.workflow.enabled and ab_cfg.enabled and not is_shallow(repo_root)
    ab_pathspec = list(ab_cfg.subject_paths) or subject_pathspec(config.roots)
    if not ab_enabled:
        return AbandonmentContext(enabled=False, velocity=0.0, pathspec=ab_pathspec)
    today = date.today()
    window_start = today - timedelta(days=ab_cfg.velocity_window_days)
    age = repo_age_days(repo_root, today)
    window_commits = subject_commits_since(repo_root, window_start, ab_pathspec)
    divisor = (
        min(ab_cfg.velocity_window_days, age) if age and age > 0 else ab_cfg.velocity_window_days
    )
    return AbandonmentContext(
        enabled=True,
        velocity=window_commits / max(divisor, 1),
        pathspec=ab_pathspec,
    )


def _abandonment_finding(
    repo_root: Path,
    path: str,
    doc: DocHealth,
    config: Config,
    ab: AbandonmentContext,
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


def doc_health_findings(
    repo_root: Path,
    docs: dict[str, DocHealth],
    config: Config,
    ab: AbandonmentContext,
) -> list[IndexHealthFinding]:
    findings: list[IndexHealthFinding] = []
    for path, doc in docs.items():
        candidate_status = _lifecycle_candidate_status(doc, config)
        if candidate_status is not None:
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
    return findings


def load_docs(
    repo_root: Path, paths: tuple[str, ...], config: Config
) -> tuple[dict[str, DocHealth], list[IndexHealthFinding]]:
    docs: dict[str, DocHealth] = {}
    findings: list[IndexHealthFinding] = []
    for path in paths:
        try:
            source = validate_source_path(repo_root, path)
        except PathSafetyError as exc:
            findings.append(unsafe_source_finding(path, exc))
            continue
        text = source.read_text(encoding="utf-8", errors="replace")
        parsed = parse_markdown(text)
        docs[path] = _doc_health(path, parsed, repo_root, config)
    return docs, findings


def _doc_health(path: str, parsed: ParsedDoc, repo_root: Path, config: Config) -> DocHealth:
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
    return DocHealth(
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


def _lifecycle_candidate_status(doc: DocHealth, config: Config) -> str | None:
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


def _is_legacy_unverified(doc: DocHealth, config: Config) -> bool:
    return (
        config.workflow.enabled
        and config.workflow.legacy_unverified
        and doc.provenance == "inferred"
        and doc.status is not None
        and doc.status not in _DEAD_STATUSES
    )
