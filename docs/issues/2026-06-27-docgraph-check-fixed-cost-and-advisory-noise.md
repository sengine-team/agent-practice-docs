---
Status: retired
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-06-30
Kind: issue
Level: I1
---

# `docgraph check` rebuilds the whole index every CLI run (~7–8s fixed cost) and ships a large advisory baseline that slows orchestrated review loops

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Resolution:** Resolved (2026-06-30)
- **Severity:** Medium — no correctness/gate failure; fixed cost + signal-to-noise
  in subagent-orchestrated workflows.
- **Affected version:** `docgraph-mcp` current (post-`v0.5.4`), measured via
  `uvx --from /workspaces/agentic-docs-maintainer/docgraph-mcp docgraph …` in the StoryIR
  worktree (~424 docs / ~1,859 edges).
- **Read when:** `docgraph check` feels slow in a large repo, a review subagent
  times out around the check, or you are deciding whether the advisory backlog
  needs clearing vs suppressing.
- **Search terms:** docgraph check slow, reindex every run, no CLI cache,
  reference scan, advisory baseline, 328KB json, check fixed cost, baseline,
  summary, orchestrator check, subagent review timeout, mtime incremental.
- **Relates to:** [docgraph engine architecture](../architecture/docgraph-engine.md)
  § Governance & lifecycle engines; [intent-map](../context/intent-map.md) § Open
  issues. (Filed under `Kind: issue`, which is not yet a first-class kind — it
  coerces to `None` with a parse-warning today; making it first-class is P2 of the
  doc-templates spec
  (`docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`, on branch
  `docs/spec-doc-templates`), another live instance of that gap.)

## Summary

`docgraph check` **rebuilds the entire corpus index from scratch on every CLI
invocation** — there is no CLI cache; the mtime-gating that would skip an unchanged
rebuild exists only in the long-lived MCP server, not the CLI. In a 400+-doc repo
that fixed cost is ~7–8s, dominated by per-doc markdown parsing and a repo-wide scan
that re-reads every non-markdown source file — **not** by the ~677 pre-existing
advisories. The advisories are a separate signal-to-noise/payload problem and block
no gate. The user-visible "docgraph is slow" framing was a mis-attribution: the
dominant *session* cost was the review **subagent loop** (spawn → reason → report,
exceeding a 120s window) re-running `check`, atop the ~7–8s command.

## Impact

- Every `check` in a 400+-doc repo pays ~7–8s; re-running it per review subagent
  multiplies that by the fan-out, even when nothing changed.
- The repo-wide reference scan re-reads *all* source files (`.py/.ts/.json/…`) each
  run — multiple seconds in a source-heavy app repo — purely to feed advisory
  `orphan` detection that error/strict runs don't use.
- ~328KB JSON / ~677 advisories force consumers to filter (`| rg …`) for signal.
- No correctness/CI impact: advisories pass `--strict`; the completion gate only
  blocks on *new* `dangling`.

## Environment / versions

```
repo under test:  StoryIR worktree (~424 docs, ~1,859 edges, ~677 advisory issues)
docgraph:         current main / post-v0.5.4, via uvx --from /workspaces/agentic-docs-maintainer/docgraph-mcp docgraph
measured:         docgraph check --advisory --json --limit 2000  → ~6.9s
                  docgraph status                                  → ~7.8s
                  docgraph check … | rg storyir…                   → ~8.1s
                  placeholder rg                                   → ~0.004s
profiled on this repo (16 docs): full CLI ~0.40s; build_index ~232ms
```

## Evidence

### 1. CONFIRMED: `check` reindexes from scratch every run; no CLI cache

```
cli.py:686   check → _load(repo, semantic=False) → build_index(...)   # unconditional
cli.py:58-62 _load builds a fresh Index every process; no reuse
backend.py:60-74  build does DELETE FROM docs + executemany(all bodies)  # full rebuild
server.py:134-156 _ensure_fresh/_ensure_graph_fresh  # mtime-gating lives ONLY here (server)
indexer.py:420    current_mtimes (st_mtime+st_size)  # the change-signal already exists, CLI ignores it
```
The CLI is a fresh process per run with no in-memory `Index`, and `build_index`
always does a full rebuild. The mtime signal that would let an unchanged corpus
skip the rebuild is computed but used only by the long-lived server.

### 2. CONFIRMED phase breakdown (profiled; scales with corpus, not query)

| Phase | code | scales with |
|---|---|---|
| `parse_markdown` × docs (~4.8 ms/doc → **~2s at 424**) | `indexer.py:318` | #docs |
| **repo-wide non-md reference scan, reads every source file** (~1.2 ms/file) | `references.py:83-113`, `indexer.py:368` | **#source files** (prime suspect in app repos) |
| FTS5 rebuild (`DELETE FROM docs` + reinsert all bodies) | `backend.py:58-74` | #docs |
| JSON serialize (328KB @ 677 issues) | `cli.py:757` | payload |
| check eval (`list_issues`) | `checks.py:21` | small |

`rg` at 0.004s vs `check` at 7–8s confirms the cost is corpus processing, not the
predicates. **Torch confirmed absent** on the check path (lexical-only branch
`indexer.py:406-408`; `embed`/`torch`/`sentence_transformers`/`hybrid` not in
`sys.modules` after a build).

### 3. CONFIRMED: the reference scan is dead work for error/strict runs

