from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Literal, cast

from docgraph.config import Config
from docgraph.db_baseline import DbBaseline, read_db_baseline
from docgraph.discover import discover_docs
from docgraph.infer import git_mtime, infer_attrs
from docgraph.issues import IssueSeverity
from docgraph.parse import ParsedDoc, parse_markdown
from docgraph.refactor_refs import scan_references
from docgraph.type_defs import AgentAttrs, JsonObject

MissingDetection = Literal["available", "unavailable"]

_DEAD_STATUSES = {"retired", "superseded", "abandoned"}
_LIFECYCLE_CANDIDATE_STATUSES = {"implemented", *_DEAD_STATUSES}
_LIVE_STATUSES = {"active", "draft", "partial", "built", "implemented", "stale"}
_STATUS_VALUES = _LIVE_STATUSES | _DEAD_STATUSES
_METADATA_KEYS = {"kind", "status", "level", "last_verified"}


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
            JsonObject,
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
            JsonObject,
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


def build_index_health(repo: Path, config: Config, db_path: Path) -> IndexHealthReport:
    repo_root = repo.resolve()
    baseline = read_db_baseline(db_path)
    db_baseline = IndexHealthBaseline.from_db_baseline(baseline)
    discovered = tuple(
        rel.as_posix()
        for rel in discover_docs(
            repo_root,
            config.roots,
            config.mode,
            include=config.include,
            exclude=config.exclude,
        )
    )
    discovered_set = set(discovered)

    findings: list[IndexHealthFinding] = []
    counts = _empty_counts()

    if baseline.available:
        db_paths = set(baseline.doc_paths)
        for path in sorted(db_paths - discovered_set):
            findings.append(
                IndexHealthFinding(
                    type="missing_from_files",
                    path=path,
                    detail="indexed in DB baseline but absent from discovered files",
                    severity="warning",
                )
            )
        for path in sorted(discovered_set - db_paths):
            findings.append(
                IndexHealthFinding(
                    type="new_unindexed",
                    path=path,
                    detail="discovered on disk but absent from DB baseline",
                    severity="advisory",
                )
            )
        counts["missing_from_files"] = len(db_paths - discovered_set)
        counts["new_unindexed"] = len(discovered_set - db_paths)

    docs = _load_docs(repo_root, discovered, config)
    action_targets: set[str] = set()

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
                recommended_tool="docgraph_cleanup",
                requires_confirmation=True,
            )
        )

    for path, doc in docs.items():
        if doc.status in _LIFECYCLE_CANDIDATE_STATUSES:
            action_targets.add(path)
            findings.append(
                IndexHealthFinding(
                    type="lifecycle_candidate",
                    path=path,
                    detail=f"{doc.status} lifecycle candidate",
                    recommended_tool="docgraph_doc_retirer_plan",
                    requires_confirmation=True,
                    status=doc.status,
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

    inbound_findings = _inbound_reference_findings(repo_root, discovered, action_targets)
    findings.extend(inbound_findings)

    counts["misplaced"] = _count_type(findings, "misplaced_superpowers_doc")
    counts["lifecycle_candidates"] = _count_type(findings, "lifecycle_candidate")
    counts["stale_report_only"] = _count_type(findings, "stale_report_only")
    counts["inbound_references"] = _count_type(findings, "inbound_reference")
    counts["legacy_unverified"] = _count_type(findings, "legacy_unverified")
    counts["blocked"] = sum(1 for finding in findings if finding.blocking_reasons)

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
        "misplaced": 0,
        "lifecycle_candidates": 0,
        "stale_report_only": 0,
        "inbound_references": 0,
        "legacy_unverified": 0,
        "blocked": 0,
    }


def _load_docs(repo_root: Path, paths: tuple[str, ...], config: Config) -> dict[str, _DocHealth]:
    docs: dict[str, _DocHealth] = {}
    for path in paths:
        text = (repo_root / path).read_text(encoding="utf-8", errors="replace")
        parsed = parse_markdown(text)
        docs[path] = _doc_health(path, parsed, repo_root, config)
    return docs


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
    return _DocHealth(
        path=path,
        parsed=parsed,
        status=status,
        provenance=provenance,
        last_verified=last_verified,
        stale_since=stale_since,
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


def _coerce_status(raw: str | None) -> str | None:
    if not raw:
        return None
    for token in re.findall(r"[A-Za-z0-9]+", raw):
        normalized = token.lower()
        if normalized in _STATUS_VALUES:
            return normalized
    return None


def _misplaced_superpowers_proposal(path: str) -> str | None:
    plan_prefix = "docs/superpowers/plans/"
    spec_prefix = "docs/superpowers/specs/"
    if path.startswith(plan_prefix):
        return f"docs/plans/{path.removeprefix(plan_prefix)}"
    if path.startswith(spec_prefix):
        return f"docs/specs/{path.removeprefix(spec_prefix)}"
    return None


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
        for occurrence in scan_references(repo_root, source_path):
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


def _count_type(findings: list[IndexHealthFinding], finding_type: str) -> int:
    return sum(1 for finding in findings if finding.type == finding_type)


def _finding_sort_key(finding: IndexHealthFinding) -> tuple[str, str, str, str]:
    return (
        finding.type,
        finding.path,
        finding.source_path or "",
        finding.raw_target or "",
    )
