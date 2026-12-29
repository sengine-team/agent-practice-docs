"""The Markdown state report: findings, the actions that resolve them and their JSON."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.type_defs import JsonObject, JsonValue

MarkdownStateSeverity = Literal["error", "warning", "advisory"]
MarkdownStateMutation = Literal["git_index", "filesystem", "git_index_and_filesystem", "none"]


@dataclass(frozen=True)
class MarkdownStateAction:
    label: str
    argv: Sequence[str]
    mutates: MarkdownStateMutation
    requires_confirmation: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "argv", tuple(self.argv))

    def to_json(self) -> JsonObject:
        argv: list[JsonValue] = [*self.argv]
        payload: JsonObject = {
            "label": self.label,
            "argv": argv,
            "mutates": self.mutates,
            "requires_confirmation": self.requires_confirmation,
        }
        return payload


@dataclass(frozen=True)
class MarkdownStateFinding:
    type: str
    path: str
    severity: MarkdownStateSeverity
    detail: str
    blocks_indexing: bool
    actions: Sequence[MarkdownStateAction] = field(default_factory=tuple)
    proposed_path: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "actions", tuple(self.actions))

    def to_json(self) -> JsonObject:
        actions: list[JsonValue] = [action.to_json() for action in self.actions]
        payload: JsonObject = {
            "type": self.type,
            "path": self.path,
            "severity": self.severity,
            "detail": self.detail,
            "blocks_indexing": self.blocks_indexing,
            "actions": actions,
        }
        if self.proposed_path is not None:
            payload["proposed_path"] = self.proposed_path
        return payload


@dataclass(frozen=True)
class MarkdownStateReport:
    ok: bool
    indexing_ok: bool
    repo: str
    mode: str
    counts: Mapping[str, int]
    findings: Sequence[MarkdownStateFinding]

    def __post_init__(self) -> None:
        object.__setattr__(self, "counts", MappingProxyType(dict(self.counts)))
        object.__setattr__(self, "findings", tuple(self.findings))

    def to_json(self) -> JsonObject:
        counts: dict[str, JsonValue] = dict(self.counts.items())
        findings: list[JsonValue] = [finding.to_json() for finding in self.findings]
        payload: JsonObject = {
            "ok": self.ok,
            "indexing_ok": self.indexing_ok,
            "repo": self.repo,
            "mode": self.mode,
            "counts": counts,
            "findings": findings,
        }
        return payload

    def indexing_blockers(self) -> list[MarkdownStateFinding]:
        return [finding for finding in self.findings if finding.blocks_indexing]
