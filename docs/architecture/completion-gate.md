---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-06-30
Kind: architecture
Level: C1
---

# Completion-Verification Gate

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-30
- **Read when:** you need how the docgraph plugin's SessionStart+Stop hook pair
  keeps the index honest before "done" is claimed, what blocks a stop, and how it
  degrades.
- **Search terms:** completion gate, SessionStart Stop hooks, completion_gate.py,
  session baseline, new dangling blocks, stop_hook_active, changed-markdown set.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map.

A docgraph plugin SessionStart+Stop hook pair (`hooks/hooks.json` driving
`scripts/completion_gate.py`) keeps the index honest before "done" is claimed, but
only for sessions that touched docs. At SessionStart, `--snapshot` records `git
rev-parse HEAD` and the known-issue baseline under gitignored `.docgraph/` scratch.
At Stop, `--gate` computes the changed-markdown set as the union of `git diff
<start-sha>..HEAD` (committed) and `git status --porcelain` (working tree); if no
`.md` changed it exits 0 silently, so code-only work is unaffected. When docs
changed it reindexes, runs `docgraph check` against the session baseline, and
blocks the stop (exit 2) only on a **newly introduced** `dangling`, surfacing new
`field_conflict`/`orphan`/`legacy_unverified` advisories on stderr without
blocking — pre-existing debt never blocks. It honors `stop_hook_active` to avoid
loops and degrades to non-blocking on any missing-snapshot/git/docgraph error. The
hook derives the docgraph CLI runner from the installed plugin manifest, translating
the `docgraph-mcp` MCP server entry point to the `docgraph` CLI entry point. Local
and client installs name an installed console script by absolute path, so the hook
uses the sibling `<same dir>/docgraph`; repo-pinned installs use
`uvx --from <pin> docgraph`. The `uv run --project <checkout> ... docgraph`
translation is kept for plugin caches still holding a pre-2026-08-04 manifest.
Losing a translation is not a loud failure — the hook falls back to a bare
`docgraph` on `PATH`, which is a silently wrong version where one exists and an
empty gate payload where one does not. The script is stdlib-only;
`scripts/build_plugin.py` (`_copy_hooks`) packages both files into the plugin
artifact.

## Evidence

- Code: `scripts/completion_gate.py`, `hooks/hooks.json`, `scripts/build_plugin.py`
  (`_copy_hooks`).
- Tests: `tests/test_completion_gate.py`.
- Verified: 2026-06-30 via `docgraph check --strict` (clean) on this repo and
  installed Codex hook `--snapshot` / `--gate` smoke tests.
