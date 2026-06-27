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

# P2 — Incremental CLI Build (Parse Cache + Global Re-derivation) — Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** I1
- **Last verified:** 2026-06-27
- **Read when:** implementing P2 of the faster-`docgraph check` spec — the persisted
  per-doc parse cache and the incremental build that re-derives all cross-cutting /
  time-dependent state each run. Assumes P1 (reference-scan gating) has landed.
- **Search terms:** incremental build plan, parse cache, current_mtimes, content
  hash, edge re-resolution, stale_since recompute, git_mtime invalidation, reference
  source incremental, byte-identical cache.
- **Relates to:** [the faster-check spec](../specs/2026-06-27-docgraph-check-incremental-and-scan-gating-design.md)
  (this implements its P2); [P1 plan](2026-06-27-check-perf-p1.md);
  [the check-cost issue](../issues/2026-06-27-docgraph-check-fixed-cost-and-advisory-noise.md).
- **Evidence:** `src/docgraph/indexer.py` (`build_index` 300, `current_mtimes`
  420-429, `parse_markdown` 318, `stale_since` 117-119, `last_verified`/`git_mtime`
  114-115, edge `resolved` 333-335); `src/docgraph/backend.py` (FTS 58-74);
  `src/docgraph/references.py` (`discover_reference_sources` 54-80);
  `src/docgraph/infer.py` (`git_mtime` 21-33); `src/docgraph/config.py` (the config
  fields that affect output); `src/docgraph/graph.py` (global derivations 59-71).

Implements **P2** of [the faster-check spec](../specs/2026-06-27-docgraph-check-incremental-and-scan-gating-design.md).
Depends on **P1** ([plan](2026-06-27-check-perf-p1.md)).

## Goal

Make a no-change `docgraph check` sub-second by reusing a persisted **per-doc parse
cache**, re-parsing only changed/added docs — while producing output **byte-identical
to a full build** for every edit shape, with a full-build fallback on any cache miss.

## Architecture

A new additive table set in `.docgraph/index.db` stores, per doc, the
`current_mtimes` signal + a content hash + the **parse** (headings, declared
fields, outbound link targets+anchors, FTS body), and per reference-source file its
signal + emitted mentions. A cache header stores the invalidation key
`{config-hash, docgraph-version, git-HEAD}`. `build_index` gains an opt-in
incremental path (CLI `check`/`_load` only; server and other callers keep the full
build). The path **caches parse, never derived state**: edge `resolved`,
`stale_since`, `git_mtime`-derived `last_verified`, and all graph derivations
(orphan/dangling/cycles) are recomputed every build from the freshly assembled node
set. Any miss/mismatch/error → full `build_index`.

## Tech Stack

Python 3.12, stdlib `hashlib` for content hashing, sqlite (existing). No new
dependencies. Tests via pytest.

## Global Constraints

- **Byte-identical is the contract.** For every edit shape (Task 5), incremental
  output == full-build output (graph edges in the same global order, FTS rows,
  `list_issues`). A divergence is a bug, never a tolerated mode.
- **Cache is pure optimization.** Any miss, key/schema/version/HEAD mismatch, sqlite
  error, or content-hash mismatch → full build. Correctness never depends on a warm
  cache; a stale *hit* is the only failure mode and must be impossible by design.
- **Opt-in, no caller breakage.** Only CLI `check`/`_load` use the incremental path;
  the 11 other `build_index` callers (server, migrate, doc_retire, cleanup) are
  unchanged. The server keeps its in-memory mtime-gating.
- **writing-python gate** on all Python (strict ruff + basedpyright, no
  suppressions; run lint/type/tests on touched files before DONE).
- Output order is already deterministic (`discover_docs` sorts, `orphans` sorts, IDs
  content-hashed); incremental must reproduce the same global edge/issue ordering.

## Task 1 — Cache schema + read/write layer

**Files:**
- created: `src/docgraph/parse_cache.py` (schema, header, get/put/invalidate)
- modified: `src/docgraph/backend.py` or a new module for the additive tables
- tested: `tests/test_parse_cache.py`

**Interfaces:**
- in: `db_path`, the invalidation key `{config_hash, version, git_head}`, per-doc
  `(path, signal, content_hash, parse_blob)`.
- out: `load_cache(db_path, key) -> CacheView | None` (None on header mismatch);
  `CacheView.parse_for(path, signal) -> Parse | None`; `write_cache(...)`
  transactionally.

