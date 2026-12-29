from agent_practice_docs.core.doc_blocks import agent_index_span, metadata_span

FRONTMATTER_DOC = """---
Status: active
Owner: CT
---
# Title

Body text.
"""

AGENT_INDEX_DOC = """# Title Here

Some prose.

## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** I1

## Next Section

More prose.
"""


def test_metadata_span_present():
    # Opening --- on line 1 through the closing --- on line 4, inclusive.
    assert metadata_span(FRONTMATTER_DOC) == (1, 4)


def test_metadata_span_absent():
    assert metadata_span("# No frontmatter here\n\nJust prose.\n") is None


def test_metadata_span_unclosed_fence_is_none():
    assert metadata_span("---\nStatus: active\n# Never closed\n") is None


def test_metadata_span_horizontal_rule_not_on_line_one_is_ignored():
    # A --- appearing below content is a horizontal rule, not frontmatter.
    doc = "# Heading\n\nSome prose.\n\n---\n\nMore prose.\n"
    assert metadata_span(doc) is None


def test_metadata_span_dashes_only_close_on_line_one_open():
    # Opening fence must be line 1; here line 1 is a heading so the later --- pair
    # is not frontmatter.
    doc = "# Heading\n---\nStatus: active\n---\n"
    assert metadata_span(doc) is None


def test_agent_index_span_present():
    # Heading at line 5 through the last bullet at line 9 (blank line and the
    # next section heading are excluded).
    assert agent_index_span(AGENT_INDEX_DOC) == (5, 9)


def test_agent_index_span_absent_with_frontmatter_only():
    assert agent_index_span(FRONTMATTER_DOC) is None


def test_agent_index_span_none_when_neither_present():
    doc = "# Just a doc\n\nNo frontmatter, no agent index.\n"
    assert agent_index_span(doc) is None
    assert metadata_span(doc) is None


def test_agent_index_span_ignores_fenced_heading():
    doc = """# Plan

```markdown
## Agent Index
- **Kind:** spec
- **Status:** active
```
"""
    assert agent_index_span(doc) is None


def test_agent_index_span_includes_continuation_lines():
    doc = """# Plan

## Agent Index

- **Kind:** plan
- **Evidence:** `a/b.py`
  continues here
  and here
"""
    # Heading at line 3; the span end is the last continuation line (line 8),
    # not the bullet that started the wrapped value.
    assert agent_index_span(doc) == (3, 8)


def test_agent_index_span_stops_before_next_bullet_block_prose():
    doc = """# Plan

## Agent Index

- **Evidence:** `a/b.py`
  continues here
- **Kind:** plan

Some prose after a blank line, not part of Agent Index.
"""
    # End is the last bullet (line 7), not the trailing prose.
    assert agent_index_span(doc) == (3, 7)


def test_agent_index_span_stops_at_subsection_terminator():
    doc = """# Decisions

## Agent Index

- **Kind:** spec
- **Status:** active

### 2026-06-25 Entry

- **Evidence:** x
"""
    # Terminator is the ### heading; end is the last bullet before it (line 6).
    assert agent_index_span(doc) == (3, 6)


def test_agent_index_span_two_headings_is_not_inverted() -> None:
    """Two ## Agent Index headings: the first block is authoritative, span valid."""
    doc = "## Agent Index\n- **Kind:** spec\n## Agent Index\n- **Status:** active\n"
    span = agent_index_span(doc)
    assert span is not None
    start, end = span
    assert start <= end, f"span inverted: {span}"
    assert span == (1, 2)


def test_agent_index_span_two_headings_second_empty() -> None:
    doc = "## Agent Index\n- **Kind:** spec\n## Agent Index\n"
    span = agent_index_span(doc)
    assert span == (1, 2)
