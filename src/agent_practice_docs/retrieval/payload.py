"""Build the single-document envelope behind get_doc and ``agent_practice_docs_show``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.core.safety import resolve_within
from agent_practice_docs.core.slug import github_slug
from agent_practice_docs.index.lifecycle import lifecycle_caution
from agent_practice_docs.retrieval.search import heading_row

if TYPE_CHECKING:
    from agent_practice_docs.core.parse import ParsedHeading
    from agent_practice_docs.index.indexer import Index

BODY_MODES = (
    "none",
    "agent_index",
    "headings",
    "agent_index+headings",
    "section",
    "range",
    "full",
)


@dataclass(frozen=True)
class DocBodyRequest:
    """Which part of a document's body the caller wants; the default is none of it."""

    body_mode: str = "none"
    heading: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    max_chars: int = 0
    include_body: bool = False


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


_PARSED_MODES = ("agent_index", "headings", "agent_index+headings")


def _body_view(text: str, max_chars: int) -> dict[str, object]:
    sliced, returned, total, truncated = _cap_body(text, max_chars)
    return {
        "body": sliced,
        "returned_chars": returned,
        "total_chars": total,
        "truncated": truncated,
    }


def _parsed_view(body: str, mode: str) -> dict[str, object]:
    """Return the agent index and/or the heading outline, never the body text."""
    parsed = parse_markdown(body)
    view: dict[str, object] = {}
    if mode in ("agent_index", "agent_index+headings"):
        view["agent_index"] = parsed.agent_index
    if mode in ("headings", "agent_index+headings"):
        view["headings"] = [_full_heading_row(h) for h in parsed.headings]
        view["line_count"] = parsed.line_count
        view["word_count"] = parsed.word_count
        view["parse_warnings"] = parsed.warnings
    return view


def _section_view(body: str, heading: str | None, max_chars: int) -> dict[str, object]:
    """Return one section's text, or ``heading_not_found`` with the headings available."""
    parsed = parse_markdown(body)
    wanted = github_slug(heading or "")
    match = next((h for h in parsed.headings if h.slug == wanted), None)
    if match is None:
        return {
            "error": "heading_not_found",
            "requested_heading": heading,
            "available_headings": [heading_row(h) for h in parsed.headings],
        }
    section_text = "\n".join(body.splitlines()[match.line - 1 : match.end_line - 1])
    return {
        "heading": match.slug,
        "heading_text": match.text,
        "start_line": match.line,
        "end_line": match.end_line,
        **_body_view(section_text, max_chars),
    }


def _range_view(
    body: str, start_line: int | None, end_line: int | None, max_chars: int
) -> dict[str, object]:
    """Return lines START..END inclusive; raise ValueError when the range is invalid."""
    # EOF is the same line_count the headings view reports (body.count("\n") + 1), so
    # range 1:<reported line_count> is always valid even when the body ends in a
    # trailing newline (NIT-1 consistency).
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
    range_text = "\n".join(body.splitlines()[start_line - 1 : end_line])
    return {"start_line": start_line, "end_line": end_line, **_body_view(range_text, max_chars)}


def build_doc_payload(
    index: Index, path: str, request: DocBodyRequest | None = None
) -> dict[str, object]:
    """Build the get_doc / agent_practice_docs_show envelope (shared by MCP tools + CLI).

    ``resolve_within`` runs first on every call (path-escape safety). Body-bearing
    keys are populated only when the path resolves to an indexed doc node
    (node-gating). Every body mode reads the in-memory ``index.bodies[rel]``, never
    a fresh disk read, so wanted.heading line numbers and range/section slices cannot
    desync (F2).
    """
    wanted = request or DocBodyRequest()
    # Safety check always runs first, regardless of mode (node-gating invariant).
    safe = resolve_within(index.repo_root, index.config.roots, path)
    if wanted.body_mode not in BODY_MODES:
        raise ValueError(f"body_mode must be one of {BODY_MODES}; got {wanted.body_mode!r}")
    if wanted.max_chars < 0:
        raise ValueError("max_chars must be >= 0 (0 = unlimited)")

    # Precedence: wanted.body_mode wins unless "none", else fall back to wanted.include_body.
    effective = (
        wanted.body_mode
        if wanted.body_mode != "none"
        else ("full" if wanted.include_body else "none")
    )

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
    return {**payload, **_mode_view(index.bodies.get(rel, ""), effective, wanted)}


def _mode_view(body: str, mode: str, request: DocBodyRequest) -> dict[str, object]:
    if mode in _PARSED_MODES:
        return _parsed_view(body, mode)
    if mode == "full":
        return _body_view(body, 0)  # the full view ignores max_chars
    if mode == "section":
        return _section_view(body, request.heading, request.max_chars)
    return _range_view(body, request.start_line, request.end_line, request.max_chars)
