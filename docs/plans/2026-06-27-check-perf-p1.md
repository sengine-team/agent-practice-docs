---
Status: draft
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-06-27
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/docgraph-engine.md
Disposition: Open — P1 plan (reference-scan gating + --blocking-only + gate switch) for the faster-check spec.
---

# P1 — Reference-Scan Gating & `--blocking-only` — Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** I1
- **Last verified:** 2026-06-27
- **Read when:** implementing P1 of the faster-`docgraph check` spec — the
  `reference_edges` gate, the `--blocking-only` check mode, and switching the
  completion gate to it. NOT for P2 (incremental build), which gets its own plan.
- **Search terms:** reference scan gating plan, blocking-only, reference_edges,
  build_index flag, completion gate types, check speedup P1.
- **Relates to:** [the faster-check spec](../specs/2026-06-27-docgraph-check-incremental-and-scan-gating-design.md)
  (this implements its P1); [the check-cost issue](../issues/2026-06-27-docgraph-check-fixed-cost-and-advisory-noise.md).
- **Evidence:** `src/docgraph/indexer.py` (`build_index` 300, reference-edge loop
  374-385, `Index` dataclass 23-31); `src/docgraph/cli.py` (`check` ~686);
  `src/docgraph/checks.py` (`list_issues`/`want` 21-27, `_ADVISORY` 12);
  `src/docgraph/graph.py` (`orphans` 62-66); `scripts/completion_gate.py`
  (`_BLOCKING_TYPES` 40); `src/docgraph/server.py` (shared `self.index`).

Implements **P1** of [the faster-check spec](../specs/2026-06-27-docgraph-check-incremental-and-scan-gating-design.md).

## Goal

Make a blocking-only `docgraph check` skip the multi-second repo-wide reference
scan, and switch the completion gate to it — CLI-scoped, with **byte-identical
findings** for any given type set and no shared-index poisoning.

## Architecture

