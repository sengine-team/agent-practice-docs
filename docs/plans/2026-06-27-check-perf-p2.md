---
Status: draft
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-06-27
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/docgraph-engine.md
Disposition: Open — P2 plan (mtime-gated incremental CLI build) for the faster-check spec.
---

# P2 — Incremental CLI Build (Raw-Parse Cache + Full Re-derivation) — Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** I1
- **Last verified:** 2026-06-27
- **Read when:** implementing P2 of the faster-`docgraph check` spec — the persisted
  per-doc raw-parse cache and the incremental build that re-derives ALL node/edge/
  check state each run. Assumes P1 (reference-scan gating) has landed.
- **Search terms:** incremental build plan, raw ParsedDoc cache, _node_from
  re-derivation, content hash, git_mtime HEAD cache, full FTS rebuild, byte-identical
  cache, equivalence test.
- **Relates to:** [the faster-check spec](../specs/2026-06-27-docgraph-check-incremental-and-scan-gating-design.md)
  (this implements its P2); [P1 plan](2026-06-27-check-perf-p1.md);
  [the check-cost issue](../issues/2026-06-27-docgraph-check-fixed-cost-and-advisory-noise.md).
- **Evidence:** `src/docgraph/parse.py` (`ParsedDoc` fields 40-48, `ParsedLink`
  25-27); `src/docgraph/indexer.py` (`_node_from` 77-156, `infer_attrs` use 101-115,
  `stale_since` 118, `git_mtime` 114, edge `resolved` 333-335, reference emit-filter
  366-373, `current_mtimes` 420-429); `src/docgraph/backend.py` (FTS 55-74);
  `src/docgraph/infer.py` (`git_mtime` 21-33); `src/docgraph/checks.py`
  (`over_budget` line_count 124, `dangling` source_line 38); `src/docgraph/graph.py`
  (global derivations 59-71).

Implements **P2** of [the faster-check spec](../specs/2026-06-27-docgraph-check-incremental-and-scan-gating-design.md).
Depends on **P1** ([plan](2026-06-27-check-perf-p1.md)).

## Goal

Make a no-change `docgraph check` skip the per-doc markdown parse, the per-doc
`git_mtime` subprocess, and the re-scan of unchanged reference sources — while
producing output **byte-identical to a full build** for every edit shape, with a
full-build fallback on any cache miss.

## Architecture

The cache stores, per doc, the **raw `ParsedDoc` verbatim** (round-trip exact) keyed
by the `current_mtimes` signal + a **mandatory content hash**; plus, per *undeclared*
doc, the `git_mtime`→`last_verified` result keyed by `git HEAD`; plus, per
reference-source file, its raw `.md` mentions keyed by signal + mandatory hash. The
build **re-runs everything derived with live config every time**: `_node_from(rel,
parsed, repo_root, cfg)` (so `infer_attrs`/coercion/`field_conflicts`/`stale_since`/
provenance are always fresh), `_convention_edges`, **global edge resolution** against
the freshly assembled `known`+`heading_index`, the reference emit-filter, the graph
derivations (orphan/dangling/cycles), and `list_issues`. Because the cache holds only
config-independent raw parse, **config changes need no cache invalidation** (the
derivation re-runs with live `cfg`); the whole-cache key is therefore just
`{docgraph version, parse-schema version}`. FTS is fully rebuilt each run from the
assembled nodes (bodies from cache) — byte-identical by construction, no incremental
FTS.

## Tech Stack

Python 3.12, stdlib `hashlib`, sqlite (existing). No new dependencies. pytest.

## Global Constraints

- **Byte-identical is the contract.** For every edit shape (Task 1), incremental
  output == full-build output (graph edges in the same global order, FTS query
  results, `list_issues`). A divergence is a bug, never a tolerated mode.
- **Cache stores raw parse only; everything else is re-derived with live config each
  build.** Never cache a finished `Node`, a `resolved` flag, `stale_since`, or an
  emitted edge.
- **Cache is pure optimization.** Any miss, version/schema mismatch, hash mismatch,
  or sqlite error → full build. A stale *hit* must be impossible by design (content
  hash closes the `mtime+size` collision).
- **Opt-in, no caller breakage.** `cache=True` is threaded ONLY from `check`'s call
  site (`cli.py:686`), not from shared `_load` (which also backs
  `show`/`graph`/`neighbors`/`status`, some `semantic=True`/Hybrid). The 11 other
  `build_index` callers are unchanged.
- **writing-python gate** on all Python (strict ruff + basedpyright, no suppressions).
- Author **Task 1 (the equivalence gate) FIRST** (TDD) so Tasks 2-5 land against it.

## Task 1 — Equivalence property test (write FIRST; the correctness contract)

