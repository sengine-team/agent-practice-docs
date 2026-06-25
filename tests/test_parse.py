from docgraph.parse import parse_markdown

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
- **Search terms:** migration, docgraph
"""
    )
    assert d.agent_index is not None
    assert "last_verified" in d.agent_index
    assert d.agent_index.get("last_verified") == "2026-06-24"
    assert d.agent_index.get("search_terms") == "migration, docgraph"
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
