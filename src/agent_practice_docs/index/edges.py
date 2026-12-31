"""Collect the graph edges from body links, Agent Index fields and code references."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import unquote

from agent_practice_docs.core import references
from agent_practice_docs.core.model import Edge, EdgeKind
from agent_practice_docs.core.search_budget import check as check_search_budget
from agent_practice_docs.index.field_targets import field_targets, split_target
from agent_practice_docs.index.links import (
    markdown_destination,
    norm_join,
    resolve_doc_link,
    resolve_evidence_target,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from agent_practice_docs.core.model import Node
    from agent_practice_docs.core.parse import ParsedDoc
    from agent_practice_docs.core.type_defs import AgentAttrs
    from agent_practice_docs.index.links import LinkContext

_CONVENTION_KIND_MAP: dict[str, EdgeKind] = {
    "promotes": EdgeKind.promotes_to,
    "promotes_to": EdgeKind.promotes_to,
    "supersedes": EdgeKind.supersedes,
    "superseded": EdgeKind.superseded_by,
    "superseded_by": EdgeKind.superseded_by,
    "feeds": EdgeKind.feeds,
    "fed": EdgeKind.fed_by,
    "fed_by": EdgeKind.fed_by,
    "blocks": EdgeKind.blocks,
    "blocked": EdgeKind.blocked_by,
    "blocked_by": EdgeKind.blocked_by,
    "evidence": EdgeKind.evidence,
}


def body_edges(parsed_map: dict[str, ParsedDoc], ctx: LinkContext) -> list[Edge]:
    edges: list[Edge] = []
    for rel, parsed in parsed_map.items():
        for link in parsed.links:
            if link.is_external or link.is_image or (not link.target and not link.anchor):
                continue
            dst = markdown_destination(
                ctx.repo_root, rel, unquote(link.target), extra_roots=ctx.extra_roots
            )
            if dst is None:
                continue
            edges.append(
                Edge(
                    src=rel,
                    dst=dst,
                    kind=EdgeKind.refers_to,
                    source_line=link.line,
                    raw_target=link.target or f"#{link.anchor}",
                    anchor=link.anchor,
                    resolved=resolve_doc_link(ctx, dst, link.anchor, allow_directory=True),
                )
            )
    return edges


def _evidence_edge(ctx: LinkContext, rel: str, raw_target: str, *, linked: bool) -> Edge | None:
    path_part, _ = split_target(raw_target, linked=linked)
    if linked:
        path_part = unquote(path_part)
        if path_part.startswith("/"):
            local = markdown_destination(ctx.repo_root, rel, path_part, extra_roots=ctx.extra_roots)
            if local is None:
                return None
            path_part = "/" + local
    dst, resolved = resolve_evidence_target(
        ctx.repo_root, rel, path_part, extra_roots=ctx.extra_roots
    )
    return Edge(
        src=rel,
        dst=dst,
        kind=EdgeKind.evidence,
        source_line=None,
        raw_target=raw_target,
        anchor=None,
        resolved=resolved,
        external=True,
    )


def _doc_edge(
    ctx: LinkContext, rel: str, raw_target: str, kind: EdgeKind, *, linked: bool
) -> Edge | None:
    path_part, anchor = split_target(raw_target, linked=linked)
    dst = (
        markdown_destination(ctx.repo_root, rel, unquote(path_part), extra_roots=ctx.extra_roots)
        if linked
        else norm_join(rel, path_part)
    )
    if dst is None:
        return None
    return Edge(
        src=rel,
        dst=dst,
        kind=kind,
        source_line=None,
        raw_target=raw_target,
        anchor=anchor,
        resolved=resolve_doc_link(ctx, dst, anchor),
        external=False,
    )


def convention_edges(rel: str, block: AgentAttrs, node: Node, ctx: LinkContext) -> list[Edge]:
    """Build typed convention edges from a doc's agent_index block."""
    result: list[Edge] = []
    for key, edge_kind in _CONVENTION_KIND_MAP.items():
        value = block.get(key)
        if not value:
            continue
        value = str(value).strip()
        is_evidence = edge_kind == EdgeKind.evidence
        targets, linked = field_targets(value, is_evidence=is_evidence)
        if not targets:
            node.parse_warnings.append(f"{key}: could not extract target from {value!r}")
        for raw_target in targets:
            edge = (
                _evidence_edge(ctx, rel, raw_target, linked=linked)
                if is_evidence
                else _doc_edge(ctx, rel, raw_target, edge_kind, linked=linked)
            )
            if edge is not None:
                result.append(edge)
    return result


def _mention_edge(
    ctx: LinkContext, ref_rel: str, mention: references.ReferenceMention
) -> Edge | None:
    dst = mention.dst
    if dst not in ctx.known:
        return None
    anchor = unquote(mention.anchor) if mention.anchor is not None else None
    if anchor is not None and anchor not in ctx.heading_index[dst]:
        return None
    return Edge(
        src=ref_rel,
        dst=dst,
        kind=EdgeKind.refers_to,
        source_line=mention.source_line,
        raw_target=mention.raw_target,
        anchor=anchor,
        resolved=True,
        external=True,
    )


def reference_scan_edges(
    scan_roots: Sequence[tuple[Path, str]],
    ctx: LinkContext,
    *,
    mentions_fn: Callable[[Path, str], list[references.ReferenceMention]] | None = None,
) -> list[Edge]:
    """Edges from non-document files; each scan root comes with its discovery mode."""
    scan = mentions_fn or references.scan_reference_source
    edges: list[Edge] = []
    seen_sources: set[str] = set()
    for scan_root, scan_mode in scan_roots:
        for ref_path in references.discover_reference_sources(
            scan_root,
            scan_mode,
            ctx.config.reference_include,
            ctx.config.reference_exclude,
            include_untracked=ctx.config.index_untracked,
        ):
            check_search_budget()
            ref_rel = ref_path.as_posix()
            if ref_rel in ctx.known or ref_rel in seen_sources:
                continue
            seen_sources.add(ref_rel)
            mentions = scan(scan_root, ref_rel)
            found = (_mention_edge(ctx, ref_rel, mention) for mention in mentions)
            edges.extend(edge for edge in found if edge is not None)
    return edges
