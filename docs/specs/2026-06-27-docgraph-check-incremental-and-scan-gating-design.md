---
Status: draft
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-06-27
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: docs/architecture/docgraph-engine.md
Disposition: Open — design to cut `docgraph check` CLI fixed cost via reference-scan gating (P1) and an mtime-gated incremental CLI build (P2).
---

# Faster `docgraph check`: Reference-Scan Gating & Incremental CLI Build — Design

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-06-27
- **Read when:** `docgraph check` is slow in a large repo; implementing
  reference-scan gating or the incremental/cached CLI build; or changing
  `build_index`'s caller contract.
- **Search terms:** docgraph check speed, reference scan gating, blocking-only
  check, incremental build, mtime cache, current_mtimes, build_index
  reference_edges, orphan scan, parse cache, stale_since recompute, edge
  resolution.
- **Relates to:** [the check-cost issue](../issues/2026-06-27-docgraph-check-fixed-cost-and-advisory-noise.md)
  (the defect this fixes); [docgraph engine architecture](../architecture/docgraph-engine.md)
  § Repo-wide discovery & indexing and § Governance & lifecycle engines.
- **Evidence:** `src/docgraph/cli.py` (`_load` 58-62, `check` ~686);
  `src/docgraph/indexer.py` (`build_index` 300, reference-edge emission 374-385,
  `current_mtimes` 420-429, `stale_since` 117-119, `last_verified`/`git_mtime`
  114-115); `src/docgraph/references.py`
  (`discover_reference_sources` 54-80/`scan_reference_source`);
  `src/docgraph/graph.py` (`orphans` 62-66, `dangling` 59-60, `cycles` 71);
  `src/docgraph/checks.py` (`list_issues` 21-242, sort 241); `src/docgraph/issues.py`
  (content-hash IDs 42-52); `src/docgraph/backend.py` (FTS rebuild 58-74);
  `src/docgraph/server.py` (shared `self.index`, `_ensure_fresh` 141-156);
  `src/docgraph/infer.py` (`git_mtime` 21-33); `src/docgraph/discover.py` (170).

## Problem

[The check-cost issue](../issues/2026-06-27-docgraph-check-fixed-cost-and-advisory-noise.md)
establishes (profiler-confirmed) that `docgraph check` **rebuilds the entire corpus
index from scratch on every CLI run** — `check → _load → build_index`
(`cli.py:686,58-62`) with no cross-invocation cache; the mtime-gating that would
skip an unchanged rebuild exists only in the long-lived MCP server
(`server.py:150-156`). In a 400+-doc repo the ~7–8s fixed cost is dominated by two
phases, both re-done wholesale per run:

1. **Per-doc markdown parse** (~4.8 ms/doc → ~2 s at 424), plus a full FTS5 rebuild
   (`DELETE FROM docs` + reinsert every body, `backend.py:58-74`).
2. **A repo-wide non-markdown reference scan** (`indexer.py:374-385` →
   `references.py`) reading *every* source file each run — multiple seconds in a
   source-heavy repo.

Two verified facts (confirmed by adversarial review against source) make these
addressable without changing any check result:

- **The reference scan is dead work for non-orphan runs.** Reference-source edges
  are emitted `EdgeKind.refers_to`, `resolved=True` (`indexer.py:382`). Of the 13
  `list_issues` checks, **only `orphan` consumes them** (`graph.py:62-66`, inbound
  `refers_to` resolved); `dangling` is `not e.resolved` (`graph.py:59-60`) so an
  always-resolved reference edge can never be a `dangling`/error; `cycle` and
  `level_violation` filter `supersedes`/`feeds`/`promotes_to` only. A run that does
  not compute `orphan` gains nothing from the scan.
- **The change-signal already exists.** `current_mtimes` (`indexer.py:420-429`)
  returns `{doc → st_mtime+st_size}` over **docs only**; the server compares it to
  skip rebuilds. The CLI computes nothing and always full-builds.

## Goals

1. **P1 — Gate the reference scan (CLI).** Let a `build_index` caller skip the
   repo-wide reference scan when its sole consumer (`orphan`) is not requested, so a
   blocking-only CLI check avoids the multi-second source scan.
