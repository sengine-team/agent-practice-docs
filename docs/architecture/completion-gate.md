---
Status: active
Owner: agentic-docs
Created: 2026-06-30
Last verified: 2026-10-16
Kind: architecture
Level: C1
---

# Completion-Verification Gate

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-10-16
- **Read when:** you need how the agentic-docs plugin's SessionStart+Stop hook pair
  keeps the index honest before "done" is claimed, what blocks a stop, and how it
  degrades.
- **Search terms:** completion gate, SessionStart Stop hooks, completion_gate.py,
  session baseline, new dangling blocks, stop_hook_active, changed-markdown set,
  manifest env block, shared embedding daemon, stray private daemon.

Part of the [agentic-docs engine architecture](agentic-docs-engine.md); see the overview
for the subsystem map.

The completion hook blocks a stop only when Markdown changes introduce dangling references.
It covers that narrow condition. Run the full strict documentation check separately.

Source behavior below was verified on October 16. Installed hook execution needs its
own runtime evidence.

The plugin registers its SessionStart and Stop commands in `hooks/hooks.json`.
Both call the stdlib-only `scripts/completion_gate.py`.

The plugin builder packages that script with the hook configuration.

At SessionStart, the hook records the current Git commit and a baseline under the
repository's ignored `.agentic-docs/` directory. It creates the baseline with
`check --blocking-only`.

At Stop, the hook combines committed Markdown changes since that commit with
working-tree Markdown changes. Code-only sessions exit successfully without running
the gate. The `stop_hook_active` input also skips it to prevent a stop loop.

For changed Markdown, the hook explicitly reindexes the repository. It then runs a
JSON check against the session baseline.

This check also uses `--blocking-only`, which skips the full advisory pass. Orphan,
field-conflict and legacy-unverified advisories are therefore no longer reported on
each stop. The result parser can still format advisories if its input contains them.

Only new `dangling` findings cause exit 2 and request that Claude Code block the stop.
Findings already in the loaded baseline do not block.

Other strict-check failures fall outside this hook's blocking set. A successful hook
therefore does not establish a clean strict check.

Missing baselines, missing CLI commands and invalid check JSON skip blocking. Git
commands that return nonzero produce empty output. A failure to write the snapshot
scratch files skips snapshot creation.

These fallbacks keep the hook from proving completion when its inputs are unavailable.
Callers still need the separate completion audit.

Snapshot scratch files are neither written as a transaction nor validated as a
session pair. A failed snapshot can leave a previous baseline, start commit, or both.

If the start commit is missing, the gate still checks working-tree Markdown but omits
committed changes. It can therefore use stale scratch data. These files alone do not
prove that a fresh session baseline was captured.

## The manifest chooses the CLI command

The hook derives its CLI command from the installed plugin manifest's Agentic Docs MCP entry.
For current manifests, the hook removes the final `mcp` argument from the
installed `agentic-docs mcp` or repo-pinned `uvx --from <pin> agentic-docs mcp` invocation.
It retains the selected executable, package pin and environment.
In older manifests, an absolute `agentic-docs-mcp` command with no arguments maps to its sibling `agentic-docs`
console script. Repo-pinned `uvx --from <pin> agentic-docs-mcp` maps to the corresponding
`agentic-docs` command. The older `uv run --project <checkout> ... agentic-docs-mcp` shape
remains supported for plugin caches predating August 4, 2026.

If no manifest command can be translated, the hook uses bare `agentic-docs` from `PATH`.
After a successful translation, it tries that same fallback only when the chosen
command cannot start or returns nonzero without stdout.

A nonzero result with stdout is retained, because it may contain the check's JSON
findings. The fallback can run a different installed version, or produce no usable
check payload when no CLI exists.

## The manifest env block travels with the command

The hook overlays the MCP entry's environment on every CLI subprocess. Fleet manifests
use this to select the shared embedding owner through `AGENTIC_DOCS_EMBED_SOCKET_DIR`,
`AGENTIC_DOCS_EMBED_SOCKET_ID` and `AGENTIC_DOCS_EMBED_CONNECT_ONLY`.

The hook calls the CLI directly, so it must carry any connection settings supplied by
the manifest.

Command and environment travel together in `AgenticDocsInvocation`. The bare `PATH`
fallback retains the same environment.

Without shared-owner settings, a CLI whose defaults allow local semantic startup can
load another model if its semantic dependencies are available. That can create a
private daemon. If it selects a GPU, it can consume additional GPU memory visible in
`gpu-status`.

A manifest without an `env` key yields an empty overlay. Connection settings can also
come from the parent process or an installed launcher.

If `env` is present but is not a string-to-string mapping, the hook skips that
manifest and warns on stderr. It then tries the next manifest. If none provides a
valid invocation, the bare `PATH` fallback has no manifest overlay.

The artifact validator checks this environment shape at build time. A malformed block
fails `make plugin-check`, before it reaches a container. The validator is
`scripts/validate_plugin_artifacts.py` and its `_validate_mcp_env` function.

## Evidence

- Code: `scripts/completion_gate.py`, `hooks/hooks.json`, `scripts/build_plugin.py`
  (`_copy_hooks`), `scripts/validate_plugin_artifacts.py` (`_validate_mcp_env`).
- Tests: `tests/test_completion_gate.py`.
- Verified: 2026-06-30 via `agentic-docs check --strict` (clean) on this repo and
  installed Codex hook `--snapshot` / `--gate` smoke tests.
- Verified: 2026-08-24 via `uv run pytest tests/test_completion_gate.py`
  (46 passed with `tests/test_plugin_packaging.py`), `uv run basedpyright`
  (0 errors), and `make build-plugins-local` followed by
  `scripts/validate_plugin_artifacts.py` against a deliberately malformed `env`.
- Verified: 2026-10-16 by reading `scripts/completion_gate.py`, `hooks/hooks.json`
  and `tests/test_completion_gate.py` at integration checkpoint `58b3cf9`.
  `.venv/bin/python -m pytest tests/test_completion_gate.py -q` passed 27 tests
  in 0.34 seconds. This verifies source and synthetic hook cases; it does not
  establish fresh installed-hook execution or the full integration suite.
