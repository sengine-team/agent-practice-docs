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