2. **P1 — A blocking-only check mode for the gate.** Because the completion gate
   (and many orchestrated runs) must only catch *blocking* findings (`dangling`),
   add the lever that actually skips the scan: a `--blocking-only`/`--types
   dangling` path that excludes `orphan` (advisory) and so builds with
   `reference_edges=False`. F1 buys nothing for a default, all-types `check`.
3. **P2 — mtime-gated incremental CLI build.** Persist a per-doc **parse** cache in
   `.docgraph/index.db`; reuse it for unchanged docs and re-derive everything
   cross-cutting/time-dependent each build, turning a no-change `check` from ~8 s
   into sub-second.
4. **Identical results.** Both optimizations produce **byte-identical check output**
   to today's full build for the same requested types and inputs (output order is
   already deterministic — `discover_docs` sorts, `orphans` sorts, IDs are content
   hashes, `datetime.now()` is not in `list_issues`). Pure performance.
5. **No caller breakage and no shared-state poisoning.** `build_index`'s 12 callers
   keep today's behavior by default; a reference-less build must **never** be reused
   by an `orphan`-needing consumer (see D-F1 scoping).

## Non-goals

- **No change to check semantics, finding types/severities, ordering, IDs, or the
  baseline mechanism.** Speed only.
- **No change to the server's in-process mtime-gating.** P2 brings the same idea to
  the CLI's persisted index; the MCP path keeps the full scan (see D-F1).
- **No new runtime dependency**, no change to the lexical/no-torch check invariant.
- **No semantic/embedding work.**

## Design

### F1 (P1) — `reference_edges` gate, scoped to the CLI fresh-process build

- Add `build_index(..., reference_edges: bool = True)`. When `False`, skip the
  `discover_reference_sources` + `scan_reference_source` loop (`indexer.py:374-385`).
- The CLI `check` sets `reference_edges = want_orphan`, where `want_orphan` mirrors
  the `want()` predicate (`checks.py:27`): **`types is None → True`** (a bare
  `docgraph check` includes `orphan`, so the scan runs — unchanged), else
  `"orphan" in types`. A `--blocking-only` flag selects the `dangling`-producing
  types, giving `want_orphan=False`.
- **Correctness invariant:** skipping the scan changes only `orphan` (markdown-link
  inbound edges are a separate loop, `indexer.py:328-346`, and remain — so only
  docs referenced *exclusively* from code become false orphans). Issue IDs are
  content hashes (`issues.py:42-52`), so dropping orphan findings cannot reorder or
  renumber others, and `--baseline` diffs stay stable (orphans only exist when the
  scan ran).
- **Scoping / no shared-state poisoning (the load-bearing fix from review).** A
  reference-less build is only safe in a context that does not reuse it for an
  `orphan`/edge consumer. The MCP server keeps one long-lived mutable `self.index`
  whose freshness key (`current_mtimes`, `server.py:141,151`) does **not** record
  whether the scan ran, and `status`/`graph`/`neighbors`/`list_issues_tool` all read
  that shared index with all types. Therefore: **F1 applies to the CLI
  fresh-process `check` only.** The MCP `docgraph_check` tool keeps
  `reference_edges=True` (full scan). To make this safe by construction rather than
  by convention, the `reference_edges` flag is recorded on the `Index` and on the
  P2 cache header, and any consumer needing reference edges over a reference-less
  index triggers a rebuild (so a scan-skipped build can never silently serve a
  false orphan or a deflated `edge_count`).
- **Gate honesty:** the completion gate currently runs `check --baseline` with all
  types (incl `orphan`), so it pays the scan today. F1 speeds it **only if** the
  gate is switched to `--blocking-only` (viable — `orphan` is advisory and never
  blocks). That gate change is part of P1, not a free side effect.

### F2 (P2) — incremental CLI build: cache parse, re-derive everything else

The cache stores **per-doc parse state only** (the bytes-derived facts), and the
build **re-derives every cross-cutting or time-dependent property on every run**.
Caching finished `Node`s or `resolved` edges would diverge from a full build; review
identified five such cases, all handled below.

