---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-06-30
Kind: architecture
Level: C1
---

# Repo-Wide Discovery & Indexing

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-30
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

## Evidence

- Code: `src/docgraph/discover.py`, `config.py`, `references.py`, `indexer.py`,
  `path_safety.py`.
- Tests: `tests/test_discover.py`, `test_config.py`, `test_references.py`,
  `test_indexer.py`, `test_path_safety.py`.
- Verified: 2026-06-30 via `docgraph check --strict` (clean) on this repo.
