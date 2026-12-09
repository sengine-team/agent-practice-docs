from __future__ import annotations

import json
from typing import TYPE_CHECKING

from agent_practice_docs.core.model import EdgeKind

if TYPE_CHECKING:
    from agent_practice_docs.index.graph import Graph


def _real_edges(graph: Graph):
    return sorted(
        ((e.src, e.dst) for e in graph.edges if e.kind == EdgeKind.refers_to and e.resolved),
    )


def to_json(graph: Graph) -> str:
    return json.dumps(
        {
            "nodes": [{"path": p} for p in sorted(graph.nodes)],
            "edges": [{"src": s, "dst": d} for s, d in _real_edges(graph)],
        },
        indent=2,
        sort_keys=True,
    )


def to_dot(graph: Graph) -> str:
    lines = ["digraph docs {"]
    for s, d in _real_edges(graph):
        lines.append(f'  "{s}" -> "{d}";')
    lines.append("}")
    return "\n".join(lines)


def _mermaid_id(path: str) -> str:
    """Return a valid Mermaid node identifier for *path*.

    Replaces every character that is not ``[A-Za-z0-9_]`` with ``_`` and
    prepends ``n_`` so the id never starts with a digit.
    """
    sanitized = "".join(c if c.isalnum() or c == "_" else "_" for c in path)
    return f"n_{sanitized}"


def to_mermaid(graph: Graph) -> str:
    lines = ["flowchart TD"]
    for s, d in _real_edges(graph):
        sid, did = _mermaid_id(s), _mermaid_id(d)
        lines.append(f'  {sid}["{s}"] --> {did}["{d}"]')
    return "\n".join(lines)