- **Cache contents (keyed by the `current_mtimes` signal per doc):** the raw parse —
  headings, declared frontmatter/Agent-Index fields, outbound link *targets +
  anchors* (NOT their `resolved` flag), and the FTS body. Per reference-source file:
  its own `mtime+size` and the doc mentions it produced.
- **Re-derived every build (never cached):**
  - **Edge resolution.** `resolved` depends on the global doc set (`known`) and the
    *target* doc's headings (`indexer.py:333-335`); re-resolve all edges against the
    freshly assembled `known` + `heading_index` each build. A target rename/add/remove
    flips a non-target doc's edge between `resolved`/`dangling` and changes `orphan`,
    so resolution and the reverse/orphan derivation are global, not per-doc.
  - **`stale_since`.** Computed from `date.today()` (`indexer.py:117-119`); recompute
    at load from cached `last_verified`, so a day boundary doesn't serve a stale
    `stale` result.
  - **`last_verified`←`git_mtime`.** For undeclared docs, `last_verified` derives
    from git history (`infer.py:21-33`), decoupled from working-tree mtime; include
    `git rev-parse HEAD` in the cache key (cheap) so a commit/amend/rebase/checkout
    invalidates, OR re-run `git_mtime` for undeclared docs each build.
- **Whole-cache invalidation key:** `{config (docgraph.toml: roots/include/exclude/
  mode/reference_*/freshness_days), docgraph version, git HEAD}`. Any mismatch →
  full rebuild. (`freshness_days` and the glob/mode set all change output without a
  doc edit.)
- **Same-size/same-second collision:** `mtime+size` can miss an equal-length edit in
  the same second; for a *persisted* cross-session cache this is silent by
  construction (a stale hit yields no observable miss), so a **content hash** of
  changed-candidate docs is part of P2, not an "add later if observed" — it is the
  only way to honor byte-identical.
- **Reference sources & `orphan`.** `current_mtimes` omits reference sources, and a
  *new* source file can flip a doc orphan→non-orphan. So any `orphan`-included build
  must **re-enumerate the reference-source set** (`discover_reference_sources`) and
  stat it each run; the per-source mention cache only avoids re-*reading/regexing*
  unchanged sources. Under F1+`--blocking-only` this whole path is skipped; for a
  default `check` it is the common path, and the stat cost is real (quantify in the
  plan).
- **The cache is a pure optimization with a full-build fallback.** Any miss, key
  mismatch, schema-version mismatch, or read error → full `build_index`. Correctness
  never depends on a warm cache; a stale hit is a bug, not a tolerated mode.
- The server is unchanged (it already keeps a live in-memory `Index`); P2 only
  benefits a fresh CLI process.

### Phasing

- **P1 — F1 reference-scan gating + `--blocking-only` + switch the completion gate
  to it.** Small, low-risk, CLI-scoped; the real, honest win for gate/orchestrated
  runs. No persistence change.
- **P2 — F2 incremental build.** Larger than a naive cache (a partial-recomputation
  engine: cache per-doc parse, re-derive resolution/orphan/stale/git each build,
  content-hash, git-HEAD + config + version invalidation). Biggest win for repeated
  runs on an unchanged corpus. Ships after P1.

## Error handling

- F1: invalid `--types`/`--blocking-only` rejected as today; skipping the scan can
  never raise. A consumer needing reference edges over a reference-less index
  rebuilds rather than returning a wrong result.
- F2: any cache problem (missing/corrupt DB, key/schema/version/HEAD mismatch,
  sqlite error) → silent fall-back to a full build (debug log), never a raise, never
  a wrong result. Writes are transactional; a crash leaves the prior cache or forces
  a clean full rebuild next run.
- Identical-output is the contract; divergence is a bug (see Testing), not a mode.

## Testing

- **F1 correctness:** a repo with a doc referenced *only* from code reports it
  non-orphan under a full `check`, and `--blocking-only` (scan skipped, spy on
  `discover_reference_sources`) returns the **same dangling/error set**. `--types`
  parity: identical `list_issues` for a given type set with/without the gate.
