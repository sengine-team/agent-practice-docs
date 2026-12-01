---
Status: active
Owner: agent-practice-docs
Created: 2026-11-24
Last verified: 2026-11-24
Kind: issue
Level: I1
---

# Self-links produce no edge, so a broken self-link is never reported

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-24
- **Resolution:** Open
- **Severity:** Low — broken same-document links go unreported
- **Affected version:** agent-practice-docs 0.11.x on branch `writing-engine` (commit `cb95864`)
- **Read when:** a `[text](#slug)` link to a heading in the same document is never checked, or
  you are changing how the indexer builds edges.
- **Search terms:** self-link, same-document link, fragment-only link, dangling, no edge,
  parse_markdown, indexer
- **Relates to:** [writing standard and freeze contract](../architecture/writing-standard.md)

## Summary

A link with only a fragment, such as `[x](#no-such-heading)`, points into the same document.
`parse_markdown` records it with an empty target, and the indexer builds no edge for it. A
broken self-link therefore never reaches the `dangling` check.

## Impact

- A misspelled or stale same-document link passes `agent-practice-docs check --strict`.
- The writing engine does see these links. It freezes a heading that its own document links to,
  and `writing verify` warns when such a heading is renamed. The gap is only in the index.

## Environment / versions

```
agentic-docs 0.11.x, dev build (uv run agentic-docs), branch writing-engine at cb95864
Scratch git repo with two documents under docs/ that have frontmatter and an Agent Index
```

## Evidence

### 1. A broken self-link passes

`docs/a.md` holds the line `[broken self link](#no-such-heading)` and has no such heading.
`docs/b.md` links to `a.md`, so `a.md` is not an orphan.

```text
$ uv run agentic-docs check
ADVISORY orphan docs/b.md no inbound links
```

No `dangling` issue appears for `docs/a.md`. The parser does list the link:

```text
>>> [(l.target, l.anchor) for l in parse_markdown(text).links]
[('', 'no-such-heading')]
```

## Root-cause hypotheses

1. **(Most likely) An empty target is skipped when edges are built.** There is no document to
   resolve, so the indexer drops the link before it checks the fragment against the document's
   own headings.

## Defects to fix

1. **Resolve an empty target to the document itself** and check its fragment against that
   document's headings. (Primary)

## Next steps

1. Add an indexer test with the example above.
2. Run `agent-practice-docs check --strict` on this repo and review the new `dangling` findings.

## What is NOT broken (to scope the fix)

- Links to other documents with a fragment resolve as before.
- The parser output is correct. The loss happens after parsing.

## Resolution

_Open._ When fixed: set frontmatter and Agent Index `Status: retired`, add the resolving
commit or spec link here, move the README pointer to "Resolved", and route the retirement
through `doc-retirer`.
