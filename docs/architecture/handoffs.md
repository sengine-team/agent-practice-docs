---
Status: active
Owner: agent-practice-docs
Created: 2026-06-30
Last verified: 2026-12-15
Kind: architecture
Level: C1
---

# Session-Continuity Handoffs

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Read when:** you need the handoff convention — the document & filename shape,
  why pointers are code-spans, the handoff lifecycle and discovery exclusion, when
  to create one, and what the `create-handoff` / `pickup-handoff` skills do.
- **Search terms:** handoff, session continuity, handoff scope, worktree,
  base_commit, supersedes, pointers code-spans, HARD_EXCLUDE_GLOBS, archive
  prune, create-handoff, pickup-handoff, handoff timing, handoff_reason, host.

A handoff is a plain Markdown document that the next agent session reads to resume work without re-deriving context. The convention and its two skills (`create-handoff`, `pickup-handoff`) ship in the agent-practice-docs plugin and work in any agent-practice-docs repo. Deterministic mechanics live in unit-tested pure functions (`src/agent_practice_docs/workflows/documents/handoff.py`). Both the `agent-practice-docs handoff` CLI group and the `agent_practice_docs_handoff_*` MCP tools wrap those functions.

This subsystem is part of the [agent-practice-docs engine architecture](agent-practice-docs-engine.md); see that overview for the subsystem map. The deterministic mechanics are exposed as MCP tools and a CLI group documented in [mcp-cli-parity](mcp-cli-parity.md).

- **Document and filename.** A handoff lives at `docs/handoff/<YYYY-MM-DD-HHMMSS>-<slug>.md`. Its UTC timestamp prefix has second precision and is the **single sort key** (lexical sort = chronological). Its slug is descriptive and never affects ordering. Quoted frontmatter carries a stable `scope` label; `worktree` metadata; `branch`; `base_commit` (the `git HEAD` at write time — the anchor a resume uses to compute drift); `supersedes` (the prior handoff filename in the same scope/worktree, or empty); `handoff_reason` (why this handoff was written — `stopping`, `context_limit`, `agent_switch`, `user_requested`, or `material_resume_change`); and `host` (the agent harness that wrote it, such as `claude-code` or `codex`). The writing agent self-reports both fields; no host integration is required. The body follows a fixed H2 template — Goal / Done / Not yet done / Failed approaches / Key decisions / Current state / Pointers / Resume steps / Setup & warnings — where “failed approaches” and “pointers, not duplication” carry the most value.

- **Scope and worktrees.** `scope` is the durable, human-chosen workstream identity (`main-docs-cleanup`, `release-prep`, etc.). `worktree` is an exact-path filter and audit hint, not the identity. Separate workstreams can run in parallel across worktrees. Multiple open handoffs can also be on `master` when their scopes differ. `agent-practice-docs handoff list` / `agent_practice_docs_handoff_list` list all active handoffs with path, scope, worktree, and branch. Agents use that information to choose deliberately instead of collapsing the repo to one global singleton.

- **Pointers use backtick code spans, never Markdown links.** This prevents a handoff from emitting a graph edge, so it can never produce a `dangling` strict-CI error. It also reads cleanly in any agent. The tradeoff is that backticks opt out of link validation, so a moved pointer can rot silently. At resume, `pickup-handoff` existence-checks every `## Pointers` path to mitigate that risk. Agent Practice Docs does not mitigate it.

- **Lifecycle.** A handoff is born `active`. When a successor names it in `supersedes:`, only that named predecessor changes from `active → retired`. It moves to `docs/_archive/handoff/` and is rewritten with the valid enums `kind: archive` / `status: retired`. A parallel session’s active handoff is never clobbered. A deliberately dropped handoff is set `abandoned`.

- **Live-directory exclusion.** The live `docs/handoff/**` directory is excluded from discovery by a hard engine built-in: `discover.HARD_EXCLUDE_GLOBS`. `_excluded` applies it unconditionally, regardless of a repo’s `agent-practice-docs.toml` `exclude`. Its descriptive `kind: handoff` is therefore never parsed, and a stray link cannot break `--strict`. No per-repo configuration is needed. The prior opt-in `exclude = ["docs/handoff/**"]` rule was easy for repos to omit.

- **Archive retention.** The built-in applies only to the live directory. `docs/_archive/handoff/` is a different path and is not matched, so retired handoffs remain searchable history. The archive is pruned to the newest N handoffs, with a default of 20. Git history retains the rest.

