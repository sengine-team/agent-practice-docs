from agent_practice_docs.core.parse import parse_markdown

DOC = """# Title Here

See [other](other.md#section-two) and an image ![x](img.png).
A [ref link][r] too. Visit [site](https://example.com).

```python
this is code: [not a link](nope.md)
```

[r]: refstyle.md

## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** I1
"""

YAML_DOC = """---
Status: active
Owner: CT
Created: 2026-06-24
Last verified: 2026-06-24
Kind: process
Level: I1
---
# Yaml metadata
"""


def test_title_and_counts():
    d = parse_markdown(DOC)
    assert d.title == "Title Here"
    assert d.line_count > 0


def test_links_exclude_code_fence_and_classify():
    d = parse_markdown(DOC)
    targets = {link.target for link in d.links}
    assert "other.md" in targets
    assert "refstyle.md" in targets
    assert "nope.md" not in targets  # inside code fence
    external = {link.target for link in d.links if link.is_external}
    assert "https://example.com" in external
    images = {link.target for link in d.links if link.is_image}
    assert "img.png" in images


def test_anchor_extracted():
    d = parse_markdown(DOC)
    other = next(link for link in d.links if link.target == "other.md")
    assert other.anchor == "section-two"


def test_agent_index_block_parsed():
    d = parse_markdown(DOC)
    assert d.agent_index == {"kind": "spec", "status": "active", "level": "I1"}


def test_yaml_metadata_block_parsed():
    d = parse_markdown(YAML_DOC)
    assert d.metadata == {
        "status": "active",
        "owner": "CT",
        "created": "2026-06-24",
        "last_verified": "2026-06-24",
        "kind": "process",
        "level": "I1",
    }
    assert d.agent_index is None


def test_agent_index_multiword_keys_are_normalized():
    d = parse_markdown(
        """# Multiword

## Agent Index
- **Kind:** spec
- **Status:** active
- **Last verified:** 2026-06-24
- **Search terms:** migration, agent-practice-docs
"""
    )
    assert d.agent_index is not None
    assert "last_verified" in d.agent_index
    assert d.agent_index.get("last_verified") == "2026-06-24"
    assert d.agent_index.get("search_terms") == "migration, agent-practice-docs"
    assert "last" not in d.agent_index
    assert "search" not in d.agent_index


def test_agent_index_heading_must_be_exact():
    d = parse_markdown(
        """# README

## Agent Index convention

- **Kind:** spec
- **Status:** active
"""
    )
    assert d.agent_index is None


def test_agent_index_ignores_fenced_examples():
    d = parse_markdown(
        """# Plan

```markdown
## Agent Index
- **Kind:** spec
- **Status:** active
```
"""
    )
    assert d.agent_index is None


def test_headings_have_line_levels_and_section_spans():
    d = parse_markdown("# A\n\n## B\n\n### C\n\n## D\n")
    headings = {h.text: h for h in d.headings}
    assert [h.text for h in d.headings] == ["A", "B", "C", "D"]
    assert headings["A"].level == 1
    assert headings["A"].line == 1
    assert headings["B"].level == 2
    assert headings["B"].line == 3
    assert headings["C"].level == 3
    assert headings["C"].line == 5
    assert headings["D"].level == 2
    assert headings["D"].line == 7
    # B's section includes nested C and ends where the next <= level heading (D) starts.
    assert headings["B"].end_line == headings["D"].line
    assert headings["C"].end_line == headings["D"].line
    # The last top-level heading runs to EOF (line_count + 1, exclusive).
    assert headings["D"].end_line == d.line_count + 1
    assert headings["A"].end_line == d.line_count + 1


def test_frontmatter_is_not_a_heading_and_metadata_survives():
    d = parse_markdown(YAML_DOC)
    # (a) headings[0] is the first real heading, not the junk frontmatter.
    assert d.headings, "expected at least one real heading"
    assert d.headings[0].text == "Yaml metadata"
    assert d.headings[0].slug == "yaml-metadata"
    assert d.headings[0].level == 1
    # (b) heading_slugs no longer carries the concatenated frontmatter junk entry.
    assert d.heading_slugs == ["yaml-metadata"]
    assert not any("status-active" in slug or "disposition" in slug for slug in d.heading_slugs)
    # _parse_metadata is independent of MarkdownIt and still returns the frontmatter.
    assert d.metadata == {
        "status": "active",
        "owner": "CT",
        "created": "2026-06-24",
        "last_verified": "2026-06-24",
        "kind": "process",
        "level": "I1",
    }


def test_doc_with_no_headings_has_empty_heading_lists():
    d = parse_markdown("just some prose with no headings at all\n")
    assert d.headings == []
    assert d.heading_slugs == []


def test_heading_text_preserves_inline_content_and_slug_matches_github_slug():
    from agent_practice_docs.core.slug import github_slug

    d = parse_markdown("# 1. Problem\n\n## Open Questions\n")
    first = d.headings[0]
    assert first.text == "1. Problem"
    assert first.slug == github_slug("1. Problem") == "1-problem"
    # heading_slugs and headings share the same slug values.
    assert [h.slug for h in d.headings] == d.heading_slugs


def test_agent_index_audience_field_captured():
    d = parse_markdown(
        """# Doc

## Agent Index

- **Kind:** plan
- **Audience:** how-to
"""
    )
    assert d.agent_index is not None
    assert d.agent_index.get("audience") == "how-to"


