---
Status: retired
Owner: agent-practice-docs
Created: 2026-08-27
Last verified: 2026-12-18
Kind: issue
Level: I1
---

# doc-retirer writes one `## Doc Retirement` heading per retired doc, so a multi-doc sweep leaves duplicate headings that section retrieval cannot address

Current source emits a per-document H3 retirement entry. The [lifecycle reference](../architecture/lifecycle-engines.md#engines) describes the format and the two-document test. The installation statements below describe the October checkpoint.

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-12-18
- **Resolution:** Resolved
- **Severity:** Medium — no data loss, but a retired decision becomes unaddressable by heading and the log's own convention is broken
- **Affected version:** `agentic-docs-mcp 0.9.6`, `src/agent_practice_docs/doc_retire.py` `_append_decision`
- **Audience:** investigation
- **Read when:** a `get_doc(body_mode="section", heading=...)` call against `docs/context/decisions.md` returns the wrong entry, or a retirement sweep leaves the decisions log looking repetitive.
- **Search terms:** doc-retirer, tombstone, Doc Retirement, decisions.md, duplicate headings, section retrieval, heading slug, _append_decision, append_decision
- **Relates to:** [lifecycle engines](../architecture/lifecycle-engines.md)

## Summary

`_append_decision` writes each retirement as its own `## <date> Doc Retirement`
block. Retire nine documents in one plan and the log gains nine sibling H2
headings with identical text. Two things break. Heading-addressed retrieval
cannot pick one of them, because they share a slug. And the heading level and
title contradict the log's own convention, where every other entry is a `###`
with a distinct title.

Found on 2026-08-27 while running the first nine-document retirement sweep.

## Impact

- **A retired decision cannot be addressed by heading.** The read surface offers
  `get_doc(body_mode="section", heading=...)`, which is the documented way to
  pull one entry out of a long log without loading the whole file. Nine
  identical headings make that ambiguous, so the cheapest retrieval path stops
  working for exactly the entries a sweep just created.
- **The log contradicts itself.** Every hand-written entry is `### <date>
  <specific title>`. Engine-written ones are `## <date> Doc Retirement`. A reader
  scanning headings sees the engine's entries outrank the human's.
- Not silent, not lossy: the content is correct and complete, and every field
  the request carried is present.

## Environment / versions

```
agentic-docs-mcp 0.9.6, commit b9778ef
src/agentic_docs/doc_retire.py::_append_decision
repo under test: agentic-docs-mcp itself, worktree .worktrees/wt-sweep
command: agentic-docs doc-retirer apply --candidates-file <file> --plan-id <id> --yes
```

## Evidence

One plan retiring nine documents appended nine blocks of this shape, differing
only in the `Retired:`, `Decision:` and `Replacement:` lines:

```markdown
## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/specs/2026-07-11-cross-container-embed-daemon-sharing.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Shipped in 0.7.0. ...
- Retained evidence: `docs/architecture/retrieval-semantic.md`
```

The neighbouring hand-written entries in the same file use `###` and a distinct
title, for example `### 2026-08-12 Retired: Embed Daemon Request Framing
Implementation Plan`.

## Root-cause hypotheses

1. The format was designed when a plan retired one document at a time, so the
   duplicate-heading case never appeared. The nine-document sweep is the first
   time a single plan produced more than a couple of entries.
2. The heading level was chosen without reference to the target file's existing
   convention, which the engine does not read.

## Defects to fix

1. Give each tombstone a heading that identifies its subject, so the entries are
   distinguishable and addressable — the retired document's title or path is the
   obvious discriminator.
2. Match the heading level the log already uses for its entries, rather than
   outranking them.
3. Decide whether one plan should emit one grouped entry listing its documents,
   or one entry per document. Grouping matches how a sweep is actually reasoned
   about and is what a reader wants, but it changes the per-document
   addressability that fix 1 is trying to restore. Pick one deliberately.

## Next steps

- Reproduce with a two-document plan; one document is not enough to show it.
- Decide defect 3 before writing code, since fixes 1 and 2 depend on the answer.
- Do not rewrite the nine entries already in this repo's log by hand. They are a
  faithful record of what the engine produced, and they are the reproduction.

## What is NOT broken

- No content is lost. Every field the retirement request carried appears in the
  output, including `decision` and `residual_intent`.
- The tombstones written into the retired documents themselves are correct and
  are not duplicated.
- `agent-practice-docs check --strict` passes; this produces no finding of any kind, which
  is part of why it went unnoticed.

## Resolution

Resolved in `ecd9f34` (first released in v0.11.0). `src/agent_practice_docs/workflows/retire/rewrite.py` writes each entry as `### <date> Retired: <path>`, so every tombstone has its own addressable heading. The rule is in [governance and lifecycle engines](../architecture/lifecycle-engines.md). The installed runtime is 0.15.1, which contains the fix. Older `## <date> Doc Retirement` entries in the decisions log stay as written.
