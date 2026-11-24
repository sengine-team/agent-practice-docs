---
Status: active
Owner: docgraph
Created: 2026-11-24
Last verified: 2026-11-24
Kind: issue
Level: I1
---

# The parser slugs a heading's raw source, so links to headings with links or emphasis resolve wrongly

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-24
- **Resolution:** Open
- **Severity:** Medium — a correct link is reported as dangling, and a wrong one passes
- **Affected version:** docgraph 0.11.x on branch `writing-engine` (commit `cb95864`)
- **Read when:** a `dangling` error names a link whose fragment matches the heading as a
  reader sees it, or a link to a heading that holds a link or emphasis passes unexpectedly.
- **Search terms:** dangling, heading slug, rendered text, raw heading source, inline link in
  heading, emphasis in heading, parse_markdown, SlugCounter
- **Relates to:** [writing standard and freeze contract](../architecture/writing-standard.md)

## Summary

`parse_markdown` slugs the raw source of a heading, not its rendered text. A heading such as
`## The [Guide](b.md) here` renders as "The Guide here", and GitHub and the writing checker
slug it as `the-guide-here`. docgraph slugs it as `the-guidebmd-here`. A link to the
rendered slug is reported as `dangling`, and a link to the raw-source slug passes. The
writing checker engine found this while porting its own slug rule.

## Impact

- A correct link to such a heading fails `docgraph check --strict`.
- A wrong link, written to match the raw source, passes and is broken on every renderer.
- The effect is limited to headings that hold links, code spans with markup, or emphasis.
  Plain headings slug the same under both rules.
- The writing checker engine is not affected. It slugs rendered text, so it freezes the
  heading that readers link to.

## Environment / versions

```
docgraph 0.11.x, dev build (uv run docgraph), branch writing-engine at cb95864
Scratch git repo with two documents under docs/, each with frontmatter and an Agent Index
```

## Evidence

### 1. The two slugs disagree

`docs/a.md` holds the heading `## The [Guide](b.md) here`. `docs/b.md` links to it twice:

```text
[good](a.md#the-guide-here) and [raw](a.md#the-guidebmd-here)
```

```text
$ uv run docgraph check
ERROR dangling docs/b.md -> a.md
$ uv run docgraph check --json   # the only issue
"line": 13        # the line that holds both links
```

Only one of the two links on line 13 is reported. Run alone, the link to `the-guide-here`
is the one reported, and the link to `the-guidebmd-here` passes. Parsing the heading directly shows which
slug docgraph assigned:

```text
>>> [(h.text, h.slug) for h in parse_markdown(text).headings]
('The [Guide](b.md) here', 'the-guidebmd-here')
```

The link to `the-guide-here` is the one that reader tools resolve, and docgraph reports it.
The link to `the-guidebmd-here` resolves in docgraph and fails everywhere else.

## Root-cause hypotheses

1. **(Most likely) The slug input is the inline token's raw content.** In
   `src/docgraph/parse.py`, `parse_markdown` calls `slugger.slug(inline.content)`. The
   `content` field of an inline token is the source text. Rendered text needs the child
   tokens of type `text` and `code_inline`, joined.

## Defects to fix

1. **Slug the rendered heading text** in `parse_markdown`, using the same rule as
   `docgraph.writing.inbound`. (Primary)
2. **Keep `ParsedHeading.text` as the raw source** if other code depends on it, and add the
   rendered text beside it.

## Next steps

1. Add a failing parser test with the heading above.
2. Move the slug rule to one shared function that the parser and the writing engine both call.
3. Run `docgraph reindex` on this repo and check that no existing link changes status.

## What is NOT broken (to scope the fix)

- Plain headings, and headings with only text or code spans, slug the same under both rules.
- Duplicate-heading numbering (`-1`, `-2`) behaves the same.
- The writing engine's own slugs, because it never used `parse_markdown` for them.

## Resolution

_Open._ When fixed: set frontmatter and Agent Index `Status: retired`, add the resolving
commit or spec link here, move the README pointer to "Resolved", and route the retirement
through `doc-retirer`.
