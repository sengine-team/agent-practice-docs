---
Status: active
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-08-28
Kind: process
Level: I1
---

# Issues

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-08-28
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

- [2026-10-12 — local-desktop docgraph setup](2026-10-12-local-desktop-docgraph-setup.md)
  (`active` / **Open**, Medium) — complete Claude fresh-session verification, diagnose household
  ranked-search latency, and resolve the policy for links to sibling repositories.
  Workflow plugin installation is complete.
- [2026-08-29 — Codex agents miss deferred docgraph tools, and worktree semantic indexing never
  commits a vector](2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md)
  (`active` / **Open**, High) — `using-docgraph` tells Codex to run `tool_search`, which the observed
  host does not expose, so agents drop to the CLI. Separately, `CLIENT_REQUEST_TIMEOUT_SEC = 30.0`
  collides with the daemon's own `EMBED_LOADER_WAIT_SEC = 300.0`, and `hybrid._index_locked` embeds
  the whole corpus in one all-or-nothing call, so one timeout holds a worktree at zero vectors
  forever.
- [2026-08-27 — `writing standard --scope doc` returns a different shape on CLI than MCP](2026-08-27-writing-scope-doc-shapes-diverge-across-cli-and-mcp.md)
  (`active` / **Open**, Medium) — the addendum is folded into `body` on the CLI and
  separate over MCP, the freeze summary is `freeze_contract` (list) on one and
  `active_region_kinds` (dict) on the other, and `active_region_kinds` is a list
  from `writing frozen-regions`. MCP/CLI parity is this repo's tested release
  contract and the writing surfaces were never brought under it.
- [2026-08-27 — doc-retirer tombstones share one heading, so section retrieval cannot address them](2026-08-27-doc-retirer-tombstone-format-breaks-heading-retrieval.md)
  (`active` / **Open**, Medium) — `_append_decision` writes one `## <date> Doc
  Retirement` block per retired document, so a nine-document sweep leaves nine
  identical H2 headings. `get_doc(body_mode="section", heading=...)` cannot pick
  one of them, and the level and title contradict the log's own `###` convention.
  No content is lost and `check --strict` reports nothing, which is why it went
  unnoticed.
- [2026-08-01 — The host bridge mounts the repo read-only, so mutating tools fail](2026-08-01-host-bridge-read-only-mount-breaks-mutating-tools.md)
  (`active` / **Open**, High) — `docgraph-host-bridge` bind-mounts the repository
  read-only, so `handoff retire`, `handoff prune`, `cleanup`, and `doc-retirer apply`
  all fail with a raw `OSError: [Errno 30]` naming a path the caller can write from
  their own shell. Nothing says the mount is read-only.
## Resolved issues

A resolved report is removed once its durable behavior is written into an
architecture doc. The one-line record stays here, the full tombstone is in
[`../context/decisions.md`](../context/decisions.md), and the original report
stays in git history. That is why these entries carry no link.

- **2026-08-13 — Append-only decisions guidance contradicted the `decision` kind**
  (Resolved, Medium) — all four defects fixed across `5ee0c8b`, `d3f9d85` and
  `b87b5b9`. `context-curator`, the scaffolded stub, this repo's `DOCGRAPH.md`
  and `doc-retirer` all describe supersession instead of forbidding any edit, and
  `_APPEND_ONLY_CONTEXT_DOCS` is renamed. The single-file log is not legacy: both
  mechanisms stay and supersession is what promotes an entry into
  `docs/decisions/`. `docgraph new` now scaffolds `decision` and `issue`.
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
- **2026-06-27 — `using-docgraph` had no fallback when `DOCGRAPH.md` is absent**
  (Resolved, Medium) — the skill now degrades to `docgraph.toml` plus the
  delegating host file, and to this README and `TEMPLATE.md` for authoring shape.
  Fixed in `5ee0c8b`. The issue's claim that this repo has no root `DOCGRAPH.md`
  was false.
- **2026-06-27 — `docgraph check` rebuilt the whole index every CLI run**
  (Resolved, Medium) — roughly 7–8s of fixed cost per run plus a large advisory
  baseline slowed orchestrated review loops. Resolved 2026-06-30 by
  reference-scan gating and the incremental parse-cache build, described in
  [discovery & indexing](../architecture/discovery-indexing.md)
  § Check performance; the orchestrator guidance is in `DOCGRAPH.md`.
- **2026-06-26 — Semantic search silently fell back to lexical** (Resolved, High)
  — the root cause was empty-chunk embedding poisoning vector KNN, not a lexical
  fallback, masked by a blind and destructive `docgraph_status`. Fixed in
  `chunk.py` (`12cde98`) plus the diagnosability changes, shipped in v0.5.4 and
  described in
  [retrieval & semantic stack](../architecture/retrieval-semantic.md).