`build_index` gains a keyword-only `reference_edges: bool = True`; when `False` it
skips `discover_reference_sources`/`scan_reference_source`. The CLI `check` sets it
from whether `orphan` is in the requested types (the scan's sole consumer). A
`--blocking-only` flag selects the error-capable check types (which exclude
`orphan`). The `reference_edges` value is recorded on the `Index` so an
`orphan`/edge consumer can never reuse a reference-less build (the MCP server keeps
`True`; only the fresh-process CLI opts into `False`). The completion gate switches
to `--blocking-only`.

## Tech Stack

Python 3.12, Typer (existing). No new dependencies. Tests via pytest.

## Global Constraints

- **Byte-identical findings:** for any fixed `--types` set, `list_issues` output is
  identical with and without this change. The gate only skips the scan when
  `orphan` is absent, so no observable check result changes.
- **No shared-index poisoning:** a `reference_edges=False` build must never be
  served to an `orphan`/edge consumer. MCP/server paths keep `True`.
- **No caller breakage:** `reference_edges` defaults `True`; the other 11
  `build_index` callers are untouched.
- **writing-python gate** on all Python: strict `ruff` + `basedpyright`, no
  suppressions; run lint/type/tests on touched files before DONE.
- Touched-doc docgraph cleanliness only: `docgraph check --strict` stays 0 for
  docs this change touches; do not attempt to clear unrelated advisory debt here.

## Task 1 — `reference_edges` gate on `build_index`

**Files:**
- modified: `src/docgraph/indexer.py` (`build_index` signature + guard the
  reference-edge loop; add `reference_edges` to the `Index` dataclass)
- tested: `tests/test_indexer.py` (or `tests/test_references.py`)

**Interfaces:**
- in: `build_index(repo_root, config, db_path, *, semantic=True, reference_edges=True)`.
- out: when `reference_edges=False`, no reference-source `refers_to` edges are
  built; `Index.reference_edges` records the value.

**Steps:**
- [ ] Failing test: `build_index(..., reference_edges=False)` produces an index whose
  edge set contains the markdown `refers_to` edges but **no** reference-source edges;
  a doc referenced only from code becomes an `orphan` under that index; the default
  (`True`) is unchanged.
- [ ] Add the keyword-only param; wrap the `indexer.py:374-385` loop in
  `if reference_edges:`. Record `reference_edges` on `Index` (dataclass 23-31).
- [ ] writing-python gate on touched files.

## Task 2 — `--blocking-only` check mode + wire the gate

**Files:**
- modified: `src/docgraph/checks.py` (define the error-capable type set; helper
  `blocking_capable_types()`), `src/docgraph/cli.py` (`check`: `--blocking-only`
  flag; compute `want_orphan`; pass `reference_edges`)
- tested: `tests/test_checks.py`, `tests/test_cli.py`

**Interfaces:**
- in: `docgraph check --blocking-only` (mutually exclusive with explicit
  `--types`); else `want_orphan = (types is None) or ("orphan" in types)`.
- out: `check` calls `_load(..., reference_edges=want_orphan)`; `--blocking-only`
  restricts `list_issues(types=...)` to the error-capable set (excludes `orphan`
  and other advisory-only types), so the scan is skipped.

**Steps:**
- [ ] Failing tests: a bare `docgraph check` (`types=None`) **runs** the scan and
  reports orphans (guards the `None → True` footgun); `--blocking-only` does **not**
  run the scan (spy on `discover_reference_sources`) and still reports `dangling`;
  `--types dangling` skips the scan; `--types orphan` runs it.
- [ ] Define the error-capable type set in `checks.py` (must include `dangling` +
  `missing_section`; must exclude `orphan`); a test asserts `orphan` is excluded.
- [ ] Wire `cli.py check`: reject `--blocking-only` + `--types` together; compute
  `want_orphan`; pass `reference_edges=want_orphan` to `_load`/`build_index`.
- [ ] writing-python gate.

## Task 3 — No-poisoning guard for shared/long-lived indexes

**Files:**
- modified: `src/docgraph/server.py` (ensure the MCP path always builds with
  `reference_edges=True`; if an `Index` with `reference_edges=False` is ever bound,
  an `orphan`/edge consumer forces a rebuild)
- tested: `tests/test_server.py`

**Interfaces:**
- out: `status`/`graph`/`neighbors`/`list_issues_tool`/`docgraph_check` over the
  server never observe a reference-less index.

**Steps:**
- [ ] Failing test: a server whose bound index was (hypothetically) built
  `reference_edges=False` does not return orphan/edge results from it — it rebuilds
  with the full scan first (assert via the `Index.reference_edges` guard).
- [ ] Confirm/operate: all `server.py` `build_index` calls pass `reference_edges=True`
  (they already omit it → default True); add the guard so a future regression can't
  silently serve a reference-less index to an orphan consumer.
- [ ] writing-python gate.

## Task 4 — Switch the completion gate to `--blocking-only`

**Files:**
- modified: `scripts/completion_gate.py` (use `--blocking-only` for the `--gate`
  check so it skips the scan; it already blocks only on new `dangling`)
- tested: `tests/test_completion_gate.py`

**Interfaces:**
- out: the Stop-hook gate runs the blocking-only check (faster), still blocking on a
  newly-introduced `dangling` and surfacing other new advisories it still computes.

**Steps:**
- [ ] Failing test: the gate invocation uses the blocking-only path and still blocks
  on a new `dangling` (existing behavior preserved); the reference scan is not run.
- [ ] Update `_BLOCKING_TYPES`/the gate's check command to `--blocking-only`.
- [ ] Confirm the snapshot/baseline classification still works (advisories surfaced,
  only new `dangling` blocks).
- [ ] writing-python gate.

## Task 5 — Verify & gate

**Files:** none (verification only).

**Steps:**
- [ ] `make test` green (new tests included).
- [ ] `uv run ruff check .` clean; basedpyright no new diagnostics on touched files.
- [ ] Parity check: on this repo, `docgraph check --json` issue set == before this
  change; `docgraph check --blocking-only` returns the same `dangling`/error set as a
  full check filtered to those types, and (timed) skips the scan.
- [ ] `docgraph check --strict` on this repo stays 0; `make plugin-check`/`make build`
  pass if dist changed.
- [ ] Note for the executor: on completion, promote P1 behavior into
  `docs/architecture/docgraph-engine.md` § Repo-wide discovery & indexing and retire
  this plan + (when P2 also lands) the spec via `doc-retirer`.

## Adversarial Review

- **"Skipping the scan changes more than orphan."** Verified (red-team, full
  enumeration): `orphan` is the sole consumer of reference-source edges; IDs are
  content hashes so no order/baseline drift. The gate fires only when `orphan` is
  absent. A parity test guards it.
- **"Shared-index poisoning."** Task 3 keeps the MCP/server on `reference_edges=True`
  and guards reuse via `Index.reference_edges`; only the fresh-process CLI opts into
  `False`.
- **"`--blocking-only` excludes a type that can block `--strict`."** The error-capable
  set must include every error-severity-capable type (`dangling`, `missing_section`);
  a test asserts the set excludes `orphan` (for the scan-skip) but includes the
  blockers, so `--blocking-only --strict` cannot miss a real blocker.
- **"Default `docgraph check` regression."** The `types=None → want_orphan=True`
  mapping keeps the bare command running the scan; a dedicated test guards this
  footgun.
- **"Gate behavior change."** The gate still blocks only on new `dangling`; switching
  to `--blocking-only` changes speed, not the block condition (test-pinned).

## Resolution

_Open._ On completion: P1 behavior is promoted into
[docgraph engine architecture](../architecture/docgraph-engine.md) § Repo-wide
discovery & indexing and this plan retired via `doc-retirer`; P2 (incremental build)
gets its own plan.
