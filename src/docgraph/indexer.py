from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from docgraph.backend import SqliteFtsBackend
from docgraph.config import Config
from docgraph.discover import discover_docs
from docgraph.graph import Graph
from docgraph.infer import git_mtime, infer_attrs
from docgraph.model import Edge, EdgeKind, Kind, Level, Node, Provenance, Status
from docgraph.parse import ParsedDoc, parse_markdown


@dataclass
class Index:
    graph: Graph
    backend: SqliteFtsBackend
    config: Config
    repo_root: Path
    bodies: dict[str, str]
    mtimes: dict[str, float]
    reindexed_at: str


_LEVEL_ORDER = list(Level)


def _coerce_enum(enum_cls, raw, warnings: list[str], field: str):
    if not raw:
        return None
    for token in re.findall(r"[A-Za-z0-9]+", str(raw)):
        try:
            return enum_cls(token)
        except ValueError:
            continue
    warnings.append(f"{field}: cannot coerce {raw!r} to {enum_cls.__name__}")
    return None


def _coerce_levels(raw, warnings: list[str]) -> tuple[Level | None, list[Level]]:
    if not raw:
        return None, []
    found: list[Level] = []
    for token in re.findall(r"[ICic]\d", str(raw)):
        try:
            found.append(Level(token.upper()))
        except ValueError:
            continue
    is_range = ("-" in str(raw)) or ("–" in str(raw))  # hyphen or en-dash
    if len(found) == 2 and is_range:
        lo, hi = _LEVEL_ORDER.index(found[0]), _LEVEL_ORDER.index(found[1])
        if lo <= hi:
            found = _LEVEL_ORDER[lo : hi + 1]
    if not found:
        warnings.append(f"level: cannot parse {raw!r}")
        return None, []
    return found[0], found[1:]


def _node_from(rel: str, parsed: ParsedDoc, repo_root: Path, cfg: Config) -> Node:
    block = parsed.agent_index if cfg.convention == "agent-index" else None
    attrs: dict = {}
    provenance = Provenance.declared
    if block and ("kind" in block or "status" in block):
        attrs = block
    else:
        attrs = infer_attrs(rel, cfg.infer_map)
        provenance = Provenance.inferred

    warnings: list[str] = []
    kind = _coerce_enum(Kind, attrs.get("kind"), warnings, "kind")
    status = _coerce_enum(Status, attrs.get("status"), warnings, "status")
    level, secondary = _coerce_levels(attrs.get("level"), warnings)

    last_verified = None
    lv = attrs.get("last_verified")
    if lv:
        try:
            last_verified = date.fromisoformat(str(lv))
        except ValueError:
            last_verified = None
    if last_verified is None and provenance is Provenance.inferred:
        last_verified = git_mtime(repo_root, rel)

    stale_since = None
    if last_verified and date.today() - last_verified > timedelta(days=cfg.freshness_days):
        stale_since = last_verified

    return Node(
        path=rel,
        title=parsed.title,
        kind=kind,
        level=level,
        secondary_levels=secondary,
        status=status,
        last_verified=last_verified,
        stale_since=stale_since,
        provenance=provenance,
        line_count=parsed.line_count,
        word_count=parsed.word_count,
        headings=parsed.heading_slugs,
        external_refs=[link.target for link in parsed.links if link.is_external],
        parse_warnings=warnings,
    )


def build_index(repo_root: Path, config: Config, db_path: Path) -> Index:
    rels = [str(p) for p in discover_docs(
        repo_root, config.roots, config.mode, extra_excludes=config.exclude
    )]
    known = set(rels)
    parsed_map: dict[str, ParsedDoc] = {}
    bodies: dict[str, str] = {}
    mtimes: dict[str, float] = {}
    for rel in rels:
        fpath = repo_root / rel
        text = fpath.read_text(encoding="utf-8", errors="replace")
        parsed_map[rel] = parse_markdown(text)
        bodies[rel] = text
        st = fpath.stat()
        mtimes[rel] = st.st_mtime + st.st_size  # cheap change signal

    nodes = [_node_from(rel, parsed_map[rel], repo_root, config) for rel in rels]
    heading_index = {rel: set(parsed_map[rel].heading_slugs) for rel in rels}

    edges: list[Edge] = []
    for rel in rels:
        for link in parsed_map[rel].links:
            if link.is_external or link.is_image or not link.target:
                continue
            dst = _norm_join(rel, link.target)
            resolved = dst in known and (
                link.anchor is None or link.anchor in heading_index.get(dst, set())
            )
            edges.append(
                Edge(
                    src=rel,
                    dst=dst,
                    kind=EdgeKind.refers_to,
                    source_line=link.line,
                    raw_target=link.target,
                    anchor=link.anchor,
                    resolved=resolved,
                )
            )

    backend = SqliteFtsBackend(db_path)
    backend.index(nodes, bodies)
    return Index(
        graph=Graph(nodes, edges),
        backend=backend,
        config=config,
        repo_root=repo_root,
        bodies=bodies,
        mtimes=mtimes,
        reindexed_at=datetime.now().isoformat(timespec="seconds"),
    )


def current_mtimes(repo_root: Path, config: Config) -> dict[str, float]:
    """Cheap change-signal for on-read freshness checks (no parsing)."""
    out: dict[str, float] = {}
    for p in discover_docs(repo_root, config.roots, config.mode, extra_excludes=config.exclude):
        st = (repo_root / p).stat()
        out[str(p)] = st.st_mtime + st.st_size
    return out


def _norm_join(src_rel: str, target: str) -> str:
    base = Path(src_rel).parent
    parts: list[str] = []
    for part in (base / target).parts:
        if part == "..":
            if parts:
                parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)
