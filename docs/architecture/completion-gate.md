---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-08-24
Kind: architecture
Level: C1
---

# Completion-Verification Gate

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-08-24
- **Read when:** you need how the docgraph plugin's SessionStart+Stop hook pair
  keeps the index honest before "done" is claimed, what blocks a stop, and how it
  degrades.
- **Search terms:** completion gate, SessionStart Stop hooks, completion_gate.py,
  session baseline, new dangling blocks, stop_hook_active, changed-markdown set,
  manifest env block, shared embedding daemon, stray private daemon.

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

## The manifest env block travels with the command

The hook also reads the MCP server entry's `env` block and overlays it on the
environment of every `docgraph` subprocess it runs. That block is where a fleet
install pins the shared embedding daemon: `DOCGRAPH_EMBED_SOCKET_DIR`,
`DOCGRAPH_EMBED_SOCKET_ID` and `DOCGRAPH_EMBED_CONNECT_ONLY`. The hook shells out
to the CLI instead of going through the MCP server, so it is the only thing that
can carry those settings across. Drop them and the CLI takes its own defaults: it
spawns a private embedding daemon on `/tmp/docgraph-<uid>` and loads a second copy
of the model, which shows up as a stray daemon holding GPU memory in `gpu-status`.
Command and env therefore travel together as one `DocgraphInvocation`, and the
bare-`PATH` fallback keeps the same env, because the env chooses which daemon to
talk to rather than which binary to run.

A manifest with no `env` key at all is normal and yields an empty overlay. A
manifest whose `env` is present but is not a string-to-string mapping is skipped
with a warning on stderr, so the next manifest still gets a chance; the warning
matters because if every manifest is malformed the hook lands on the bare `PATH`
fallback with no env, which is the private-daemon spawn described above.
`scripts/validate_plugin_artifacts.py` checks the same shape at build time so a
malformed block fails `make plugin-check` rather than reaching a container.

## Evidence

- Code: `scripts/completion_gate.py`, `hooks/hooks.json`, `scripts/build_plugin.py`
  (`_copy_hooks`), `scripts/validate_plugin_artifacts.py` (`_validate_mcp_env`).
- Tests: `tests/test_completion_gate.py`.
- Verified: 2026-06-30 via `docgraph check --strict` (clean) on this repo and
  installed Codex hook `--snapshot` / `--gate` smoke tests.
- Verified: 2026-08-24 via `uv run pytest tests/test_completion_gate.py`
  (46 passed with `tests/test_plugin_packaging.py`), `uv run basedpyright`
  (0 errors), and `make build-plugins-local` followed by
  `scripts/validate_plugin_artifacts.py` against a deliberately malformed `env`.
