"""Report types for the index health check."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, cast

if TYPE_CHECKING:
    from agent_practice_docs.core.issues import IssueSeverity
    from agent_practice_docs.core.path_safety import PathSafetyError
    from agent_practice_docs.core.type_defs import JsonObject
    from agent_practice_docs.index.store.db_baseline import DbBaseline

MissingDetection = Literal["available", "unavailable"]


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


def unsafe_source_finding(path: str, exc: PathSafetyError) -> IndexHealthFinding:
    return IndexHealthFinding(
        type="unsafe_markdown_source",
        path=path,
        detail=str(exc),
        severity="warning",
        blocking_reasons=("unsafe_markdown_source",),
    )
