---
Status: implemented
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: C1
---

# Completion-Verification docgraph Gate — Design

## Agent Index

- **Kind:** spec
- **Status:** implemented
- **Level:** C1
- **Read when:** implementing the SessionStart/Stop docgraph completion hooks or
  the superpowers-adapter completion clause.
- **Last verified:** 2026-06-26
- **Search terms:** completion gate, stop hook, session start, reindex, baseline,
  new vs known, plugin hook, verification-before-completion.

## Problem

"Done" can be claimed with a stale docgraph index or a change that introduced a
dangling link / new conflict. Completion verification should guarantee the graph
reflects reality — but only for work that actually touched docs, and only
blocking on issues **this change introduced**, never pre-existing debt.

The red-team established the hard constraints: a Stop hook alone has no "before"
state (so it cannot tell new from pre-existing); `git status --porcelain` misses
**committed** `.md` changes; `.claude/` and `.docgraph/` are gitignored (no
committed baseline home); `scripts/` is excluded from the dist; the `docgraph`
console script is not on PATH (only the MCP server installs via `uvx`); Stop
hooks can loop without a `stop_hook_active` guard; and `IndexHealthFinding` has no
id (so abandonment can't be baseline-diffed). The design must satisfy all of
these.

## Goals

- After any `.md` change in a session, completion verification reindexes and runs
  `docgraph check`, blocking the completion claim **only** on a **newly
  introduced** `dangling` and surfacing new advisories
  (`field_conflict`/`orphan`/`legacy_unverified`) for acknowledgment.
- Automatic enforcement via a docgraph **plugin** hook pair (shareable; `.claude/`
  is gitignored so per-repo settings won't travel), plus a documented
  skill-wiring complement.
- No-op for code-only sessions; never blocks on pre-existing debt; never loops.

## Non-goals

- Including `abandonment_candidate`/`index_health` findings in the gate's
  new-vs-known diff (no finding id; near-always-zero within a single session).
  The gate covers `docgraph check` issues only.
- Blocking on advisories (only a new `dangling` blocks).
- A committed baseline file (the session-scoped scratch snapshot replaces it).

## Design

### SessionStart + Stop hook pair (plugin)

**SessionStart hook** → `scripts/completion_gate.py --snapshot`:
- record `git rev-parse HEAD` → `.docgraph/session-start-sha` (gitignored scratch).
- `docgraph check --update-baseline .docgraph/session-baseline.json` — capture the
  CURRENT issue set as the "known" baseline (CLI surface confirmed to exist;
  `classify_baseline`).
- degrade-safe: any failure → write nothing; the Stop hook then degrades to
  non-blocking.

**Stop hook** → `scripts/completion_gate.py --gate` (reads hook JSON on stdin):
1. If `stop_hook_active` is true (re-entry) → exit 0 (never loop).
2. Compute changed markdown = (`git diff --name-only <session-start-sha>..HEAD`
   ∪ `git status --porcelain` paths) filtered to `*.md`. **If none → exit 0
   silently** (code-only work unaffected; committed `.md` is caught via the
   start-sha diff).
3. `docgraph reindex`.
4. `docgraph check --baseline .docgraph/session-baseline.json --strict` — with the
   baseline, only **new** errors (a new `dangling`) make it exit nonzero →
   **block** the stop (`{"decision":"block","reason": <new dangling list + fix
   hint>}`). Print new advisories (field_conflict/orphan/legacy_unverified) in the
   reason/transcript for acknowledgment; advisories never block.
5. Degrade-safe: missing snapshot / git / docgraph error → emit a non-blocking
   warning, exit 0.

`reindex` writes only `.docgraph/` (gitignored) so it cannot change the working
tree or re-trigger the `.md` gate.

### Invocation

The plugin installs the MCP server via `uvx --from 'docgraph-mcp[...] @
git+...@vX'`; the `docgraph` console script is not on PATH. The hook script
invokes docgraph through the **same uvx pin** (`uvx --from '<same spec>' docgraph
...`). Cold-start resolve cost is paid only on `.md`-touching stops (the gate
short-circuits otherwise). The script resolves the pin from the plugin manifest /
`${CLAUDE_PLUGIN_ROOT}` rather than hardcoding a version.

### Plugin packaging

- Declare the two hooks in the plugin (`plugin.json` `hooks` / a
  `hooks/hooks.json` using `${CLAUDE_PLUGIN_ROOT}`). **The exact plugin-hook
  schema must be confirmed against the installed Claude Code version before
  implementation** — it is not exercised anywhere in this repo today.
- `scripts/build_plugin.py` must copy `scripts/completion_gate.py` into the plugin
  artifact (it is NOT shipped by pip/uvx — `pyproject.toml` excludes `/scripts`).
- `validate_plugin_artifacts.py` asserts the hook script + hook declaration are
  present.

### Skill-wiring complement (documented, not primary)

`superpowers-adapter` postflight + a DOCGRAPH.md "completion verification" clause
document the manual gate (reindex + `check --baseline` against the session
snapshot) for agents not driven by the hook. The hook is the automatic backstop;
the skill text is the human-followable description. (Skill-only enforcement is
explicitly the weaker layer; the hook is primary.)

## Error handling

- No `.md` changed, or `stop_hook_active` → exit 0.
- Missing snapshot (SessionStart didn't run) / git absent / docgraph error →
  non-blocking warning. The gate only ever hard-blocks on a confirmed **new**
  `dangling`.
- Forward links to not-yet-created docs that legitimately dangle → block once;
  the human resolves or the re-entry (`stop_hook_active`) degrades to
  non-blocking so the session can't wedge.

## Testing

- `completion_gate.py` unit: `--snapshot` writes sha + baseline; `--gate` with no
  `.md` → exit 0 silent; new `dangling` → block JSON; advisory-only → exit 0 with
  surfaced summary; `stop_hook_active` → exit 0; missing baseline/git → non-blocking
  warning; committed-`.md`-since-start detected via the sha diff.
- Packaging: a test asserting the plugin declares both hooks and the build copies
  `completion_gate.py` into the artifact.

## Adversarial Review

- **Plugin-hook schema unverified.** Mitigation: flagged as a must-confirm before
  implementation; the script itself is schema-independent and unit-testable
  standalone, so only the declaration/packaging depends on the confirmation.
- **Cold-start uvx cost on every doc-stop.** Mitigation: `.md` gate short-circuits
  non-doc work; reuse the resolved environment where possible; acceptable for the
  safety it buys.
- **Committed-`.md` blind spot.** Mitigation: diff against the recorded
  session-start sha (not porcelain alone).
- **Pre-existing-debt false blocks.** Mitigation: the SessionStart baseline makes
  the diff strictly new-vs-known; without a baseline the gate degrades to
  non-blocking (never blocks on unknown-provenance issues).
- **Loop wedging.** Mitigation: `stop_hook_active` short-circuit.
- **Scratch under gitignored `.docgraph/`.** Intentional: session-scoped, not
  shared, and rebuilt by SessionStart each session.
- **Redundancy with skill-wiring.** Accepted: the hook is the can't-skip backstop;
  both are idempotent and cheap on a clean tree.

## Resolution

Implemented 2026-06-26. `scripts/completion_gate.py` (`--snapshot`/`--gate`,
injected docgraph runner reading the real `baseline_issues.new` schema,
OSError-degrade-safe); plugin `hooks/hooks.json` (SessionStart+Stop, exec form,
`${CLAUDE_PLUGIN_ROOT}`, Stop exit-2; schema confirmed against current Claude
Code docs); packaged via `scripts/build_plugin.py` `_copy_hooks` + validated;
superpowers-adapter/DOCGRAPH.md clause. Tests: `tests/test_completion_gate.py`,
`tests/test_plugin_packaging.py`. **Follow-up:** wire the uvx pin in
`_uvx_docgraph` for uvx-only installs (currently PATH `docgraph` + OSError
degrade), and verify the plugin hook with one live SessionStart/Stop fire on a
real plugin install.
