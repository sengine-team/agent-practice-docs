from __future__ import annotations

from dataclasses import dataclass

from docgraph.indexer import Index
from docgraph.model import Node
from docgraph.parse import ParsedHeading, parse_markdown
from docgraph.type_defs import AgentAttrs

VIEWS = ("snippet", "compact", "agent_index")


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
    agent_index: AgentAttrs | None = None
    headings: list[dict[str, object]] | None = None


def _excluded_reason(node: Node, deprioritize: set[str]) -> str | None:
    reasons: list[str] = []
    if node.status and node.status.value in deprioritize:
        reasons.append(f"status={node.status.value}")
    if node.stale_since:
        reasons.append(f"stale_since={node.stale_since.isoformat()}")
    return "; ".join(reasons) or None


def _snippet(body: str, query: str, max_chars: int = 160) -> str:
    """Window the body around the first query term.

    ``max_chars`` bounds the window width; ``0`` (or negative) means unlimited
    (window runs to end of body). The default of 160 reproduces today's slice.
    """
    lower = body.lower()
    terms = query.split()
    pos = lower.find(terms[0].lower()) if terms else -1
    start = 0 if pos < 0 else max(0, pos - 60)
    end = len(body) if max_chars <= 0 else start + max_chars
    return body[start:end].strip()


def _heading_row(heading: ParsedHeading) -> dict[str, object]:
    return {"slug": heading.slug, "text": heading.text, "line": heading.line}


def search_docs(
    index: Index,
    query: str,
    kinds: list[str] | None = None,
    levels: list[str] | None = None,
    statuses: list[str] | None = None,
    include_stale: bool = True,
    limit: int = 10,
    view: str = "snippet",
    max_snippet_chars: int = 160,
) -> list[SearchHit]:
    if view not in VIEWS:
        raise ValueError(f"view must be one of {VIEWS}; got {view!r}")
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
        # snippet view computes a windowed snippet; compact/agent_index carry none.
        snippet = (
            _snippet(body or node.title or "", query, max_snippet_chars)
            if view == "snippet"
            else ""
        )
        agent_index: AgentAttrs | None = None
        headings: list[dict[str, object]] | None = None
        if view == "agent_index":
            # Re-parse the in-memory body on demand (D3); no prose body returned.
            parsed = parse_markdown(body)
            agent_index = parsed.agent_index
            headings = [_heading_row(h) for h in parsed.headings]
        hits.append(
            SearchHit(
                path=path,
                title=node.title,
                kind=node.kind.value if node.kind else None,
                level=node.level.value if node.level else None,
                status=node.status.value if node.status else None,
                provenance=node.provenance.value,
                score=score,
                snippet=snippet,
                stale_since=node.stale_since.isoformat() if node.stale_since else None,
                excluded_reason=reason,
                caution=node.caution,
                agent_index=agent_index,
                headings=headings,
            )
        )
    hits.sort(key=lambda h: (h.excluded_reason is not None, -h.score))
    return hits[:limit]
