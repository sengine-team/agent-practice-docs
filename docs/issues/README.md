---
Status: active
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: process
Level: I1
---

# Issues

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-26
- **Read when:** filing a bug / defect / investigation report, or looking up an
  open issue's status, evidence, or resolution.
- **Search terms:** issues folder, bug report, defect report, issue template,
  issue lifecycle, kind issue.

## Purpose

`docs/issues/` holds **governed, evidence-bearing issue reports** — bugs, silent
failures, regressions, and investigations that need a durable, citable record
(not a throwaway chat summary). Each report is a docgraph node so it is
retrievable (`docgraph_search`), linkable from specs/plans/context, and carried in
the repo rather than in per-machine harness memory.

For requested capabilities that are not defects, use the sibling
[feature request convention](../feature-requests/README.md) instead. Feature
requests still use `Kind: issue`, but their template centers user need,
acceptance criteria, constraints, and handoff into a spec or plan.

This is a **repo-agnostic convention**: it does not depend on docgraph itself and
can be copied into any docgraph-governed repo (e.g. `agentic-docs-maintainer`). The
`TEMPLATE.md` in this folder is the example to copy.

## Convention

- **Location:** `docs/issues/`
- **Filename:** `YYYY-MM-DD-short-slug.md` (creation date + a terse kebab slug).
- **Metadata:** YAML frontmatter **and** a matching `## Agent Index` block
  (`convention = "agent-index"`). Keep frontmatter `Status:` and Agent Index
  `Status:` identical — a mismatch trips a `field_conflict` (→ `status-reconciler`).
  - `Kind: issue`
  - `Level:` informational scope — `I1` repo-wide, `I2` narrow/local.
  - `Status:` governed lifecycle, **not** the issue's open/closed state (see below).
- **Issue state vs governed status:** the docgraph lifecycle is
  `draft → active → implemented → retired`. Express the *issue's* resolution state
  as a separate **`Resolution:`** line in the Agent Index (`Open` / `Resolved` /
  `Won't fix` / `Duplicate`) and a final `## Resolution` section. Map the governed
  `Status:` like so:
  - **Open** → `Status: active` (a live, current-truth description of a real problem).
  - **Resolved / Won't fix / Duplicate** → `Status: retired`, routed through
    `doc-retirer`, with the resolving commit/spec linked in `## Resolution`.
- **Link it (no orphans):** reference every new issue from a governed doc — by
  default an **Open issues** bullet in [`../context/intent-map.md`](../context/intent-map.md),
  or a Risk in [`../context/current-state.md`](../context/current-state.md). This
  `README` links the live issues below, which also satisfies the no-orphan rule.
- **Stage + reindex:** under `mode = "git"` a new doc is invisible until
  `git add`ed; stage it, then `docgraph reindex` and `docgraph check --strict`
  the same turn (a new `dangling` blocks completion).

## Recommended structure

Summary · Impact · Environment/versions · Evidence (reproduction & diagnosis,
with commands/output) · Root-cause hypotheses (ranked) · Defects to fix ·
Recommended next steps · What is NOT broken (scopes the fix) · Resolution.

Lead with the **smallest decisive evidence**, separate **observation** from
**hypothesis**, and always include a **What is NOT broken** section so a reader
can scope the fix without re-deriving it. See `TEMPLATE.md` (in this folder).

## Open issues

- [2026-08-13 — Append-only decisions guidance contradicts the `decision` kind](2026-08-13-decisions-append-only-guidance-contradicts-decision-kind.md)
  (`active` / **Open**, Medium) — `context-curator` and the `DOCGRAPH.md` scaffold
  tell consuming repos that `docs/context/decisions.md` is append-only and must
  never be edited, while this repo itself uses `docs/decisions/` with a
  `Supersedes / Superseded-by` section. Agents consequently refuse to retire a
  superseded decision.
- [2026-07-01 — doc-retirer apply corrupts spliced lines and half-flips status](2026-07-01-doc-retirer-apply-defects.md)
  (`active` / **Open**, Medium) — keep-in-place retirement apply corrupted a
  retained doc's Agent Index via stale byte offsets, flipped status in the
  Agent Index bullet only (manufacturing a `field_conflict`), errored on
  bare no-replacement requests that planned clean, and rewrote archive/
  provenance links that never dangled. Hand-corrected in `b9186dc`.
- [2026-06-26 — Semantic search silently falls back to lexical](2026-06-26-semantic-search-falls-back-to-lexical.md)
  (`active` / **Open**, High) — `[semantic]` index is fully built on disk (283
  bge-m3 vectors) but the server serves lexical-only with `embeddings_available:
  false` and `semantic_error: null`. Distinct from the working v0.5.3 cold-start fix.
- [2026-06-27 — `using-docgraph` has no fallback when `DOCGRAPH.md` is absent](2026-06-27-using-docgraph-no-fallback-when-docgraph-md-absent.md)
  (`active` / **Open**, Medium) — the skill's rule-loading steps key on `DOCGRAPH.md`,
  which this repo lacks; they silently no-op with no redirect to the real rule source
  (`docgraph.toml` + `AGENTS.md`/`CLAUDE.md` + issues README/TEMPLATE).

## Resolved issues

- _None yet._
