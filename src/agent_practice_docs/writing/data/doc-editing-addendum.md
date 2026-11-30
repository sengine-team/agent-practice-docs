---
title: Doc-Editing Addendum
standard_version: 1
---

# Doc-Editing Addendum

When the communication standard is applied to a repository document, two doc-scope rules bind on
top of it: the freeze contract and the fact-preservation ledger. Both exist because a document is
read by tools as well as people, and an edit must not break what a tool parses.

## The freeze contract

Machine-consumed regions are frozen byte-for-byte during an edit. An edit may rewrite prose freely,
but it leaves these regions exactly as it found them, down to the byte:

- **Frontmatter.** The YAML block between the opening and closing `---` fences.
- **The Agent Index.** The `## Agent Index` block and its field bullets.
- **Required and linked headings.** The heading line of any section a project requires, and the
  heading line of any section another document links to by slug. The freeze covers the heading line
  only, never the prose beneath it — that prose is exactly what the edit exists to improve.

Freeze the region before applying any readability change, and verify after the edit that each frozen
region is unchanged. A changed byte in a frozen region is an edit failure, not a stylistic choice.

## The fact-preservation ledger

Every fact in the source survives the edit. Before presenting an edited document, account for each
claim, quantity, named entity, and stated condition or qualifier in the original and confirm it
still appears with its precision intact. This ledger is the doc-scope form of "Fidelity wins": the
edit changes how the content reads, never which facts it states.
