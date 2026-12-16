---
Status: active
Owner: agent-practice-docs
Created: 2026-06-30
Last verified: 2026-12-15
Kind: architecture
Level: C1
---

# Repo-Wide Discovery & Indexing

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Read when:** you need what agent-practice-docs indexes, how build-consumption markdown
  opts out, how non-markdown reference edges are resolved, and the MCP read
  boundary.
- **Search terms:** discovery, roots, include globs, git mode, exclude,
  agent-practice-docs ignore, refers_to edges, non-md scanner, path-escape safety.

Part of the [agent-practice-docs engine architecture](agent-practice-docs-engine.md); see the overview
for the subsystem map.

- **What is indexed.** Discovery (`src/agent_practice_docs/core/discover.py`) selects files using the configured `roots`/`include` filters under the `git`/`fs` mode set in `agent-practice-docs.toml`. The default convention is `agent-index`, and `freshness_days` drives staleness. Git mode includes unignored untracked files when `index_untracked` is true, its default. When that setting is false, authored files must be staged before discovery includes them.
- **Markdown state preflight.** The audited integration runs a preflight before
  CLI index builds, initial MCP index construction and later MCP refreshes.
  It uses the discovery classifier for roots, includes,
  excludes, hard exclusions and ignore markers. Missing tracked paths can be
  classified without opening them; existing files may be read to inspect ignore
  markers. `tracked_missing_from_worktree` findings return exact per-file Git
  actions and block these operations.
  `untracked_markdown_not_indexed` is a nonblocking advisory only when
  `index_untracked` is false.
- **Doctor and library boundaries.** `agent-practice-docs doctor md` exposes the full report. It flags non-canonical `docs/superpowers/**` Markdown. Layout findings alone do not block indexing. The raw `build_index` library function does not run this preflight. Callers must invoke it when they need the CLI/MCP guard.
- **Per-file opt-out.** Build-consumption Markdown, including templates, generated fragments and fixtures, is excluded from the index through a `agent-practice-docs.toml` `exclude` glob or a top-of-file `<!-- agent-practice-docs: ignore -->` marker. It never becomes an unverified node. The ignore marker must appear within the first ten nonblank lines, before the first heading. The live `docs/handoff/**` directory remains excluded by a built-in rule, regardless of configured exclusions.
- **Non-markdown reference edges.** A repo-wide scanner resolves references to indexed docs from non-`.md` sources (e.g. code/config). It creates **resolved-only `refers_to` edges**. Shape-based evidence resolution and the non-md scanner landed together.
  `reference_include` and `reference_exclude` select source files. The scanner skips files over 1,000,000 bytes, binary text and lines over 1,000 characters. Only references to indexed docs become edges, and any specified anchor must exist. Source files become endpoints, not document nodes. This remains reference evidence and does not change the document-search contract. A future `find_code` tool can reuse the scanner.
- **MCP read boundary.** Body fetches run node-gating and path-escape safety
  before any body work, so a read cannot escape the configured roots.

## Sidecar roots and health scans

A sidecar supplies the Markdown roots, config and persisted index. The upstream
checkout supplies application paths for references in the docs. A Git common-dir
pointer lets linked worktrees find the same sidecar. See the
[sidecar walkthrough](../features/sidecar-docs.md) for resolver precedence.

`index-health` compares the persisted baseline with discovery. Its broader inbound
reference scan includes untracked sources, but respects the repository's `exclude`
globs. This scan is separate from the non-Markdown graph scanner that uses
`reference_include` and `reference_exclude`.

## Check performance: reference-scan gating & incremental build

`agent-practice-docs check` rebuilds in a fresh CLI process (no cross-invocation server
cache), so in a large repo the dominant costs are per-doc parse and the repo-wide
reference scan. Two mechanisms keep that cheap without changing results.

