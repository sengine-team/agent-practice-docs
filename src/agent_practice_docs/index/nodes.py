"""Turn one parsed document into its graph node."""

from __future__ import annotations

import re
from datetime import date, timedelta
from enum import Enum
from typing import TYPE_CHECKING

from agent_practice_docs.core.model import Kind, Level, Node, Provenance, Status
from agent_practice_docs.index.conflicts import detect_field_conflicts
from agent_practice_docs.index.infer import git_mtime, infer_attrs

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.parse import ParsedDoc
    from agent_practice_docs.core.type_defs import AgentAttrs

_DECLARED_FIELDS = ("kind", "status", "level", "last_verified")


_LEVEL_ORDER = list(Level)


def _coerce_enum[T: Enum](
    enum_cls: type[T], raw: str | None, warnings: list[str], field: str
) -> T | None:
    if not raw:
        return None
    for token in re.findall(r"[A-Za-z0-9]+", str(raw)):
        try:
            return enum_cls(token)
        except ValueError:
            continue
    warnings.append(f"{field}: cannot coerce {raw!r} to {enum_cls.__name__}")
    return None


def _coerce_levels(raw: str | None, warnings: list[str]) -> tuple[Level | None, list[Level]]:
    if not raw:
        return None, []
    found: list[Level] = []
    for token in re.findall(r"[ICic]\d", str(raw)):
        try:
            found.append(Level(token.upper()))
        except ValueError:
            continue
    is_range = ("-" in str(raw)) or ("\u2013" in str(raw))  # hyphen or en-dash
    if len(found) == 2 and is_range:
        lo, hi = _LEVEL_ORDER.index(found[0]), _LEVEL_ORDER.index(found[1])
        if lo <= hi:
            found = _LEVEL_ORDER[lo : hi + 1]
        else:
            warnings.append(f"level: inverted range {raw!r}")
    if not found:
        warnings.append(f"level: cannot parse {raw!r}")
        return None, []
    return found[0], found[1:]


def _first_key(field: str, *sources: Mapping[str, str] | None) -> str | None:
    """Return *field* from the first source that declares it."""
    return next((source[field] for source in sources if source and field in source), None)


def _split_search_terms(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [term.strip() for term in str(raw).split(",") if term.strip()]


def _last_verified(
    block: AgentAttrs | None,
    metadata: AgentAttrs | None,
    inferred: AgentAttrs,
    git_date: Callable[[], date | None],
) -> date | None:
    """The declared or inferred date, else Git's when the document declares none."""
    if raw := _first_key("last_verified", block, metadata, inferred):
        try:
            return date.fromisoformat(str(raw))
        except ValueError:
            pass
    return git_date() if _first_key("last_verified", block, metadata) is None else None


def _caution(block: AgentAttrs | None) -> str | None:
    raw = (block.get("do_not_read_when") or block.get("do")) if block is not None else None
    return str(raw).strip() if raw else None


def node_from(
    rel: str,
    parsed: ParsedDoc,
    repo_root: Path,
    cfg: Config,
    *,
    git_mtime_fn: Callable[[Path, str], date | None] = git_mtime,
) -> Node:
    block = parsed.agent_index if cfg.convention == "agent-index" else None
    metadata = parsed.metadata
    inferred = infer_attrs(rel, cfg.infer_map)
    has_declared = any(
        field in source for source in (block, metadata) if source for field in _DECLARED_FIELDS
    )

    def declared_or_inferred(field: str) -> str | None:
        return _first_key(field, block, metadata, inferred)

    warnings: list[str] = []
    kind = _coerce_enum(Kind, declared_or_inferred("kind"), warnings, "kind")
    status = _coerce_enum(Status, declared_or_inferred("status"), warnings, "status")
    level, secondary = _coerce_levels(declared_or_inferred("level"), warnings)

    last_verified = _last_verified(block, metadata, inferred, lambda: git_mtime_fn(repo_root, rel))
    stale_since = None
    if last_verified and date.today() - last_verified > timedelta(days=cfg.freshness_days):
        stale_since = last_verified

    field_conflicts = detect_field_conflicts(block, metadata)
    warnings.extend(
        f"conflict:{conflict.field} "
        f"agent_index={conflict.agent_index} frontmatter={conflict.frontmatter}"
        for conflict in field_conflicts
    )

    return Node(
        path=rel,
        title=parsed.title,
        kind=kind,
        level=level,
        secondary_levels=secondary,
        status=status,
        search_terms=_split_search_terms(declared_or_inferred("search_terms")),
        owner=declared_or_inferred("owner"),
        audience=declared_or_inferred("audience"),
        last_verified=last_verified,
        stale_since=stale_since,
        provenance=Provenance.declared if has_declared else Provenance.inferred,
        line_count=parsed.line_count,
        word_count=parsed.word_count,
        headings=parsed.heading_slugs,
        external_refs=[link.target for link in parsed.links if link.is_external],
        parse_warnings=warnings,
        field_conflicts=field_conflicts,
        caution=_caution(block),
    )
