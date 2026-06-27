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
- in: `docgraph check --blocking-only` (mutually exclusive with explicit `--types`
  **and** with `--advisory`); else `want_orphan = (types is None) or ("orphan" in
  types)`.
- out: `check` calls `_load(..., reference_edges=want_orphan)`; `--blocking-only`
  restricts `list_issues(types=...)` to `blocking_capable_types()`, which excludes
  `orphan` (so the scan is skipped) while including **every** error-severity-capable
  type (so `--strict` cannot miss a blocker).

**Steps:**
- [ ] Failing tests: a bare `docgraph check` (`types=None`) **runs** the scan and
  reports orphans (guards the `None → True` footgun); `--blocking-only` does **not**
  run the scan (spy `docgraph.references.discover_reference_sources` — the module
  attribute the indexer calls, not a name imported into `indexer`) and still reports
  `dangling`; `--types dangling` skips the scan; `--types orphan` runs it;
  `--blocking-only --types …` and `--blocking-only --advisory` are rejected.
- [ ] **`blocking_capable_types()` must be the COMPLETE error set, not a hand-list.**
  Every check that can emit `severity="error"` must be in it: today
  `{dangling, cycle, level_violation, kind_level_mismatch, schema_skew,
  missing_section, missing_frontmatter}` (verified: 7 `"error"` sites in
  `checks.py:37,82,100,118,155,191,237`). `orphan`/`field_conflict`/
  `legacy_unverified`/`stale`/`over_budget`/`contradiction`/`workflow_config` are
  excluded (advisory/warning). **Drift guard (required test):** over a repo that
  triggers every check, assert every `Issue` with `severity=="error"` has a `type`
  in `blocking_capable_types()` — so a future new error check can't silently fall
  out of the set (this is the regression for the "5 missed blockers" red-team find).
- [ ] Wire `cli.py check`: reject the bad flag combos; compute `want_orphan`; pass
  `reference_edges=want_orphan` to `_load`/`build_index`.
- [ ] writing-python gate.

## Task 3 — No-poisoning guard (optional hardening)

**Scope note:** red-team confirmed there is **no live poisoning path** today — the
server never passes `reference_edges=False` (all `server.py` `build_index` calls
omit it → default `True`, `server.py:147,155,373,405`), and `.docgraph/index.db`
persists only FTS/embedding bodies, **not** the in-memory graph, so a fresh-process
CLI `--blocking-only` run cannot deflate the server's `edge_count`/orphan set. This
task is therefore **future-regression hardening, not a correctness requirement** for
P1. Keep the cheap `Index.reference_edges` field (Task 1; P2's cache header reuses
it); treat the server-side force-rebuild guard as optional.

**Files:**
- modified (optional): `src/docgraph/server.py` (a guard so a future caller can't
  bind a `reference_edges=False` index for an orphan/edge consumer)
- tested (optional): `tests/test_server.py`

**Steps:**
- [ ] Confirm (test): all `server.py` `build_index` calls build with reference edges
  (default `True`); `status`/`graph`/`neighbors`/`list_issues_tool`/`docgraph_check`
  never observe a reference-less index today.
- [ ] (Optional) add the `Index.reference_edges` guard that forces a rebuild if an
  orphan/edge consumer is ever handed a reference-less index, so a future regression
  is caught. writing-python gate if implemented.

## Task 4 — Switch the completion gate to `--blocking-only`

**Files:**
- modified: `scripts/completion_gate.py` (use `--blocking-only` for the `--gate`
  check so it skips the scan; it already blocks only on new `dangling`)
- tested: `tests/test_completion_gate.py`