Reference-source edges are emitted `resolved=True` only (`indexer.py:362-385`); they
can **never** produce a `dangling`/error finding — they feed only advisory `orphan`
(inbound-link) detection. So a `--strict` / `--types dangling` run pays the
multi-second repo-wide source scan for zero gating value.

### 4. CONFIRMED: advisories block no gate; suppression already exists

```
cli.py:716   blocking_in_strict = severity == "error"          # only errors block --strict
checks.py:54,71,173  legacy_unverified / orphan / field_conflict severity="advisory"
completion_gate.py:40  _BLOCKING_TYPES = {"dangling"}           # gate blocks only on NEW dangling
issues.py:149,168-190  write_baseline / classify_baseline       # --update-baseline then --baseline = only-new
```

## Root cause

**Two co-primary, independent causes:**

1. **No incremental CLI check (the fixed cost).** Every `check` does a full
   `build_index` — re-parse all docs + repo-wide source scan + FTS rebuild — with no
   mtime-gated reuse, despite `current_mtimes` already providing the change-signal.
   The repo-wide reference scan is the largest avoidable slice in source-heavy repos
   and is pure dead work for error/strict runs.
2. **Advisory baseline noise (the signal/payload cost).** ~677 advisories ship in
   every run's 328KB JSON. They block nothing, but they bury new regressions unless
   a baseline is adopted, and they represent real metadata debt
   (`legacy_unverified`/`field_conflict`/`orphan`) that should be cleared, not only
   hidden.

The session-level "slow" perception was a **third, dominant cause outside docgraph**:
review subagents re-running the full `check` instead of being handed the
controller's evidence.

## Root-cause hypotheses

The causes are confirmed rather than open hypotheses (see § Root cause above):
two co-primary, independent causes — no incremental CLI check (a full
`build_index` every run) and advisory baseline noise — plus a dominant
session-level cause outside docgraph, review subagents re-running the full
`check`. All three were verified by profiling.

## Defects to fix

1. **No mtime-gated incremental CLI build** — add cache reuse of `.docgraph/index.db`
   keyed by `current_mtimes` (parity with the server's `_ensure_graph_fresh`), and
   re-parse/re-scan only changed files instead of `DELETE FROM docs` + full reinsert.
   Turns a no-change `check` from ~8s into sub-second. (Primary.)
2. **Reference scan not gated by need** — skip `discover_reference_sources` /
   `scan_reference_source` when the requested `--types`/`--strict` cannot use
   `referred_by` edges (they only feed advisory `orphan`). Best win×effort code change.
3. **No adopted baseline in large repos** — no guidance/default to `--update-baseline`
   once then `--baseline` thereafter, so advisory noise is on-by-default.
4. **Orchestrator usage pattern** — review subagents re-run the full `check` instead
   of consuming the controller's evidence (the dominant real-world cost). Fixed by
   guidance, not engine code (DOCGRAPH.md + `using-docgraph`).

## Next steps

1. **Today, zero code:** tighten `reference_exclude` / narrow `roots` in
   `docgraph.toml` (the repo-wide source scan is the dominant non-doc cost); use
   `--summary` / `--types` to shrink the 328KB payload; adopt a baseline
   (`docgraph check --update-baseline .docgraph/baseline.json` once, then
   `--baseline …`) so only *new* issues surface. (`--limit` only truncates display,
   not compute.)
2. **Orchestrator guidance (immediate):** controller runs `check` once and passes the
   evidence to review subagents; subagents inspect the diff/content and only re-run
   `check` with a stated reason; prefer `--summary`/narrow `--repo`. Captured in
   DOCGRAPH.md + `using-docgraph`.
3. **Code fixes (spec a follow-up):** defect 2 (gate the reference scan) first — small,
   high-value; then defect 1 (mtime-gated incremental build) — larger, biggest win
   for repeated runs.
4. **Clear, don't only suppress:** schedule incremental clearing of `legacy_unverified`
   / `field_conflict` / genuine `orphan`s via context-curator / status-reconciler /
   doc-migrator so the baseline shrinks rather than ossifies.

## What is NOT broken (to scope the fix)

- **No gate/correctness failure.** Advisories pass `--strict` (only `error` blocks,
  `cli.py:716`); the completion gate blocks only on new `dangling`
  (`completion_gate.py:40`). The 677 are non-blocking.
- **The semantic stack is not involved.** `check` is lexical-only; no torch import on
  the path (verified absent from `sys.modules`). Not an embedding/daemon cost.
- **`--baseline`/`--summary`/`--types` already exist** — the suppression tooling is
  present; the gaps are adoption + caching + scan-gating, not missing features.
- **The original "docgraph is slow" framing was a mis-attribution** — the dominant
  cost was the review *subagent loop* re-running a moderate ~7–8s command.

## Resolution

**Resolved (2026-06-30).** Root cause confirmed by profiling (see § Evidence). The
interim mitigation (baseline + reference_exclude/roots + orchestrator
run-once-pass-evidence) shipped as guidance; the code fixes then landed: the
repo-wide reference scan is now gated (`reference_edges` flag /
`docgraph check --blocking-only` skip it for error-only runs) and the CLI build is
incremental (raw-parse cache + full re-derivation, equivalence-tested). The
durable behavior now lives in
[docgraph engine architecture](../architecture/discovery-indexing.md)
§ Check performance: reference-scan gating & incremental build. The design spec and
P1/P2 plans that produced it were promoted there and retired (see
[decisions](../context/decisions.md) § Doc Retirement).
