"""Markdown-aware text chunker for docgraph hybrid retrieval.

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


def _split_paragraphs(text: str, max_tokens: int, overlap_tokens: int) -> list[str]:
    """Split text at blank lines, accumulating chunks up to max_tokens."""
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

    return chunks or [""]


def chunk_doc(
    body: str,
    max_tokens: int = 1024,
    overlap_tokens: int = 100,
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

        if _estimate_tokens(section_body) <= max_tokens:
            sections.append((heading_text, section_body))
        else:
            sub_chunks = _split_paragraphs(section_body, max_tokens, overlap_tokens)
            for chunk in sub_chunks:
                if chunk.strip():
                    sections.append((heading_text, chunk))

    return sections if sections else [(None, body.strip())]