**Steps:**
- [ ] Failing tests: header mismatch (config/version/git-HEAD differs) → `load_cache`
  returns None; a corrupt/missing DB → None (no raise); round-trip of a parse blob is
  exact; tables are additive (don't disturb FTS/vec/chunk tables).
- [ ] Define `config_hash` over the output-affecting config fields **only**
  (roots/include/exclude/mode/reference_include/reference_exclude/freshness_days) —
  enumerate them explicitly so an unrelated config edit doesn't needlessly invalidate.
- [ ] Implement transactional write + version-stamped schema; document the additive
  table names. writing-python gate.

## Task 2 — Incremental doc build: partition + reuse parse, re-derive the rest

**Files:**
- modified: `src/docgraph/indexer.py` (`build_index` gains `cache: bool = False`;
  factor `parse_markdown` reuse behind the cache), `src/docgraph/cli.py` (`_load`
  passes `cache=True`)
- tested: `tests/test_indexer.py`

**Interfaces:**
- in: `build_index(..., cache=False)`.
- out: when `cache=True` and the header matches, unchanged docs reuse cached parse +
  FTS rows; changed/added docs are re-parsed; removed docs (and their FTS rows/edges)
  dropped. Output identical to `cache=False`.

**Steps:**
- [ ] Failing test: a no-change incremental build does **zero** `parse_markdown`
  calls (spy) and yields an index identical to a full build.
- [ ] Compute `current_mtimes`; partition into unchanged/changed/added/removed by
  signal; for unchanged docs also confirm the content hash matches (closes the
  same-size/same-second collision) — re-parse on hash mismatch.
- [ ] **Re-derive every build (never cache):** assemble the full node set, then
  recompute edge `resolved` against fresh `known` + `heading_index` (`indexer.py:
  333-335`); recompute `stale_since` from `date.today()` (`:117-119`); recompute
  `git_mtime`-derived `last_verified` for undeclared docs (`:114-115`) — git-HEAD is
  in the header key, so this is consistent. Graph derivations (orphan/dangling/cycles)
  are already recomputed in `graph.py`.
- [ ] Incrementally update FTS: update only changed/added/removed rows (no
  `DELETE FROM docs` wholesale) — assert FTS contents identical to a full rebuild.
- [ ] writing-python gate.

## Task 3 — Reference-source incremental (orphan-included runs)

**Files:**
- modified: `src/docgraph/indexer.py` (reference-edge section), `src/docgraph/references.py`
- tested: `tests/test_references.py`

**Interfaces:**
- out: for an orphan-included build, the reference-source **set** is re-enumerated
  each run (so a new source flipping an orphan is detected); unchanged sources reuse
  cached mentions; changed/new sources are re-scanned.

**Steps:**
- [ ] Failing test: adding a new source file that mentions an existing doc flips that
  doc orphan→non-orphan in an incremental build (identical to full); editing a source
  re-scans it; an unchanged source is not re-read (spy).
- [ ] Re-run `discover_reference_sources` each orphan-included build (accept the
  stat cost — note it in the perf summary); cache mentions keyed by each source's
  `mtime+size`(+hash). Under P1 `--blocking-only`, this whole path is skipped.
- [ ] writing-python gate.

## Task 4 — Invalidation + full-build fallback wiring

**Files:**
- modified: `src/docgraph/parse_cache.py`, `src/docgraph/indexer.py`
- tested: `tests/test_indexer.py`, `tests/test_parse_cache.py`

**Steps:**
- [ ] Failing tests: each of {docgraph.toml output-field change, version bump,
  `git rev-parse HEAD` change with a byte-identical working file, corrupt cache,
  schema-version mismatch} forces a full build with **identical** output.
- [ ] Wire the header key; on any mismatch/error, fall back to `build_index(cache=
  False)` and (best-effort) rewrite the cache. Never raise into `check`.
- [ ] writing-python gate.

## Task 5 — Equivalence property test (the core correctness gate)

**Files:**
- created: `tests/test_incremental_equivalence.py`
- tested: itself

**Steps:**
- [ ] Parametrized: for each edit shape — no-change, edit, add, delete, rename,
  **target-doc anchor rename that dangles a link in an unchanged source doc**,
  **add a target that resolves a previously-dangling link**, **new reference-source
  file flipping an orphan**, **config change**, **version bump**, **git-HEAD change,
  byte-identical file**, **day-boundary `stale_since` flip** (inject `date.today`),
  **same-size/same-second edit** — assert incremental `list_issues` + graph edges +
  FTS == full build. (These are exactly the red-team's divergence cases.)
- [ ] A randomized sequence test: apply N random edits, assert incremental == full at
  each step.
- [ ] writing-python gate.

## Task 6 — Verify, perf signal & gate

**Files:** none (verification only).

**Steps:**
- [ ] `make test` green; `uv run ruff check .` clean; basedpyright no new diagnostics
  on touched files.
- [ ] Perf signal (non-blocking): a warm no-change `docgraph check` on a large repo is
  sub-second and does zero `parse_markdown` calls; a cold/changed run matches the
  prior full-build time within noise.
- [ ] `docgraph check --strict` on this repo stays 0; `make plugin-check`/`make build`
  pass if dist changed.
- [ ] Note for the executor: on completion, promote P1+P2 behavior into
  `docs/architecture/docgraph-engine.md` § Repo-wide discovery & indexing and retire
  this plan, the P1 plan, and the spec via `doc-retirer`.

## Adversarial Review

- **"Cache serves stale derived state."** Mitigated by construction: the cache stores
  only per-doc *parse*; edge `resolved`, `stale_since`, `git_mtime`-`last_verified`,
  and all graph derivations are recomputed every build. Task 5 pins each red-team
  divergence case as a test.
- **"Same-size/same-second edit silently stale."** A content hash gates every
  unchanged-by-signal doc (Task 2); a stale hit is impossible without a hash collision.
- **"Invalidation key incomplete."** Key = output-affecting config fields + docgraph
  version + git HEAD (Task 1/4); enumerated explicitly and fall-back-on-mismatch.
- **"Reference-source additions missed."** The source *set* is re-enumerated each
  orphan-included build (Task 3); only re-reading is cached.
- **"Cache corrupts the shared index DB."** Tables are additive and transactional;
  any error falls back to a full build; the server path never uses the cache.
- **"Effort underestimated."** Acknowledged in the spec — P2 is a partial-recomputation
  engine; this plan splits it into independently-testable tasks, and the value of P1
  (already shipped) does not depend on P2.

## Resolution

_Open._ On completion: promote the incremental-build behavior into
[docgraph engine architecture](../architecture/docgraph-engine.md) § Repo-wide
discovery & indexing; retire this plan (and, with P1, the spec) via `doc-retirer`.