def test_frontmatter_audience_field_captured():
    d = parse_markdown("---\nStatus: active\nAudience: reference\n---\n# A\n")
    assert d.metadata is not None
    assert d.metadata.get("audience") == "reference"


def test_agent_index_audience_not_joined_with_adjacent_html_comment():
    # Template layout (Task 4): a non-indented HTML comment directly below the
    # field must NOT be swallowed into the value by continuation-line joining.
    d = parse_markdown(
        """# Plan

## Agent Index

- **Kind:** plan
- **Audience:** how-to
<!-- optional; values: reference|how-to|explanation|investigation|decision-record -->
- **Status:** active
"""
    )
    assert d.agent_index is not None
    assert d.agent_index.get("audience") == "how-to"


def test_agent_index_wrapped_field_value_joins_continuation_lines():
    d = parse_markdown(
        """# Plan

## Agent Index

- **Kind:** plan
- **Status:** active
- **Read when:** implementing or reviewing the D6 conformance-migration profile
  for `doc-migrator`; deciding when a repo may flip
  `required_section_live_status_severity` to `"error"`
- **Evidence:** `skills/doc-migrator/SKILL.md`; `src/agent_practice_docs/checks.py`
  (`workflow.missing_section` rule); `src/agent_practice_docs/config.py`
  (`required_section_live_status_severity`, `required_section_exclude`);
  `tests/test_workflow_checks.py`; `tests/test_skills_present.py`
"""
    )
    assert d.agent_index is not None
    assert d.agent_index.get("read_when") == (
        "implementing or reviewing the D6 conformance-migration profile "
        "for `doc-migrator`; deciding when a repo may flip "
        '`required_section_live_status_severity` to `"error"`'
    )
    evidence = d.agent_index.get("evidence")
    assert evidence is not None
    assert "`skills/doc-migrator/SKILL.md`" in evidence
    assert "`src/agent_practice_docs/config.py`" in evidence
    assert "`tests/test_workflow_checks.py`" in evidence
    assert "`tests/test_skills_present.py`" in evidence


def test_agent_index_single_line_fields_unaffected_by_wrapping_fix():
    d = parse_markdown(DOC)
    assert d.agent_index == {"kind": "spec", "status": "active", "level": "I1"}


def test_agent_index_wrapped_field_stops_at_next_bullet_and_blank_line():
    d = parse_markdown(
        """# Plan

## Agent Index

- **Evidence:** `a/b.py`
  continues here
- **Kind:** plan

Some prose after a blank line, not part of Agent Index.
"""
    )
    assert d.agent_index is not None
    assert d.agent_index.get("evidence") == "`a/b.py` continues here"
    assert d.agent_index.get("kind") == "plan"


def test_agent_index_stops_at_subsection_heading():
    d = parse_markdown(
        """# Decisions

## Agent Index

- **Kind:** spec
- **Status:** active
- **Last verified:** 2026-06-25

### 2026-06-25 Entry

- **Evidence:** x
- **Decision:** y
- **Context:** z
"""
    )
    assert d.agent_index is not None
    assert d.agent_index.get("kind") == "spec"
    assert d.agent_index.get("status") == "active"
    assert d.agent_index.get("last_verified") == "2026-06-25"
    assert "evidence" not in d.agent_index
    assert "decision" not in d.agent_index
    assert "context" not in d.agent_index


def test_rendered_heading_slugs_match_writing_and_keep_source_text() -> None:
    from agent_practice_docs.writing.check.inbound import heading_slugs

    text = "# See [the *guide*](guide.md)\n\n## See the guide\n\n## See the guide-1\n"
    parsed = parse_markdown(text)
    assert parsed.title == parsed.headings[0].text == "See [the *guide*](guide.md)"
    assert parsed.heading_slugs == ["see-the-guide", "see-the-guide-1", "see-the-guide-1-1"]
    assert heading_slugs(text.encode()) == dict(zip(parsed.heading_slugs, [1, 3, 5], strict=True))


def test_html_links_and_encoded_fragments() -> None:
    parsed = parse_markdown(
        'See <a HREF="caf%C3%A9.md#caf%C3%A9">the menu</a>.\n\n'
        '<div>\n<!-- <a href="hidden.md">hidden</a> -->\n'
        "<a href='#first&#45;item'>first item</a>\n</div>\n\n"
        '`<a href="example.md">example</a>`\n\n'
        "[encoded](menu.md#caf%C3%A9) [literal escape](menu.md#%252D)\n"
    )
    assert [(link.target, link.anchor, link.line) for link in parsed.links] == [
        ("caf%C3%A9.md", "café", 1),
        ("", "first-item", 5),
        ("menu.md", "café", 10),
        ("menu.md", "%2D", 10),
    ]


def test_windows_drive_links_are_not_classified_as_external() -> None:
    parsed = parse_markdown(
        "[backslash](<C:\\Users\\runner\\repo\\docs\\x.md#section>)\n"
        "[slash](<C:/Users/runner/repo/docs/x.md#section>)\n"
        "[uri](<file:///C:/Users/runner/repo/docs/x.md>)\n"
    )
    assert [(link.is_external, link.anchor) for link in parsed.links] == [
        (False, "section"),
        (False, "section"),
        (True, None),
    ]
