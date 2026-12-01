from __future__ import annotations

from dataclasses import dataclass

from agent_practice_docs.core.model import Node
from agent_practice_docs.core.parse import ParsedHeading, parse_markdown
from agent_practice_docs.core.safety import resolve_within
from agent_practice_docs.core.slug import github_slug
from agent_practice_docs.core.type_defs import AgentAttrs
from agent_practice_docs.index.indexer import Index
from agent_practice_docs.index.lifecycle import lifecycle_caution
from agent_practice_docs.index.store.backend import RetrievalReport

VIEWS = ("snippet", "compact", "agent_index")
BODY_MODES = (
    "none",
    "agent_index",
    "headings",
    "agent_index+headings",
    "section",
    "range",
    "full",
)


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


def _compact_row(hit: SearchHit, reindexed_at: str) -> dict[str, object]:
    # Fields shared by compact and agent_index rows (no snippet, no provenance).
    return {
        "path": hit.path,
        "title": hit.title,
        "kind": hit.kind,
        "level": hit.level,
        "status": hit.status,
        "score": hit.score,
        "stale_since": hit.stale_since,
        "excluded_reason": hit.excluded_reason,
        "caution": hit.caution,
        "audience": hit.audience,
        "reindexed_at": reindexed_at,
    }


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
    rows: list[dict[str, object]] = []
    for hit in hits:
        if view == "snippet":
            rows.append(
                {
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
            )
        elif view == "compact":
            rows.append(_compact_row(hit, reindexed_at))
        else:  # agent_index
            row = _compact_row(hit, reindexed_at)
            row["agent_index"] = hit.agent_index
            row["headings"] = hit.headings
            rows.append(row)
    retrieval: dict[str, object] = {"backend": report.backend, "degraded": report.degraded}
    if report.degraded:
        assert report.degraded_reason is not None
        retrieval["degraded_reason"] = report.degraded_reason
    return {"retrieval": retrieval, "results": rows}


def search_docs(
    index: Index,
    query: str,
    kinds: list[str] | None = None,
    levels: list[str] | None = None,
    statuses: list[str] | None = None,
    audiences: list[str] | None = None,
    include_stale: bool = True,
    limit: int = 10,
    view: str = "snippet",
    max_snippet_chars: int = 160,
) -> list[SearchHit]:
    hits, _report = search_docs_with_report(
        index,
        query,
        kinds=kinds,
        levels=levels,
        statuses=statuses,
        audiences=audiences,
        include_stale=include_stale,
        limit=limit,
        view=view,
        max_snippet_chars=max_snippet_chars,
    )
    return hits


def search_docs_with_report(
    index: Index,
    query: str,
    kinds: list[str] | None = None,
    levels: list[str] | None = None,
    statuses: list[str] | None = None,
    audiences: list[str] | None = None,
    include_stale: bool = True,
    limit: int = 10,
    view: str = "snippet",
    max_snippet_chars: int = 160,
) -> tuple[list[SearchHit], RetrievalReport]:
    if view not in VIEWS:
        raise ValueError(f"view must be one of {VIEWS}; got {view!r}")
    raw, report = index.backend.search_with_report(query, statuses=statuses, limit=limit * 3)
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
        if audiences and node.audience not in audiences:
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
                caution=lifecycle_caution(node, index.config),
                audience=node.audience,
                agent_index=agent_index,
                headings=headings,
            )
        )
    hits.sort(key=lambda h: (h.excluded_reason is not None, -h.score))
    return hits[:limit], report


def _full_heading_row(heading: ParsedHeading) -> dict[str, object]:
    return {
        "text": heading.text,
        "slug": heading.slug,
        "level": heading.level,
        "line": heading.line,
        "end_line": heading.end_line,
    }


def _cap_body(text: str, max_chars: int) -> tuple[str, int, int, bool]:
    """Apply a positive char cap; return (body, returned_chars, total_chars, truncated)."""
    total = len(text)
    if max_chars > 0 and total > max_chars:
        return text[:max_chars], max_chars, total, True
    return text, total, total, False


