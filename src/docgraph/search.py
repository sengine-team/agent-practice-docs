from __future__ import annotations

from dataclasses import dataclass

from docgraph.indexer import Index
from docgraph.model import Node


@dataclass
class SearchHit:
    path: str
    title: str | None
    kind: str | None
    level: str | None
    status: str | None
    provenance: str
    score: float
    snippet: str
    stale_since: str | None
    excluded_reason: str | None
    caution: str | None = None


def _excluded_reason(node: Node, deprioritize: set[str]) -> str | None:
    reasons: list[str] = []
    if node.status and node.status.value in deprioritize:
        reasons.append(f"status={node.status.value}")
    if node.stale_since:
        reasons.append(f"stale_since={node.stale_since.isoformat()}")
    return "; ".join(reasons) or None


def _snippet(body: str, query: str) -> str:
    lower = body.lower()
    pos = lower.find(query.split()[0].lower()) if query.split() else -1
    if pos < 0:
        return body[:160].strip()
    start = max(0, pos - 60)
    return body[start : start + 160].strip()


def search_docs(
    index: Index,
    query: str,
    kinds: list[str] | None = None,
    levels: list[str] | None = None,
    statuses: list[str] | None = None,
    include_stale: bool = True,
    limit: int = 10,
) -> list[SearchHit]:
    raw = index.backend.search(query, statuses=statuses, limit=limit * 3)
    deprioritize = set(index.config.deprioritize)
    hits: list[SearchHit] = []
    for path, score in raw:
        node = index.graph.nodes.get(path)
        if node is None:
            continue
        if kinds and (not node.kind or node.kind.value not in kinds):
            continue
        if levels and (not node.level or node.level.value not in levels):
            continue
        reason = _excluded_reason(node, deprioritize)
        if reason and not include_stale:
            continue
        body = index.bodies.get(path, "")
        hits.append(
            SearchHit(
                path=path,
                title=node.title,
                kind=node.kind.value if node.kind else None,
                level=node.level.value if node.level else None,
                status=node.status.value if node.status else None,
                provenance=node.provenance.value,
                score=score,
                snippet=_snippet(body or node.title or "", query),
                stale_since=node.stale_since.isoformat() if node.stale_since else None,
                excluded_reason=reason,
                caution=node.caution,
            )
        )
    hits.sort(key=lambda h: (h.excluded_reason is not None, -h.score))
    return hits[:limit]