**Deliberate tradeoff (red-team finding — state it, don't hide it).** Today the gate
runs an all-types `check --baseline` and prints *every* new advisory
(orphan/field_conflict/legacy_unverified) on stderr (`completion_gate.py:62,104-105`),
blocking only on new `dangling`. Switching to `--blocking-only` means the gate **no
longer computes or surfaces new advisory findings** — it keeps its hard contract
(block on new `dangling`, plus now the full error set via `blocking_capable_types()`)
but trades away per-stop advisory surfacing for speed. This is **acceptable and
on-theme** (the source issue is literally about advisory noise): advisory debt is
handled by periodic curation (`status-reconciler`/`context-curator`), not the
per-stop gate. The owner can opt back into full surfacing by reverting this one line.

**Files:**
- modified: `scripts/completion_gate.py` (`--gate` uses `--blocking-only`; `--snapshot`
  also goes blocking-only for baseline symmetry so absent advisories don't land in
  `resolved`)
- tested: `tests/test_completion_gate.py`

**Interfaces:**
- out: the Stop-hook gate runs the blocking-only check (faster, no scan), still
  blocking on new `dangling`; it no longer surfaces new advisory findings (documented
  tradeoff above).

**Steps:**
- [ ] Failing test: the gate still blocks on a new `dangling` (and any new
  error-type) and does **not** run the reference scan; assert a new `orphan` no
  longer appears on stderr (the documented behavior change), and `--snapshot` uses
  the same type set so baseline classification stays symmetric.
- [ ] Switch `--gate` (and `--snapshot`) to `--blocking-only`; note that
  `_BLOCKING_TYPES={"dangling"}` is narrower than the full error set, so the gate
  blocks on a subset of true strict-blockers — leave that semantics unchanged here
  (out of P1 scope) but record it.
- [ ] writing-python gate.

## Task 5 — Verify & gate

**Files:** none (verification only).

**Steps:**
- [ ] `make test` green (new tests included).
- [ ] `uv run ruff check .` clean; basedpyright no new diagnostics on touched files.
- [ ] Parity check (non-circular): on this repo, `docgraph check --json` issue set ==
  before this change; and `docgraph check --blocking-only` returns **exactly the set
  of `severity=="error"` findings from an unfiltered full `check`** (NOT a same-type
  filter — that would be tautological and miss an incomplete `blocking_capable_types()`).
  Timed: `--blocking-only` skips the scan.
- [ ] `docgraph check --strict` on this repo stays 0; `make plugin-check`/`make build`
  pass if dist changed.
- [ ] Note for the executor: on completion, promote P1 behavior into
  `docs/architecture/docgraph-engine.md` § Repo-wide discovery & indexing and retire
  this plan + (when P2 also lands) the spec via `doc-retirer`.

## Adversarial Review

**Stage:** plan, post independent red-team (one agent over the P1 plan + spec + code).
Accepted findings folded in:
- **CRITICAL — `--blocking-only` would miss 5 blocker types.** The first draft said
  the error set was "`dangling` + `missing_section`"; there are **7** error-severity
  sites (`checks.py:37,82,100,118,155,191,237` → dangling, cycle, level_violation,
  kind_level_mismatch, schema_skew, missing_section, missing_frontmatter). Fixed:
  `blocking_capable_types()` is the complete set with a **drift-guard test** asserting
  it equals every type that can emit `severity=="error"` (Task 2).
- **CRITICAL — circular parity test.** A "full check filtered to the same types"
  comparison is tautological. Fixed: parity compares `--blocking-only` against all
  `error` findings of an *unfiltered* check (Task 5).
- **IMPORTANT — gate silently dropped advisory surfacing.** Fixed: Task 4 states the
  tradeoff explicitly (gate stops surfacing new advisories for speed; hard contract
  unchanged) and makes `--snapshot` symmetric.
- **MINOR — Task 3 guarded an impossible case.** Re-labeled as optional
  future-regression hardening (no live poisoning path; the index DB doesn't persist
  the graph). The cheap `Index.reference_edges` field is kept (P2 reuses it).
- **MINOR — spy target / flag combos.** Tests patch the module attribute
  `docgraph.references.discover_reference_sources`; `--blocking-only` is rejected with
  both `--types` and `--advisory`.

**Residual:** `_BLOCKING_TYPES={"dangling"}` in the gate is narrower than the true
error set (a pre-existing gate semantics, left unchanged in P1 and recorded for a
later decision).

## Resolution

_Open._ On completion: P1 behavior is promoted into
[docgraph engine architecture](../architecture/docgraph-engine.md) § Repo-wide
discovery & indexing and this plan retired via `doc-retirer`; P2 (incremental build)
gets its own plan.
