---
Status: active
Owner: agent-practice-docs
Created: 2026-06-26
Last verified: 2026-12-18
Kind: process
Level: I1
---

# Issues

Read an issue’s Resolution and later [project state](../context/current-state.md) before taking action. A source repair and verification of an installed consumer can occur at different points.

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-18
- **Read when:** filing a bug / defect / investigation report, or looking up an
  open issue's status, evidence, or resolution.
- **Search terms:** issues folder, bug report, defect report, issue template,
  issue lifecycle, kind issue.

## Purpose

`docs/issues/` holds **governed, evidence-bearing issue reports** — bugs, silent
failures, regressions, and investigations that need a durable, citable record
(not a throwaway chat summary). Each report is an agent-practice-docs node so it is
retrievable (`agent_practice_docs_search`), linkable from specs/plans/context, and carried in
the repo rather than in per-machine harness memory.

For requested capabilities that are not defects, use the sibling
[feature request convention](../feature-requests/README.md) instead. Feature
requests still use `Kind: issue`, but their template centers user need,
acceptance criteria, constraints, and handoff into a spec or plan.

This is a **repo-agnostic convention**: it does not depend on agent-practice-docs itself and
can be copied into any agent-practice-docs-governed repo (e.g. `agentic-docs-maintainer`). The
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
- **Issue state vs governed status:** the agent-practice-docs lifecycle is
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
- **Stage + reindex:** Stage the authored patch. Then run `agent-practice-docs reindex` and
  `agent-practice-docs check --strict` in the same turn. A new `dangling` blocks completion.
  Git mode includes unignored, untracked docs by default. When `index_untracked = false`,
  a new doc must be staged before discovery. Staging remains the authoring rule.

## Recommended structure

Summary · Impact · Environment/versions · Evidence (reproduction & diagnosis,
with commands/output) · Root-cause hypotheses (ranked) · Defects to fix ·
Recommended next steps · What is NOT broken (scopes the fix) · Resolution.

Lead with the **smallest decisive evidence**, separate **observation** from
**hypothesis**, and always include a **What is NOT broken** section so a reader
can scope the fix without re-deriving it. See `TEMPLATE.md` (in this folder).

## Open issues

These reports remain open until their own acceptance and deployment requirements are proved.
A source repair does not establish that an installed consumer loaded the new behavior.

- [2026-11-25 — the installed agent-practice-docs loses writing sessions outside `/mnt/work`](2026-11-25-sandboxed-prepare-loses-sessions-outside-mnt-work.md)
  (`active` / **Open**, High) — `writing prepare` exited 0 for a session folder the sandbox throws away.
  Source now refuses paths outside `AGENT_PRACTICE_DOCS_VISIBLE_ROOTS` (`cf8207f`). Installed launcher
  acceptance in shared-devtools remains open.
- [2026-10-12 — local-desktop agent-practice-docs setup](2026-10-12-local-desktop-agent-practice-docs-setup.md)
  (`active` / **Open**, Medium) — Household ranked-search diagnosis, remaining consumer checks,
  and new-release rollout remain open. Fresh installed Claude plugin discovery and hybrid fixture
  retrieval passed. The duplicate standalone binding was removed after verification. The sibling-link
  policy is decided. Installed parser and opener acceptance remain separate.