def build_doc_payload(
    index: Index,
    path: str,
    *,
    body_mode: str = "none",
    heading: str | None = None,
    start_line: int | None = None,
    end_line: int | None = None,
    max_chars: int = 0,
    include_body: bool = False,
) -> dict[str, object]:
    """Build the get_doc / agent_practice_docs_show envelope (shared by MCP tools + CLI).

    ``resolve_within`` runs first on every call (path-escape safety). Body-bearing
    keys are populated only when the path resolves to an indexed doc node
    (node-gating). Every body mode reads the in-memory ``index.bodies[rel]``, never
    a fresh disk read, so heading line numbers and range/section slices cannot
    desync (F2).
    """
    # Safety check always runs first, regardless of mode (node-gating invariant).
    safe = resolve_within(index.repo_root, index.config.roots, path)
    if body_mode not in BODY_MODES:
        raise ValueError(f"body_mode must be one of {BODY_MODES}; got {body_mode!r}")
    if max_chars < 0:
        raise ValueError("max_chars must be >= 0 (0 = unlimited)")

    # Precedence: body_mode wins unless "none", else fall back to include_body.
    effective = body_mode if body_mode != "none" else ("full" if include_body else "none")

    rel = safe.relative_to(index.repo_root).as_posix()
    node = index.graph.nodes.get(rel)
    node_payload = node.model_dump(mode="json") if node else None
    if node is not None and node_payload is not None:
        node_payload["caution"] = lifecycle_caution(node, index.config)
    payload: dict[str, object] = {
        "node": node_payload,
        "reindexed_at": index.reindexed_at,
        "body_mode": effective,
    }
    if node is None or effective == "none":
        return payload

    body = index.bodies.get(rel, "")

    if effective in ("agent_index", "headings", "agent_index+headings"):
        parsed = parse_markdown(body)
        if effective in ("agent_index", "agent_index+headings"):
            payload["agent_index"] = parsed.agent_index
        if effective in ("headings", "agent_index+headings"):
            payload["headings"] = [_full_heading_row(h) for h in parsed.headings]
            payload["line_count"] = parsed.line_count
            payload["word_count"] = parsed.word_count
            payload["parse_warnings"] = parsed.warnings
        return payload

    if effective == "full":
        payload["body"] = body
        payload["returned_chars"] = len(body)
        payload["total_chars"] = len(body)
        payload["truncated"] = False
        return payload

    lines = body.splitlines()
    if effective == "section":
        parsed = parse_markdown(body)
        wanted = github_slug(heading or "")
        match = next((h for h in parsed.headings if h.slug == wanted), None)
        if match is None:
            payload["error"] = "heading_not_found"
            payload["requested_heading"] = heading
            payload["available_headings"] = [_heading_row(h) for h in parsed.headings]
            return payload
        section_text = "\n".join(lines[match.line - 1 : match.end_line - 1])
        sliced, returned, total, truncated = _cap_body(section_text, max_chars)
        payload["heading"] = match.slug
        payload["heading_text"] = match.text
        payload["start_line"] = match.line
        payload["end_line"] = match.end_line
        payload["body"] = sliced
        payload["returned_chars"] = returned
        payload["total_chars"] = total
        payload["truncated"] = truncated
        return payload

    # effective == "range". EOF is the same line_count the headings view reports
    # (body.count("\n") + 1), so range 1:<reported line_count> is always valid even
    # when the body ends in a trailing newline (NIT-1 consistency).
    line_count = body.count("\n") + 1
    if (
        start_line is None
        or end_line is None
        or start_line < 1
        or start_line > end_line
        or end_line > line_count
    ):
        raise ValueError(
            f"invalid range: start_line={start_line}, end_line={end_line}, line_count={line_count}"
        )
    range_text = "\n".join(lines[start_line - 1 : end_line])
    sliced, returned, total, truncated = _cap_body(range_text, max_chars)
    payload["start_line"] = start_line
    payload["end_line"] = end_line
    payload["body"] = sliced
    payload["returned_chars"] = returned
    payload["total_chars"] = total
    payload["truncated"] = truncated
    return payload