- **F1 default-case (the footgun):** a bare `docgraph check` (`types=None`) MUST run
  the scan and report orphans (assert `want_orphan` maps `None→True`).
- **F1 no-poisoning:** an MCP/shared-index path never serves orphan/edge results from
  a `reference_edges=False` build (assert the flag is in the index/cache identity and
  forces a rebuild for an orphan consumer).
- **F2 equivalence (core):** for {no-change, edit, add, delete, rename, **target-doc
  anchor rename that dangles a link in an unchanged source doc**, **add a target that
  resolves a previously-dangling link**, **new reference-source file flipping an
  orphan**, config-change, version-bump, **git-HEAD change with byte-identical
  working file**, **day-boundary `stale_since` flip**, **same-size/same-second
  edit**}, incremental output is **identical** to a full build. A property test over
  random edit sequences asserts incremental == full.
- **F2 fallback + speed:** a corrupt/missing cache and each key mismatch fall back to
  a full build with identical output; a no-change incremental build does zero
  `parse_markdown` calls (spy).
- **No-regression:** suite green; `docgraph check --strict` on this repo stays 0;
  all non-`check` `build_index` callers unaffected (default args).

## Adversarial Review

**Stage:** design, post independent red-team (three agents: code-premise verifier,
F1-gate attacker, F2-equivalence attacker).
**Source:** verified against `graph.py`, `checks.py`, `indexer.py`, `references.py`,
`server.py`, `issues.py`, `infer.py`, `discover.py`.

**Premises verified TRUE (no false premise this time):** all 8 code claims hold; a
full enumeration of the 13 `list_issues` checks confirms **`orphan` is the sole
consumer of reference-source edges**, `dangling` can never see an always-resolved
reference edge, issue IDs are content-hashed (no order/baseline drift), and
full-build output is order-deterministic (so "byte-identical" is well-posed).

**Accepted findings (folded into this revision):**
- **F1 shared-Index poisoning.** A reference-less build reused by the MCP server's
  long-lived `self.index` (freshness key omits the flag) would corrupt
  `orphan`/`graph`/`neighbors`/`edge_count` system-wide. Fix: F1 is **CLI-scoped**,
  the MCP path keeps the full scan, and the `reference_edges` flag is part of the
  `Index`/cache identity so a mismatch forces a rebuild.
- **F1 gate-speedup oversold.** The completion gate runs all types incl `orphan`, so
  F1 gives it nothing as-is. Fix: P1 adds `--blocking-only` and switches the gate to
  it (orphan is advisory, safe to drop from a blocking-only gate).
- **F2 silent-stale divergences.** `stale_since` (day boundary), edge `resolved`
  (global cross-doc), `last_verified`←`git_mtime` (git HEAD), new reference sources,
  and same-size/same-second edits all change output without a tracked doc mtime. Fix:
  cache per-doc *parse* only; re-derive resolution/orphan/stale/git each build;
  invalidate on config+version+git-HEAD; content-hash changed candidates;
  re-enumerate reference sources for orphan runs.

**Residual risks (accepted):**
- F2 is a **partial-recomputation engine**, not a simple blob cache — meaningfully
  larger than "store node+edges+body"; the plan must budget for it, and P1 (which
  delivers the gate/orchestrator win) is deliberately independent so the value lands
  even if P2 is deferred.
- The content-hash adds a read of changed-candidate docs (bounded by the mtime
  prefilter); acceptable since only same-signal candidates are hashed.

## Resolution

_Open._ The spec flips `draft → active` once accepted. P1 is detailed in
[the P1 plan](../plans/2026-06-27-check-perf-p1.md) (it carries the real
gate/orchestrator win at low risk); P2 in
[the P2 plan](../plans/2026-06-27-check-perf-p2.md) (the incremental build). On
completion: promote the durable behavior (reference-scan gating + the incremental
CLI cache) into [docgraph engine architecture](../architecture/docgraph-engine.md)
§ Repo-wide discovery & indexing, set `Status: implemented`, and retire via
`doc-retirer`.