- [2026-08-29 — Codex agents miss deferred agent-practice-docs tools, and worktree semantic indexing never
  commits a vector](2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md)
  (`active` / **Open**, High) — Version 0.10.0 shipped the discovery, busy-response, grouped
  vector-commit, and search-envelope changes. Original fresh-session and fresh-worktree acceptance
  remains in the [spec resolution](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md#resolution).
  Reviewed production-sized failure tests are in isolated integration. Final serial testing is pending.
- [2026-08-01 — The legacy host bridge blocks repository writes](2026-08-01-host-bridge-read-only-mount-breaks-mutating-tools.md)
  (`active` / **Open**, High) — The recorded 0.9.1 bridge mounted repositories read-only and
  returned raw errno failures. Native fixture mutations pass. Legacy consumer migration, updater
  replacement, actionable bridge errors, and complete mutator coverage remain open.

## Resolved issues

These five reports were retired in place on 2026-12-18. Other documents still link to them, so
each keeps its full report with a `## Resolution` that names the fix and the check.

- [2026-11-24 — the parser slugs raw heading source](2026-11-24-parser-slugs-raw-heading-source.md)
  (`retired` / Resolved, Medium) — fixed in `cb88f9c`; headings are slugged from rendered text.
- [2026-11-24 — the parser skips HTML links and encoded fragments](2026-11-24-parser-skips-html-links-and-encoded-fragments.md)
  (`retired` / Resolved, Medium) — fixed in `cb88f9c` and `4fbd10a`.
- [2026-11-24 — self-links produce no edge](2026-11-24-self-links-produce-no-edge.md)
  (`retired` / Resolved, Low) — fixed in `cb88f9c`; a broken self-link is reported as `dangling`.
- [2026-08-27 — `writing standard --scope doc` returns a different shape on CLI than MCP](2026-08-27-writing-scope-doc-shapes-diverge-across-cli-and-mcp.md)
  (`retired` / Resolved, Medium) — fixed in `ecd9f34`; both surfaces use `doc_standard_payload`.
- [2026-08-27 — doc-retirer tombstones share one heading](2026-08-27-doc-retirer-tombstone-format-breaks-heading-retrieval.md)
  (`retired` / Resolved, Medium) — fixed in `ecd9f34`; each entry is `### <date> Retired: <path>`.

The installed 0.15.1 runtime contains all five fixes, checked on 2026-12-18.

The reports below were removed once their durable behavior was written into an
architecture doc. The one-line record stays here, the full tombstone is in
[`../context/decisions.md`](../context/decisions.md), and the original report
stays in git history. That is why these entries carry no link.

- **2026-08-13 — Append-only decisions guidance contradicted the `decision` kind**
  (Resolved, Medium) — all four defects fixed across `5ee0c8b`, `d3f9d85` and
  `b87b5b9`. `context-curator`, the scaffolded stub, this repo's `AGENT-PRACTICE-DOCS.md`
  and `doc-retirer` all describe supersession instead of forbidding any edit, and
  `_APPEND_ONLY_CONTEXT_DOCS` is renamed. The single-file log is not legacy: both
  mechanisms stay and supersession is what promotes an entry into
  `docs/decisions/`. `agent-practice-docs new` now scaffolds `decision` and `issue`.
- **2026-07-01 — doc-retirer apply corrupted spliced lines and half-flipped
  status** (Resolved, Medium) — keep-in-place retirement apply corrupted a
  retained doc's Agent Index via stale byte offsets, flipped status in the Agent
  Index bullet only (manufacturing a `field_conflict`), errored on bare
  no-replacement requests that planned clean, and rewrote archive and provenance
  links that never dangled. Hand-corrected in `b9186dc`, fixed in `b87b5b9`. The
  resulting rules are in
  [governance & lifecycle engines](../architecture/lifecycle-engines.md).
- **2026-07-14 — Link resolution probed absolute targets outside the repo**
  (Resolved, Low) — `_norm_join` now treats a leading `/` as repo-root-relative,
  and `_resolve_doc_link` uses `is_file()` so a directory no longer resolves.
  Fixed in `09fa7d8`; described in
  [governance & lifecycle engines](../architecture/lifecycle-engines.md).
- **2026-06-27 — `using-agent-practice-docs` had no fallback when `AGENT-PRACTICE-DOCS.md` is absent**
  (Resolved, Medium) — the skill now degrades to `agent-practice-docs.toml` plus the
  delegating host file, and to this README and `TEMPLATE.md` for authoring shape.
  Fixed in `5ee0c8b`. The issue's claim that this repo has no root `AGENT-PRACTICE-DOCS.md`
  was false.
- **2026-06-27 — `agent-practice-docs check` rebuilt the whole index every CLI run**
  (Resolved, Medium) — roughly 7–8s of fixed cost per run plus a large advisory
  baseline slowed orchestrated review loops. Resolved 2026-06-30 by
  reference-scan gating and the incremental parse-cache build, described in
  [discovery & indexing](../architecture/discovery-indexing.md)
  § Check performance; the orchestrator guidance is in `AGENT-PRACTICE-DOCS.md`.
- **2026-06-26 — Semantic search silently fell back to lexical** (Resolved, High)
  — the root cause was empty-chunk embedding poisoning vector KNN, not a lexical
  fallback, masked by a blind and destructive `agent_practice_docs_status`. Fixed in
  `chunk.py` (`12cde98`) plus the diagnosability changes, shipped in v0.5.4 and
  described in
  [retrieval & semantic stack](../architecture/retrieval-semantic.md).
