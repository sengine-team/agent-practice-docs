from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.parse import ParsedHeading, parse_markdown
from agent_practice_docs.index.lifecycle import lifecycle_caution

if TYPE_CHECKING:
    from agent_practice_docs.core.model import Node
    from agent_practice_docs.core.type_defs import AgentAttrs
    from agent_practice_docs.index.indexer import Index
    from agent_practice_docs.index.store.backend import RetrievalReport

VIEWS = ("snippet", "compact", "agent_index")


@dataclass(frozen=True)
class SearchOptions:
    """Filters and result shape for one document search."""

    kinds: list[str] | None = None
    levels: list[str] | None = None
    statuses: list[str] | None = None
    audiences: list[str] | None = None
    include_stale: bool = True
    limit: int = 10
    view: str = "snippet"
    max_snippet_chars: int = 160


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
    audience: str | None = None
    agent_index: AgentAttrs | None = None
    headings: list[dict[str, object]] | None = None


def _excluded_reason(node: Node, deprioritize: set[str]) -> str | None:
    reasons: list[str] = []
    if node.status and node.status.value in deprioritize:
        reasons.append(f"status={node.status.value}")
    if node.stale_since:
        reasons.append(f"stale_since={node.stale_since.isoformat()}")
    return "; ".join(reasons) or None


@functools.lru_cache(maxsize=256)
def _first_term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(re.escape(term), re.IGNORECASE)


def _snippet(body: str, query: str, max_chars: int = 160) -> str:
    """Window the body around the first query term.

    ``max_chars`` bounds the window width; ``0`` (or negative) means unlimited
    (window runs to end of body). The default of 160 reproduces today's slice.
    """
    terms = query.split()
    match = _first_term_pattern(terms[0]).search(body) if terms else None
    pos = match.start() if match is not None else -1
    start = 0 if pos < 0 else max(0, pos - 60)
    end = len(body) if max_chars <= 0 else start + max_chars
    return body[start:end].strip()


def heading_row(heading: ParsedHeading) -> dict[str, object]:
    return {"slug": heading.slug, "text": heading.text, "line": heading.line}


def _snippet_row(hit: SearchHit, reindexed_at: str) -> dict[str, object]:
    return {
        "path": hit.path,
        "title": hit.title,
        "kind": hit.kind,
        "level": hit.level,
        "status": hit.status,
        "provenance": hit.provenance,
        "score": hit.score,
        "snippet": hit.snippet,
        "stale_since": hit.stale_since,
        "excluded_reason": hit.excluded_reason,
        "caution": hit.caution,
        "audience": hit.audience,
        "reindexed_at": reindexed_at,
    }


def _row(hit: SearchHit, view: str, reindexed_at: str) -> dict[str, object]:
    row = _snippet_row(hit, reindexed_at)
    if view == "snippet":
        return row
    del row["provenance"], row["snippet"]
    if view == "agent_index":
        row["agent_index"] = hit.agent_index
        row["headings"] = hit.headings
    return row


def build_search_rows(
    hits: list[SearchHit], view: str, reindexed_at: str, report: RetrievalReport
) -> dict[str, object]:
    """Shape ranked hits into a retrieval envelope (shared by MCP tools + CLI).

    ``snippet`` reproduces the legacy row exactly (metadata + snippet); ``compact``
    drops snippet and provenance; ``agent_index`` adds the Agent Index map and a
    headings list. ``reindexed_at`` is attached to every row.

    The returned envelope carries ``report`` under ``retrieval`` alongside the rows under
    ``results``. A flat row list cannot label a response that has no rows, and a degraded
    hybrid search that finds nothing is exactly the case an agent is most likely to misread as
    "no such document exists".
    """
    if view not in VIEWS:
        raise ValueError(f"view must be one of {VIEWS}; got {view!r}")
    rows = [_row(hit, view, reindexed_at) for hit in hits]
    retrieval: dict[str, object] = {"backend": report.backend, "degraded": report.degraded}
    if report.degraded:
        assert report.degraded_reason is not None
        retrieval["degraded_reason"] = report.degraded_reason
    return {"retrieval": retrieval, "results": rows}


def search_docs(index: Index, query: str, options: SearchOptions | None = None) -> list[SearchHit]:
    hits, _report = search_docs_with_report(index, query, options)
    return hits


def search_docs_with_report(
    index: Index, query: str, options: SearchOptions | None = None
) -> tuple[list[SearchHit], RetrievalReport]:
    wanted = options or SearchOptions()
    if wanted.view not in VIEWS:
        raise ValueError(f"view must be one of {VIEWS}; got {wanted.view!r}")
    raw, report = index.backend.search_with_report(
        query, statuses=wanted.statuses, limit=wanted.limit * 3
    )
    deprioritize = set(index.config.deprioritize)
    hits: list[SearchHit] = []
    for path, score in raw:
        node = index.graph.nodes.get(path)
        if node is None or not _matches(node, wanted):
            continue
        reason = _excluded_reason(node, deprioritize)
        if reason and not wanted.include_stale:
            continue
        hit = _hit(index, node, score=score, reason=reason)
        hit.path = path
        hits.append(hit)
    hits.sort(key=lambda h: (h.excluded_reason is not None, -h.score))
    top = hits[: wanted.limit]
    for hit in top:
        _fill_view(hit, index.bodies.get(hit.path, ""), query, wanted)
    return top, report


def _matches(node: Node, options: SearchOptions) -> bool:
    if options.kinds and (not node.kind or node.kind.value not in options.kinds):
        return False
    if options.levels and (not node.level or node.level.value not in options.levels):
        return False
    return not options.audiences or node.audience in options.audiences


def _hit(index: Index, node: Node, *, score: float, reason: str | None) -> SearchHit:
    return SearchHit(
        path=node.path,
        title=node.title,
        kind=node.kind.value if node.kind else None,
        level=node.level.value if node.level else None,
        status=node.status.value if node.status else None,
        provenance=node.provenance.value,
        score=score,
        snippet="",
        stale_since=node.stale_since.isoformat() if node.stale_since else None,
        excluded_reason=reason,
        caution=lifecycle_caution(node, index.config),
        audience=node.audience,
    )


def _fill_view(hit: SearchHit, body: str, query: str, options: SearchOptions) -> None:
    """Add what only one view carries: a windowed snippet, or the parsed outline."""
    if options.view == "snippet":
        hit.snippet = _snippet(body or hit.title or "", query, options.max_snippet_chars)
    elif options.view == "agent_index":
        # Re-parse the in-memory body on demand (D3); no prose body returned.
        parsed = parse_markdown(body)
        hit.agent_index = parsed.agent_index
        hit.headings = [heading_row(h) for h in parsed.headings]
