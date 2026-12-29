from __future__ import annotations

from collections import defaultdict

from agent_practice_docs.core.model import Edge, EdgeKind, Node

_REVERSE = {
    EdgeKind.refers_to: EdgeKind.referred_by,
    EdgeKind.supersedes: EdgeKind.superseded_by,
    EdgeKind.feeds: EdgeKind.fed_by,
    EdgeKind.blocks: EdgeKind.blocked_by,
}


def _follows(edge: Edge, edge_kinds: list[EdgeKind] | None, direction: str) -> bool:
    if edge_kinds and edge.kind not in edge_kinds:
        return False
    reverse = edge.kind in _REVERSE.values()
    return not (direction == "out" and reverse) and not (direction == "in" and not reverse)


class Graph:
    def __init__(self, nodes: list[Node], edges: list[Edge]) -> None:
        self.nodes: dict[str, Node] = {n.path: n for n in nodes}
        self.edges: list[Edge] = list(edges)
        self._add_reverse_edges()
        self._out: dict[str, list[Edge]] = defaultdict(list)
        for e in self.edges:
            self._out[e.src].append(e)

    def _add_reverse_edges(self) -> None:
        rev: list[Edge] = []
        for e in self.edges:
            mirror = _REVERSE.get(e.kind)
            if mirror and e.resolved and not _is_same_document_anchor(e):
                rev.append(Edge(src=e.dst, dst=e.src, kind=mirror, resolved=True))
        self.edges.extend(rev)

    def neighbors(
        self,
        path: str,
        edge_kinds: list[EdgeKind] | None = None,
        direction: str = "both",
        depth: int = 1,
    ) -> list[Edge]:
        seen: set[str] = {path}
        frontier = [path]
        collected: list[Edge] = []
        for _ in range(depth):
            nxt: list[str] = []
            for node in frontier:
                for e in self._out.get(node, []):
                    if not _follows(e, edge_kinds, direction):
                        continue
                    collected.append(e)
                    if e.dst not in seen:
                        seen.add(e.dst)
                        nxt.append(e.dst)
            frontier = nxt
        return collected

    def dangling(self) -> list[Edge]:
        return [e for e in self.edges if not e.resolved]

    def orphans(self, exempt: set[str]) -> list[str]:
        has_inbound: set[str] = {
            e.dst
            for e in self.edges
            if e.kind == EdgeKind.refers_to and e.resolved and not _is_same_document_anchor(e)
        }
        return sorted(p for p in self.nodes if p not in has_inbound and p not in exempt)

    def cycles(self, kinds: list[EdgeKind]) -> list[list[str]]:
        adj: dict[str, list[str]] = defaultdict(list)
        for e in self.edges:
            if e.kind in kinds and e.resolved:
                adj[e.src].append(e.dst)
        color: dict[str, int] = {}
        found: list[list[str]] = []

        def visit(node: str, stack: list[str]) -> None:
            color[node] = 1
            for nb in adj.get(node, []):
                if color.get(nb) == 1:
                    found.append([*stack, nb])
                elif color.get(nb, 0) == 0:
                    visit(nb, [*stack, nb])
            color[node] = 2

        for n in list(adj):
            if color.get(n, 0) == 0:
                visit(n, [n])
        return found


def _is_same_document_anchor(edge: Edge) -> bool:
    """Identify fragment-only links, which add no inbound document reference."""
    return (
        edge.kind == EdgeKind.refers_to
        and edge.src == edge.dst
        and edge.raw_target is not None
        and edge.raw_target.startswith("#")
    )