- **Timing.** Create a handoff when stopping or switching agents or worktrees. Also create one when context is running low, the user asks for one, or the active handoff no longer matches the current resume shape. A finished commit alone does not trigger one. If the user asks for more passes and none of those stop signals applies, keep working instead of handing off after every commit.

- **Timing is guidance and two self-reported fields, not an engine feature.** Two pieces were considered and deliberately dropped. A `context_state` frontmatter field was dropped because no host exposes context-window state to the agent. It would therefore read `unknown` in every handoff. A `agent-practice-docs handoff should-create` helper was dropped because it can know nothing the calling agent does not already pass. `src/agent_practice_docs/workflows/documents/handoff.py` imports neither git nor `subprocess`, and drift detection lives in the `pickup-handoff` skill by design. The helper would derive its recommendation entirely from caller-asserted inputs and add a round trip without adding information.

- **`create-handoff`.** The skill selects or creates a scope, writes the new handoff, and runs a secret-scan gate that refuses to commit a detected key, token, or PEM. It retires the named predecessor in that same scope/worktree and prunes the archive. The commit names the new file, the retired predecessor, its surviving archive copy and any tracked archives removed by pruning. On first use the new file can be the only path. The skill uses the same file list for staging and for `git commit --only`, so another workstream's staged files stay in the index. It finishes by printing the prompt to send after `/clear` in Claude or Codex format.

- **`pickup-handoff`.** The skill selects the scoped active handoff. It is loud on malformed frontmatter, lists and asks when scope is ambiguous, and warns on more than one active handoff in the same scope/worktree. It reads the handoff, then drift-checks it. It first lists changed files for `<base_commit>..HEAD` and treats deltas touching only `docs/handoff/**` and `docs/_archive/handoff/**` as non-actionable handoff-landing drift. It inspects `git log` and `diff` only when non-handoff paths changed. It skips that inspection with a warning when the anchor is unreachable after a rebase, squash, or shallow clone. It also existence-checks every pointer. It never changes status: the handoff stays `active` until a successor captures its state.

## Handoffs in a sidecar

CLI and MCP handoff operations resolve their document paths under the sidecar
when one is linked. Pointer checks also look in the upstream checkout, so
handoffs can cite both governed docs and application files. See the
[sidecar walkthrough](../features/sidecar-docs.md) for workspace setup.

## Verification on 2026-10-16

The handoff regression check passed 63 tests, with 132 deselected, in 1.59
seconds. It covered filename ordering, scoped selection and listing, pointer
checks, masked secret findings, retirement, pruning, live-directory exclusion,
and the CLI/MCP wrappers. The existing archive-discovery and normal-document
tests verify that the hard exclusion does not extend to those paths. These are
synthetic source tests, not a new installed runtime or a successor handoff.

The [handoff-family decision](../decisions/2026-10-16-handoff-tool-family.md)
retains seven explicit MCP tools. Retirement and pruning require `confirm: true`
on the MCP surface. The skills choose the predecessor within the selected scope
and worktree; the pure retirement helper does not independently validate that
relationship or discover a successor from its frontmatter. Writing `supersedes`
alone does not retire a file. Creation calls the retirement operation explicitly.
Pruning with `keep <= 0` deletes nothing.

Reproduce the scoped source check with:

```sh
uv run pytest -q tests/workflows/documents/test_handoff.py tests/core/test_discover.py tests/interfaces/mcp/maintenance/test_handoff_tools.py -k 'handoff or hard_exclude'
```

## Evidence

- Code: `src/agent_practice_docs/workflows/documents/handoff.py`, `core/discover.py` (`HARD_EXCLUDE_GLOBS`);
  `skills/create-handoff`, `skills/pickup-handoff`.
- Tests: `tests/workflows/documents/test_handoff.py`, `tests/interfaces/mcp/maintenance/test_handoff_tools.py`
  (handoff CLI + MCP tools),
  `test_discover.py` (hard-exclude built-in).
- Verified: 2026-08-28 for the timing section — `handoff_reason` and `host` ship
  while `context_state` does not, and `src/agent_practice_docs/workflows/documents/handoff.py` imports neither
  git nor `subprocess`, which is why no `should-create` helper exists.
  2026-07-03 for the rest; scoped handoff selection/listing, actionable drift
  wording, and post-`/clear` pickup prompts are covered by `tests/workflows/documents/test_handoff.py`
  and `tests/interfaces/mcp/maintenance/test_handoff_tools.py`.
