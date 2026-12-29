"""Read each document's declared and inferred lifecycle metadata."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.core.parse import ParsedDoc, parse_markdown
from agent_practice_docs.core.path_safety import PathSafetyError, validate_source_path
from agent_practice_docs.index.conflicts import detect_field_conflicts
from agent_practice_docs.index.infer import git_mtime, infer_attrs
from agent_practice_docs.workflows.maintenance.health_models import (
    IndexHealthFinding,
    unsafe_source_finding,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.model import FieldConflict
    from agent_practice_docs.core.type_defs import AgentAttrs


_LIVE_STATUSES = {"active", "draft", "partial", "built", "implemented", "stale"}
DEAD_STATUSES = {"retired", "superseded", "abandoned"}
_STATUS_VALUES = _LIVE_STATUSES | DEAD_STATUSES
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
        docs[path] = read_doc_health(path, parsed, repo_root, config)
    return docs, findings


def read_doc_health(path: str, parsed: ParsedDoc, repo_root: Path, config: Config) -> DocHealth:
    block = parsed.agent_index if config.convention == "agent-index" else None
    metadata = parsed.metadata
    inferred = infer_attrs(path, config.infer_map)
    provenance: Literal["declared", "inferred"] = (
        "declared" if _has_declared_metadata(block, metadata) else "inferred"
    )
    status = coerce_status(_first_key("status", block, metadata, inferred))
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


def coerce_status(raw: str | None) -> str | None:
    if not raw:
        return None
    for token in re.findall(r"[A-Za-z0-9]+", raw):
        normalized = token.lower()
        if normalized in _STATUS_VALUES:
            return normalized
    return None