- **Reference-scan gating.** The repo-wide non-`.md` reference scan exists only to resolve `orphan` (no-inbound-link) findings. `build_index` therefore takes a `reference_edges` flag (`src/agent_practice_docs/index/indexer.py`) that skips the scan entirely when no consumer needs it. The CLI derives `want_orphan` from the requested check types and passes `reference_edges=want_orphan`. A type filter that omits `orphan`, including `--blocking-only`, skips the scan. `--strict` is kept for compatibility (unbaselined errors already exit 1 by default) and does not change the type filter, so it does not disable the scan.
- **`--blocking-only` check mode.** `agent-practice-docs check --blocking-only` restricts the
  run to the blocking-capable types (`workflows/documents/checks.py` `blocking_capable_types()` is the
  authoritative set), which both shrinks the work and lets the reference scan be
  skipped. It is mutually exclusive with explicit `--types` and `--advisory`.
- **Incremental CLI build.** `index/parse_cache.py` stores raw parses and Git dates.
  `index/indexer.py` derives current nodes, edges and backend rows from them using the
  current config. Every discovered Markdown file is still read and hashed; unchanged files
  can reuse their parses. Config and date changes are re-derived. Version or
  cache corruption invalidates reuse, and a changed file is reparsed. The CLI
  `check` command uses `cache=True`. Equivalence tests compare issues, edges and
  FTS search results with a cold build across supported edit shapes.
- **Persisted baseline.** `index/store/db_baseline.py` reads the persisted document table
  through a read-only SQLite URI for health comparisons. It does not build the
  graph or own parse-cache re-derivation. Reference-source scanning still runs
  when requested; the current builder does not reuse cached reference mentions.

## Evidence

- Code: `src/agent_practice_docs/core/discover.py`, `src/agent_practice_docs/index/md_state.py`, `core/config.py`, `core/references.py`,
  `index/indexer.py` (`reference_edges` gate), `core/path_safety.py`, `retrieval/search.py`
  (`build_doc_payload`), `core/safety.py` (`resolve_within`); `workflows/documents/checks.py`
  (`blocking_capable_types`), `interfaces/cli/` (`--blocking-only`, `cache=True`),
  `index/parse_cache.py` (incremental parses), `index/store/db_baseline.py` (read-only health snapshot).
- Tests: `tests/core/test_discover.py`, `tests/index/test_md_state.py`, `test_config.py`,
  `test_references.py`, `test_indexer_*.py`, `test_path_safety.py`; `test_checks.py`,
  `test_parse_cache.py`, `test_db_baseline.py`,
  `test_incremental_equivalence.py`, `test_hybrid_incremental.py` (equivalence +
  incremental build).
- Verified: 2026-07-03 via `agent-practice-docs check --strict --summary --repo .` (clean)
  and full-suite verification on the Markdown-state preflight branch.

### Source verification on 2026-10-16

The [source audit](../research/data/2026-10-16-discovery-architecture-source-audit.json) verified discovery, preflight placement, reference filtering and incremental cache behavior. Its lexical/cache gate passed 191 tests. Five semantic checks were skipped while semantic loading was disabled. Direct CLI probes confirmed that `--strict` keeps reference discovery enabled, while `--blocking-only` and a `dangling` type filter skip it.

The audit also reproduced a false not-indexed advisory under the default untracked-file policy. Source fix `c9aca69` in isolated integration makes that advisory conditional on `index_untracked=false`. Its 253 scoped diagnostic, CLI and MCP tests passed. Lint, formatting, types, the parent backstop and focused review were clean. Both policy settings preserve source text and Git state.

An actual packaged MCP probe also returned a blocked-state error after creating an index. The corrected `build_tools` now checks Markdown state before creating the index directory or building. `agent_practice_docs_reindex` resolves its database path without creating the parent before that check. The 254 scoped server and CLI tests passed. Registered-MCP regressions cover search, lexical reindex and reindex with health reporting. Blocked first access creates no index directory and leaves an existing index and source bytes unchanged. Further regressions cover tracked-file deletion between preflights, preserving structured errors and omitting health data from failed cached reindex responses, including inspection failures. Both corrections remain in isolated integration; final serial testing, master integration and rollout to production 0.10.1 remain open.

The unpublished replacement package at `cdadc1f` passed native CLI/MCP checks on four invented fixtures under maintained dependency constraints. Doctor matched across both surfaces for default and disabled untracked-file indexing. Five blocked MCP operations preserved source, Git and persisted-index bytes and created no new index directory. All 56 Python modules matched both archives. The private base-only install contains neither Torch nor Sentence Transformers.
