"""List a document's graph neighbors for an MCP caller."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.index.export import DEFAULT_NEIGHBORS_LIMIT

if TYPE_CHECKING:
    from agent_practice_docs.index.indexer import Index
    from agent_practice_docs.interfaces.mcp.tool_contract import McpObject


@dataclass(frozen=True)
class NeighborRequest:
    depth: int = 1
    edge_kinds: list[str] | None = None
    direction: str = "both"
    limit: int = DEFAULT_NEIGHBORS_LIMIT

    def known_edge_kinds(self) -> list[EdgeKind] | None:
        """The requested kinds that exist; unknown names are ignored."""
        known = {kind.value: kind for kind in EdgeKind}
        return [known[name] for name in self.edge_kinds or () if name in known] or None


def neighbors_payload(index: Index, path: str, request: NeighborRequest) -> McpObject:
    all_edges = index.graph.neighbors(
        path,
        edge_kinds=request.known_edge_kinds(),
        direction=request.direction,
        depth=request.depth,
    )
    edges = all_edges[: request.limit] if request.limit > 0 else all_edges
    truncated_edges = len(all_edges) - len(edges)
    node = index.graph.nodes.get(path)
    return {
        "node": node.model_dump(mode="json") if node else None,
        "edges": [edge.model_dump(mode="json") for edge in edges],
        "total_edges": len(all_edges),
        "truncated": truncated_edges > 0,
        "truncated_edges": truncated_edges,
        "reindexed_at": index.reindexed_at,
    }
