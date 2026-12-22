from __future__ import annotations

import json
from typing import TYPE_CHECKING

from agent_practice_docs.core.model import Edge, EdgeKind

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.index.graph import Graph


DEFAULT_GRAPH_LIMIT = 100
DEFAULT_NEIGHBORS_LIMIT = 50


def _validate_limit(limit: int) -> None:
    if limit < 0:
        raise ValueError("limit must be >= 0")


def _real_edges(graph: Graph) -> list[tuple[str, str]]:
    return sorted(
        (e.src, e.dst) for e in graph.edges if e.kind == EdgeKind.refers_to and e.resolved
    )


def _bounded_edges(graph: Graph, limit: int) -> tuple[list[tuple[str, str]], int, int]:
    _validate_limit(limit)
    all_edges = _real_edges(graph)
    edges = all_edges[:limit] if limit > 0 else all_edges
    return edges, len(all_edges), len(all_edges) - len(edges)


def graph_payload(graph: Graph, *, limit: int = 0) -> dict[str, object]:
    """Build a deterministically ordered, optionally bounded JSON graph payload."""
    edges, total_edges, truncated_edges = _bounded_edges(graph, limit)
    all_nodes = sorted(graph.nodes)
    nodes = all_nodes[:limit] if limit > 0 else all_nodes
    truncated_nodes = len(all_nodes) - len(nodes)
    return {
        "nodes": [{"path": p} for p in nodes],
        "edges": [{"src": s, "dst": d} for s, d in edges],
        "total_nodes": len(all_nodes),
        "total_edges": total_edges,
        "truncated": truncated_nodes > 0 or truncated_edges > 0,
        "truncated_nodes": truncated_nodes,
        "truncated_edges": truncated_edges,
    }


def to_json(graph: Graph, *, limit: int = 0) -> str:
    return json.dumps(graph_payload(graph, limit=limit), indent=2, sort_keys=True)


def _format_dot(edges: Sequence[tuple[str, str]], total_edges: int, truncated_edges: int) -> str:
    lines = ["digraph docs {"]
    for s, d in edges:
        lines.append(f'  "{s}" -> "{d}";')
    if truncated_edges > 0:
        lines.append(
            f"  // truncated {truncated_edges} of {total_edges} edges "
            "(use limit=0 or --all for full graph)"
        )
    lines.append("}")
    return "\n".join(lines)


def to_dot(graph: Graph, *, limit: int = 0) -> str:
    edges, total_edges, truncated_edges = _bounded_edges(graph, limit)
    return _format_dot(edges, total_edges, truncated_edges)


def _mermaid_id(path: str) -> str:
    """Return a valid Mermaid node identifier for *path*.

    Replaces every character that is not ``[A-Za-z0-9_]`` with ``_`` and
    prepends ``n_`` so the id never starts with a digit.
    """
    sanitized = "".join(c if c.isalnum() or c == "_" else "_" for c in path)
    return f"n_{sanitized}"


def _format_mermaid(
    edges: Sequence[tuple[str, str]], total_edges: int, truncated_edges: int
) -> str:
    lines = ["flowchart TD"]
    for s, d in edges:
        sid, did = _mermaid_id(s), _mermaid_id(d)
        lines.append(f'  {sid}["{s}"] --> {did}["{d}"]')
    if truncated_edges > 0:
        lines.append(
            f"  %% truncated {truncated_edges} of {total_edges} edges "
            "(use limit=0 or --all for full graph)"
        )
    return "\n".join(lines)


def to_mermaid(graph: Graph, *, limit: int = 0) -> str:
    edges, total_edges, truncated_edges = _bounded_edges(graph, limit)
    return _format_mermaid(edges, total_edges, truncated_edges)


def graph_text_payload(graph: Graph, fmt: str, *, limit: int = 0) -> dict[str, object]:
    """Build a bounded MCP response payload for ``dot`` or ``mermaid`` graph formats."""
    formatter = {"dot": _format_dot, "mermaid": _format_mermaid}.get(fmt)
    if formatter is None:
        raise ValueError("format must be one of: json, dot, mermaid")
    edges, total_edges, truncated_edges = _bounded_edges(graph, limit)
    return {
        "format": fmt,
        "text": formatter(edges, total_edges, truncated_edges),
        "total_nodes": len(graph.nodes),
        "total_edges": total_edges,
        "truncated": truncated_edges > 0,
        "truncated_edges": truncated_edges,
    }


def export_graph(graph: Graph, fmt: str, *, limit: int = 0) -> str:
    """Serialize *graph* as json, dot, or mermaid with an optional bound."""
    emit = {"json": to_json, "dot": to_dot, "mermaid": to_mermaid}.get(fmt)
    if emit is None:
        raise ValueError("format must be one of: json, dot, mermaid")
    return emit(graph, limit=limit)


def format_neighbors(edges: Sequence[Edge], *, limit: int = 0) -> str:
    """Format neighbor edges for CLI display with an optional truncation notice."""
    _validate_limit(limit)
    shown = edges[:limit] if limit > 0 else edges
    lines = [f"{e.kind.value}: {e.src} -> {e.dst}" for e in shown]
    truncated = len(edges) - len(shown)
    if truncated > 0:
        lines.append(
            f"... truncated {truncated} of {len(edges)} edges "
            "(pass --all or --limit 0 for full output)"
        )
    return "\n".join(lines)
