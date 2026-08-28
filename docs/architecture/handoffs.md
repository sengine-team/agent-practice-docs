---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-08-28
Kind: architecture
Level: C1
---

# Session-Continuity Handoffs

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-08-28
- **Read when:** you need the handoff convention — the document & filename shape,
  why pointers are code-spans, the handoff lifecycle and discovery exclusion, when
  to create one, and what the `create-handoff` / `pickup-handoff` skills do.
- **Search terms:** handoff, session continuity, handoff scope, worktree,
  base_commit, supersedes, pointers code-spans, HARD_EXCLUDE_GLOBS, archive
  prune, create-handoff, pickup-handoff, handoff timing, handoff_reason, host.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map. The deterministic mechanics are exposed as MCP tools and a
CLI group documented in [mcp-cli-parity](mcp-cli-parity.md).

A handoff is a plain-markdown document the next agent session reads to resume work
without re-deriving context. The convention and its two skills (`create-handoff`,
`pickup-handoff`) ship in the docgraph plugin and work in any docgraph repo; the
deterministic mechanics live in unit-tested pure functions
(`src/docgraph/handoff.py`) wrapped by both the `docgraph handoff` CLI group and
the `docgraph_handoff_*` MCP tools.

- **Document & filename.** A handoff lives at
  `docs/handoff/<YYYY-MM-DD-HHMMSS>-<slug>.md`. The UTC, second-precision timestamp
  prefix is the **single sort key** (lexical sort = chronological); the slug is
  descriptive and never used for ordering. Frontmatter is quoted and carries a
  stable `scope` label, `worktree` metadata, `branch`, `base_commit` (the `git HEAD`
  at write time — the anchor a resume uses to compute drift), `supersedes` (the
  prior handoff filename in the same scope/worktree, or empty), `handoff_reason`
  (why this handoff was written — `stopping`, `context_limit`, `agent_switch`,
  `user_requested`, or `material_resume_change`), and `host` (the agent harness
  that wrote it, e.g. `claude-code` or `codex`). Both are self-reported by the
  writing agent; no host integration is required. The body is a fixed
  H2 template — Goal / Done / Not yet done / Failed approaches / Key decisions /
  Current state / Pointers / Resume steps / Setup & warnings — where "failed
  approaches" and "pointers, not duplication" carry the most value.
- **Scope & worktrees.** `scope` is the durable human-chosen workstream identity
  (`main-docs-cleanup`, `release-prep`, etc.); `worktree` is an exact-path filter and
  audit hint, not the identity. This lets separate workstreams run in parallel across
  worktrees and also permits multiple open handoffs on `main` as long as their
  scopes differ. `docgraph handoff list` / `docgraph_handoff_list` list all active
  handoffs with path, scope, worktree, and branch so agents can choose deliberately
  instead of collapsing the repo to one global singleton.
- **Pointers are backtick code-spans, never markdown links.** This keeps a handoff
  from emitting a graph edge (so it can never produce a `dangling` strict-CI error)
  and reads cleanly in any agent. The tradeoff — backticks opt out of link
  validation, so a moved pointer rots silently — is mitigated by `pickup-handoff`
  existence-checking every `## Pointers` path at resume, not by docgraph.
- **Lifecycle & indexing.** A handoff is born `active`; when a successor names it in
  `supersedes:`, only that named predecessor flips `active → retired` (a parallel
  session's active handoff is never clobbered) and is moved to
  `docs/_archive/handoff/`, rewritten with the **valid** enums `kind: archive` /
  `status: retired`. The live `docs/handoff/**` dir is excluded from discovery by a
  **hard engine built-in** (`discover.HARD_EXCLUDE_GLOBS`, applied unconditionally in
  `_excluded` regardless of a repo's `docgraph.toml` `exclude`), so its descriptive
  `kind: handoff` is never parsed and a stray link cannot break `--strict` — and no
  per-repo config is needed (the prior opt-in `exclude = ["docs/handoff/**"]` rule was
  a footgun repos forgot). The built-in is scoped to the live dir only:
  `docs/_archive/handoff/` is a different path, **not** matched, so retired handoffs
  stay searchable history. The archive is pruned to the newest N (default 20); git
  history retains the rest. A deliberately dropped handoff is set `abandoned`.
- **Timing.** Create a handoff when stopping, switching agents or worktrees,
  context is running low, the user asks for one, or the active handoff no longer
  matches the current resume shape. A commit finishing is not itself a trigger: if
  the user asks for more passes and none of those stop signals apply, keep working
  instead of handing off after every commit.
- **Timing is guidance and two self-reported fields, not an engine feature.** Two
  pieces were considered and deliberately dropped. A `context_state` frontmatter
  field was dropped because no host exposes context-window state to the agent, so
  it would read `unknown` in every handoff. A `docgraph handoff should-create`
  helper was dropped because it can know nothing the calling agent does not
  already pass it: `src/docgraph/handoff.py` imports neither git nor
  `subprocess`, and drift detection lives in the `pickup-handoff` skill by
  design, so such a helper would derive its recommendation entirely from
  caller-asserted inputs and add a round trip without adding information.
- **The two skills.** `create-handoff` selects or creates a scope, writes the new
  handoff, runs a secret-scan gate (refuses to commit a detected key/token/PEM),
  retires the named predecessor in that same scope/worktree, prunes the archive,
  and lands everything with a scoped
  `git add docs/handoff/ docs/_archive/handoff/` (never `git add -A`, so a contested
  primary tree stays safe and the predecessor's deletion is staged alongside the new
  file). It finishes by printing the prompt to send after `/clear` in Claude or
  Codex format. `pickup-handoff` selects the scoped active handoff (loud on malformed
  frontmatter, lists/asks when scope is ambiguous, warns on >1 active in the same
  scope/worktree), reads it, then drift-checks: it first lists changed files for
  `<base_commit>..HEAD`, treats deltas touching only `docs/handoff/**` and
  `docs/_archive/handoff/**` as non-actionable handoff-landing drift, and inspects
  `git log`/`diff` only when non-handoff paths changed (skipped with a warning when
  the anchor is unreachable after a rebase/squash/shallow clone). It also existence
  checks every pointer. It never flips status — the handoff stays `active` until a
  successor captures its state.

## Evidence

- Code: `src/docgraph/handoff.py`, `discover.py` (`HARD_EXCLUDE_GLOBS`);
  `skills/create-handoff`, `skills/pickup-handoff`.
- Tests: `tests/test_handoff.py`, `test_server.py` (handoff CLI + MCP tools),
  `test_discover.py` (hard-exclude built-in).
- Verified: 2026-08-28 for the timing section — `handoff_reason` and `host` ship
  while `context_state` does not, and `src/docgraph/handoff.py` imports neither
  git nor `subprocess`, which is why no `should-create` helper exists.
  2026-07-03 for the rest; scoped handoff selection/listing, actionable drift
  wording, and post-`/clear` pickup prompts are covered by `tests/test_handoff.py`
  and `tests/test_server.py`.
