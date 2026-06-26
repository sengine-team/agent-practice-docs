from __future__ import annotations

from docgraph.chunk import chunk_doc


def test_multi_heading_doc_yields_one_section_per_heading():
    body = "# Alpha\n\nSome text about alpha.\n\n## Beta\n\nSome text about beta.\n\n### Gamma\n\nText gamma.\n"
    sections = chunk_doc(body)
    headings = [h for h, _ in sections]
    assert "Alpha" in headings
    assert "Beta" in headings
    assert "Gamma" in headings
    assert len(sections) == 3


def test_oversized_section_is_split():
    # ~1500 estimated tokens (words * 1.3) — must exceed max_tokens=512 for test speed
    long_para = "word " * 420  # 420 words * 1.3 ~ 546 tokens > 512
    body = f"# Big\n\n{long_para}\n\nAnother paragraph here with more text.\n"
    sections = chunk_doc(body, max_tokens=512, overlap_tokens=50)
    # Must produce more than one chunk when oversized
    assert len(sections) > 1


def test_headingless_long_doc_is_split():
    long_para = "word " * 420  # no headings
    body = f"{long_para}\n\nAnother paragraph.\n"
    sections = chunk_doc(body, max_tokens=512, overlap_tokens=50)
    assert len(sections) > 1


def test_tokens_per_chunk_within_bound():
    # Each chunk must not exceed max_tokens (estimated)
    long_para = "word " * 420
    body = f"# Section\n\n{long_para}\n\nAnother paragraph here.\n"
    max_tokens = 512
    sections = chunk_doc(body, max_tokens=max_tokens, overlap_tokens=50)
    for heading, text in sections:
        estimated = int(len(text.split()) * 1.3)
        assert estimated <= max_tokens * 1.5, (
            f"Chunk too large: ~{estimated} tokens (heading={heading!r})"
        )


def test_short_doc_single_section():
    body = "# Title\n\nShort body.\n"
    sections = chunk_doc(body)
    assert len(sections) == 1
    assert sections[0][0] == "Title"
    assert "Short body" in sections[0][1]


def test_headingless_short_doc_single_section():
    body = "Just a short document with no headings.\n"
    sections = chunk_doc(body)
    assert len(sections) == 1
    assert sections[0][0] is None
    assert "short document" in sections[0][1]


def test_heading_only_section_is_not_emitted_as_empty() -> None:
    # Two adjacent headings: the first has no body. chunk_doc must NOT emit ("A","").
    body = "# A\n\n## B\n\nreal content here\n"
    sections = chunk_doc(body)
    assert all(text.strip() for _heading, text in sections)
    assert ("A", "") not in sections


def test_wholly_empty_body_emits_no_sections() -> None:
    assert chunk_doc("   \n\n  ") == []


def test_all_headings_doc_oversized_fallback_is_split() -> None:
    """An all-headings document (every section has no body) whose fallback tail
    exceeds max_tokens must yield multiple chunks, not one oversized blob.

    Previously chunk_doc fell through to ``[(None, tail)]`` which bypassed the
    token splitter — the exact oversized-fallback class this fix closes.
    """
    body = "".join(f"# Heading {i}\n\n" for i in range(400))
    max_tokens = 64
    sections = chunk_doc(body, max_tokens=max_tokens, overlap_tokens=8)
    assert len(sections) > 1, (
        f"Expected multiple chunks from a 400-heading all-headings doc, got {len(sections)}"
    )
    for _heading, text in sections:
        est = int(len(text.split()) * 1.3)
        assert est <= max_tokens * 1.5, (
            f"Chunk still oversized: ~{est} estimated tokens"
        )


def test_single_oversized_paragraph_without_blank_lines_splits() -> None:
    """A single dense paragraph (no blank lines) exceeding max_tokens must produce
    multiple in-bound chunks, not one giant oversized chunk.
    """
    # Build a 2000-word block with no blank lines
    # 2000 words * 1.3 ~ 2600 estimated tokens >> max_tokens=512
    dense_block = " ".join(f"word{i}" for i in range(2000))
    assert "\n\n" not in dense_block, "fixture must have no blank lines"

    sections = chunk_doc(dense_block, max_tokens=512, overlap_tokens=50)

    # Must produce more than one chunk
    assert len(sections) > 1, (
        f"Expected multiple chunks from a 2000-word paragraph, got {len(sections)}"
    )
    # Every chunk must be in-bound
    for heading, text in sections:
        est = int(len(text.split()) * 1.3)
        assert est <= 512 * 1.5, (
            f"Chunk still oversized: ~{est} estimated tokens (heading={heading!r})"
        )
