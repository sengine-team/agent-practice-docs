"""Markdown-aware text chunker for agent-practice-docs hybrid retrieval.

Splits a markdown body at heading boundaries (#/##/###). Each heading
starts a new section. Sections whose estimated token count (words * 1.3)
exceeds `max_tokens` are further split at blank-line boundaries with
`overlap_tokens` of overlap (carrying the previous chunk's tail).

Returns: list of (heading: str | None, text: str) tuples (Section).
"""

from __future__ import annotations

import re

# A Section is (heading_text_or_None, body_text)
type Section = tuple[str | None, str]

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$", re.MULTILINE)


def _estimate_tokens(text: str) -> int:
    return int(len(text.split()) * 1.3)


def _split_by_tokens(text: str, max_tokens: int, overlap_tokens: int) -> list[str]:
    """Fallback: split a single long paragraph into token-window chunks (by whitespace words)."""
    words = text.split()
    # Estimate tokens-per-word factor: _estimate_tokens uses words * 1.3
    # We target ~max_tokens tokens, so window_size in words = max_tokens / 1.3
    window = max(1, int(max_tokens / 1.3))
    overlap = max(0, int(overlap_tokens / 1.3))
    chunks: list[str] = []
    start = 0
    while start < len(words):
        end = min(start + window, len(words))
        chunks.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        start = end - overlap if overlap > 0 else end
    return chunks or [text]


def _split_paragraphs(text: str, max_tokens: int, overlap_tokens: int) -> list[str]:
    """Split text at blank lines, accumulating chunks up to max_tokens.

    If a single paragraph still exceeds max_tokens (no blank lines), falls
    back to a token-window split so no chunk is left oversized.
    """
    paras = re.split(r"\n{2,}", text.strip())
    chunks: list[str] = []
    current_paras: list[str] = []
    current_tokens = 0
    overlap_tail = ""

    for para in paras:
        para_tokens = _estimate_tokens(para)
        if current_tokens + para_tokens > max_tokens and current_paras:
            chunk_text = overlap_tail + "\n\n".join(current_paras)
            chunks.append(chunk_text.strip())
            # Build overlap from tail of current chunk
            tail_paras: list[str] = []
            tail_tokens = 0
            for p in reversed(current_paras):
                t = _estimate_tokens(p)
                if tail_tokens + t <= overlap_tokens:
                    tail_paras.insert(0, p)
                    tail_tokens += t
                else:
                    break
            overlap_tail = "\n\n".join(tail_paras) + "\n\n" if tail_paras else ""
            current_paras = [para]
            current_tokens = para_tokens
        else:
            current_paras.append(para)
            current_tokens += para_tokens

    if current_paras:
        chunk_text = overlap_tail + "\n\n".join(current_paras)
        chunks.append(chunk_text.strip())

    # Token-window fallback: split any single chunk that is still oversized
    result: list[str] = []
    for chunk in chunks or [""]:
        if _estimate_tokens(chunk) > max_tokens:
            result.extend(_split_by_tokens(chunk, max_tokens, overlap_tokens))
        else:
            result.append(chunk)
    return result or [""]


def chunk_doc(
    body: str,
    max_tokens: int = 512,
    overlap_tokens: int = 64,
) -> list[Section]:
    """Split markdown body into sections, further splitting oversized ones."""
    # Find all heading positions
    matches = list(_HEADING_RE.finditer(body))

    if not matches:
        # No headings: treat whole body as one or more paragraphed chunks
        chunks = _split_paragraphs(body, max_tokens, overlap_tokens)
        return [(None, c) for c in chunks if c.strip()]

    sections: list[Section] = []
    for idx, m in enumerate(matches):
        heading_text = m.group(2).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        section_body = body[start:end].strip()

        if not section_body:
            continue
        if _estimate_tokens(section_body) <= max_tokens:
            sections.append((heading_text, section_body))
        else:
            sub_chunks = _split_paragraphs(section_body, max_tokens, overlap_tokens)
            for chunk in sub_chunks:
                if chunk.strip():
                    sections.append((heading_text, chunk))

    if sections:
        return sections
    tail = body.strip()
    if not tail:
        return []
    return [(None, c) for c in _split_paragraphs(tail, max_tokens, overlap_tokens) if c.strip()]