**Files:**
- created: `tests/test_incremental_equivalence.py`

**Steps:**
- [ ] Parametrized: for each edit shape, assert incremental `list_issues` + graph
  edges (same global order) + FTS query results == a full build. Shapes (each a
  red-team divergence case):
  - no-change · edit · add · delete · rename
  - **target-doc heading rename that dangles an unchanged source doc's markdown link**
  - **add a target that resolves a previously-dangling link**
  - **target-doc heading rename that flips an orphan via an UNCHANGED non-md reference
    source** (distinct code path from the markdown case — `indexer.py:366-373`)
  - **new reference-source file flips a doc orphan→non-orphan**; **delete the sole
    reference source** of a doc → orphan
  - **same-size/same-second edit to a doc** AND **to a reference source** (proves the
    mandatory hash fires on both)
  - **config change to a KEY-EXCLUDED field** (`infer_map` rule, `convention` flip,
    `kind_level_matrix`, `budgets`, `freshness_days`) → must still match a full build
    (proves `_node_from` re-runs with live config)
  - **docgraph version bump**, **git-HEAD change with a byte-identical working file**
    (affects undeclared docs' `last_verified`), **day-boundary `stale_since` flip**
    (inject `date.today`), **mtime moving backward** (`git checkout` of an older
    version)
  - **doc gains/loses frontmatter** (changes `provenance`/`legacy_unverified`);
    **`over_budget` and `dangling` source_line on a cache-HIT doc** (catches missing
    `line_count`/`link.line` in the cache)
- [ ] A randomized N-edit sequence asserting incremental == full at each step.
- [ ] writing-python gate.

## Task 2 — Raw-parse cache: schema + read/write

**Files:**
- created: `src/docgraph/parse_cache.py`
- tested: `tests/test_parse_cache.py`

**Interfaces:**
- out: `load_cache(db_path, version_key) -> CacheView | None` (None on
  version/schema mismatch or any error); `CacheView.parse_for(path, signal, hash) ->
  ParsedDoc | None`; `CacheView.git_mtime_for(path, head) -> date | None`;
  `CacheView.mentions_for(src, signal, hash) -> list[Mention] | None`;
  `write_cache(...)` transactionally.

**Steps:**
- [ ] Failing tests: round-trip of a **full `ParsedDoc`** is exact (title, `links`
  with `line`/`is_image`/`is_external`, `heading_slugs`, `headings`, **both**
  `agent_index` and `metadata` dicts, `line_count`, `word_count`); a
  version/schema-key mismatch → `load_cache` None; corrupt/missing DB → None (no
  raise); additive tables don't disturb FTS/vec/chunk tables.
- [ ] Whole-cache key = `{docgraph version, parse-schema version}` only (NOT config,
  NOT git HEAD — those are handled by re-derivation / per-doc keys). Document why.
- [ ] writing-python gate.

## Task 3 — Incremental build: reuse raw parse, re-derive everything

**Files:**
- modified: `src/docgraph/indexer.py` (`build_index(..., cache=False)`; partition +
  reuse `ParsedDoc`; keep `_node_from`/`_convention_edges`/resolution unchanged so
  they re-run every build), `src/docgraph/cli.py` (`check` call site passes
  `cache=True`; `_load` gains `cache: bool=False`, default unchanged)
- tested: `tests/test_indexer.py`

**Steps:**
- [ ] Failing test: a no-change incremental build does **zero** `parse_markdown`
  calls and **zero** `git_mtime` subprocesses (spy), and yields an index identical to
  a full build.
- [ ] Compute `current_mtimes`; partition docs unchanged/changed/added/removed. For
  an unchanged-by-signal doc, read its bytes and compare the **mandatory content
  hash**; reuse the cached `ParsedDoc` only on a hash match, else re-parse.
- [ ] **Re-run, never cache:** `_node_from(rel, parsed, repo_root, cfg)` for every
  doc with live `cfg` (so `kind`/`status`/`level`/`last_verified`/`field_conflicts`/
  `stale_since`/provenance are fresh); `_convention_edges`; global edge resolution
  against fresh `known`+`heading_index`. For undeclared docs, fetch `git_mtime` from
  the HEAD-keyed per-doc cache (subprocess only on a miss).
- [ ] **FTS: full rebuild** each run from the assembled nodes (bodies from cache) —
  drop any incremental-FTS idea; assert FTS query results identical to a full build.
- [ ] Thread `cache=True` from `check` only. writing-python gate.

## Task 4 — Reference-source incremental (orphan-included runs)

**Files:**
- modified: `src/docgraph/indexer.py` (reference section), `src/docgraph/references.py`
- tested: `tests/test_references.py`

**Steps:**
- [ ] Failing test: a new source flips an orphan (identical to full); an edited source
  re-scans; an unchanged source is not re-read (spy); a same-size/same-second source
  edit adding/removing a `.md` mention IS caught (mandatory source hash); a
  target-heading rename flips orphan through an UNCHANGED source (re-filter, not
  cached edges).
- [ ] **Re-enumerate the reference-source SET** each orphan-included build (so adds/
  deletes are seen); reuse cached **raw mentions** for unchanged sources (signal +
  mandatory hash); **re-apply the `dst in known` + anchor-in-`heading_index` emit
  filter every build** (never cache the emitted edge). Under P1 `--blocking-only`,
  this whole path is skipped.
- [ ] writing-python gate.

## Task 5 — Invalidation, fallback & honest perf

**Files:**
- modified: `src/docgraph/parse_cache.py`, `src/docgraph/indexer.py`
- tested: `tests/test_parse_cache.py`, `tests/test_indexer.py`

**Steps:**
- [ ] Failing tests: version bump / schema mismatch / corrupt cache each force a full
  build with identical output (Task 1 covers config + HEAD + day-boundary via
  re-derivation). Any error path falls back to `build_index(cache=False)` and never
  raises into `check`.
- [ ] **Honest perf note (record in the plan/PR, not a silent claim):** a no-change
  build still **reads + hashes every file** (the I/O floor — mandatory to catch
  same-size/same-second edits) and re-runs `_node_from` + resolution + a full FTS
  rebuild; it saves the markdown *parse*, the `git_mtime` subprocesses, and the
  reference *re-read*. Expected sub-second on a 400-doc repo, but the win is
  "skip parse/scan/subprocess," not "zero work." Quantify in Task 6.
- [ ] writing-python gate.

## Task 6 — Verify, perf signal & gate

**Files:** none (verification only).

**Steps:**
- [ ] `make test` green; `ruff` clean; basedpyright no new diagnostics on touched files.
- [ ] Perf signal (non-blocking): warm no-change `docgraph check` on a large repo does
  zero `parse_markdown` + zero `git_mtime` subprocesses and is sub-second; report the
  read+hash floor measured.
- [ ] `docgraph check --strict` on this repo stays 0; `make plugin-check`/`make build`
  pass if dist changed.
- [ ] Executor note: on completion, promote P1+P2 into
  `docs/architecture/docgraph-engine.md` § Repo-wide discovery & indexing and retire
  this plan, the P1 plan, and the spec via `doc-retirer`.

## Adversarial Review

**Stage:** plan, post independent red-team (one agent over the P2 plan + spec + code).
Accepted findings folded in:
- **Cache contents incomplete.** The first draft cached "headings, declared fields,
  link targets+anchors, FTS body" — omitting `line_count` (`over_budget`), `link.line`
  (`dangling` source_line), `title` (FTS), `link.is_external/is_image` (edge filter),
  and the full `agent_index`/`metadata` dicts (`field_conflict`/provenance). Fixed:
  cache the **entire `ParsedDoc` verbatim** (Task 2).
- **`_node_from` boundary / config key fragility.** Caching a finished `Node` would
  serve stale `kind`/`status`/edges on an `infer_map`/`convention` edit absent from
  the key. Fixed: cache **raw parse only**; re-run `_node_from`+`_convention_edges`
  with live config every build, so the whole-cache key drops to `{version, schema}`
  and config never needs invalidation (Task 3). Task 1 pins a key-excluded config
  edit.
- **Reference mentions filtered at emission by target headings.** A target heading
  rename flips orphan via an unchanged source. Fixed: cache raw mentions, re-filter
  globally each build; mandatory source content hash (symmetric with docs) (Task 4).
- **Incremental FTS = rowid drift + ~no win.** Fixed: full FTS rebuild from cache each
  run, byte-identical by construction; the profiled cost is parse, not FTS insert (Task 3).
- **Content-hash cost paradox + HEAD over-invalidation.** Fixed/honest: the build
  reads+hashes every file each run (acknowledged I/O floor); `git_mtime` is cached
  per-doc keyed by HEAD so same-HEAD builds do zero subprocesses and a HEAD change
  re-runs only undeclared docs — no whole-cache bust (Task 3/5).
- **`_load` over-application.** `cache=True` is threaded only from `check`'s call
  site, not shared `_load` (Task 3).

**Residual risks (accepted):** P2 remains a partial-recomputation engine (re-derive
all node/edge/check state each build); the win is skipping parse/scan/subprocess, not
I/O. The equivalence test (Task 1) is the real gate and is authored first.

## Resolution

_Open._ On completion: promote the incremental-build behavior into
[docgraph engine architecture](../architecture/docgraph-engine.md) § Repo-wide
discovery & indexing; retire this plan (and, with P1, the spec) via `doc-retirer`.
