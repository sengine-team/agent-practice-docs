---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-07-03
Kind: architecture
Level: C1
---

# Repo-Wide Discovery & Indexing

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-07-03
- **Read when:** you need what docgraph indexes, how build-consumption markdown
  opts out, how non-markdown reference edges are resolved, and the MCP read
  boundary.
- **Search terms:** discovery, roots, include globs, git mode, exclude,
  docgraph ignore, refers_to edges, non-md scanner, path-escape safety.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map.

- **What is indexed.** Discovery (`src/docgraph/discover.py`) walks the configured
  `roots`/`include` globs under the `git`/`fs` mode set in `docgraph.toml`. The
  default convention is `agent-index`; `freshness_days` drives staleness.
- **Markdown state preflight.** Git-mode index builds run an existence-safe
  Markdown state preflight before reading candidate files. The preflight uses the
  same roots/include/exclude/hard-exclude/ignore-marker classifier as normal
  discovery, but it can classify tracked paths that are missing from the worktree
  without opening them. Indexing-blocking findings such as
  `tracked_missing_from_worktree` return exact per-file Git actions and stop
  Git-mode index builds before file reads. Advisory findings such as
  `untracked_markdown_not_indexed` explain why new authored docs are not
  searchable until staged. `docgraph doctor md` exposes the full report
  proactively and also flags non-canonical `docs/superpowers/**` Markdown; those
  doctor-only layout findings do not block normal indexing unless they also have
  a separate indexing-blocking cause.
- **Per-file opt-out.** Build-consumption markdown (templates, generated
  fragments, fixtures) is excluded from the index via a `docgraph.toml` `exclude`
  glob or a top-of-file `<!-- docgraph: ignore -->` marker, so it never becomes
  an unverified node.
- **Non-markdown reference edges.** A repo-wide scanner resolves references to
  indexed docs from non-`.md` sources (e.g. code/config) as **resolved-only
  `refers_to` edges** (shape-based evidence resolution and the non-md scanner
  landed together). This is reference evidence only — it does not change the
  doc-search contract, and a future `find_code` tool can reuse the same scanner.
- **MCP read boundary.** Body fetches run node-gating and path-escape safety
  before any body work, so a read cannot escape the configured roots.

## Check performance: reference-scan gating & incremental build

`docgraph check` rebuilds in a fresh CLI process (no cross-invocation server
cache), so in a large repo the dominant costs are per-doc parse and the repo-wide
reference scan. Two mechanisms keep that cheap without changing results.

- **Reference-scan gating.** The repo-wide non-`.md` reference scan exists only to
  resolve `orphan` (no-inbound-link) findings, so `build_index` takes a
  `reference_edges` flag (`src/docgraph/indexer.py`) that skips the scan entirely
  when no consumer needs it. The CLI derives `want_orphan` from the requested
  check types and passes `reference_edges=want_orphan`; an error-only or
  `--blocking-only` run skips the scan as dead work.
- **`--blocking-only` check mode.** `docgraph check --blocking-only` restricts the
  run to the blocking-capable types (`checks.py` `blocking_capable_types()` is the
  authoritative set), which both shrinks the work and lets the reference scan be
  skipped. It is mutually exclusive with explicit `--types` and `--advisory`.
- **Incremental CLI build.** The fresh-process build caches the raw per-doc parse
  (`src/docgraph/parse_cache.py`) and re-derives everything else
  (`src/docgraph/db_baseline.py`), so an unchanged corpus reparses nothing while
  staying behaviorally identical to a cold build. The `check` command runs with
  `cache=True`; invalidation falls back to a full build on any mismatch. A
  property test pins byte-for-byte equivalence between incremental and cold builds.

## Evidence

- Code: `src/docgraph/discover.py`, `src/docgraph/md_state.py`, `config.py`, `references.py`,
  `indexer.py` (`reference_edges` gate), `path_safety.py`; `checks.py`
  (`blocking_capable_types`), `cli.py` (`--blocking-only`, `cache=True`),
  `parse_cache.py`, `db_baseline.py` (incremental build).
- Tests: `tests/test_discover.py`, `tests/test_md_state.py`, `test_config.py`,
  `test_references.py`, `test_indexer.py`, `test_path_safety.py`; `test_checks.py`,
  `test_parse_cache.py`, `test_db_baseline.py`,
  `test_incremental_equivalence.py`, `test_hybrid_incremental.py` (equivalence +
  incremental build).
- Verified: 2026-07-03 via `docgraph check --strict --summary --repo .` (clean)
  and full-suite verification on the Markdown-state preflight branch.
