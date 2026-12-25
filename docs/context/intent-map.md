---
Status: active
Owner: agent-practice-docs
Created: 2026-06-25
Last verified: 2026-12-25
Kind: process
Level: I1
---

# Intent Map

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-25
- **Read when:** deciding what to build next, or checking whether a direction is
  active, deferred, rejected, blocked, or needs an owner decision.
- **Search terms:** intent map, active bets, deferred work, rejected directions,
  needs owner decision, do-not-build, status conflict.

## Active bets

- **Durable memory surface** (`active`, proposed 2026-06-25) — a repo-committed,
  scoped memory store that agents search and cite, in place of per-machine memory
  files that do not travel with the repo. Indexing, search, show, status, bounded
  wakeup and evidence-backed promotion shipped in 0.11.0. The
  [memory V1 design](../specs/2026-10-16-scoped-memory-v1.md) holds the contract
  and the remaining acceptance work. Background is in the
  [agent-memory-systems research](../research/2026-06-25-agent-memory-systems-and-agent-practice-docs-extension.md).
- **Portable discovery and a durable semantic index** (`implemented`, 2026-08-29) —
  the daemon answers busy instead of holding a connection, the hybrid index
  commits vectors per document group, and search results name the backend that
  served them. See the
  [design spec](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md)
  and [plan](../plans/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md).
  Fresh-session and fresh-worktree acceptance is still open.
- **Writing checker engine** (`implemented`, approved 2026-11-24) — `agent-practice-docs
  writing check`, `prepare`, `verify-edit` and `link-commits` run from this package.
  See the [design](../specs/2026-11-24-writing-checker-engine.md) and the
  [writing standard and freeze contract](../architecture/writing-standard.md#the-writing-checker-engine).
- **Machine semantic settings and remote embedding** (`active`, 2026-12-01) — one
  settings file per machine selects the daemon, device and fallback. See the
  [design](../specs/2026-12-01-machine-semantic-settings.md).
- **Small, layered modules** (`active`, 2026-12-01) — keep package boundaries
  honest and tests runnable per module. See the
  [modularization spec](../specs/2026-12-01-package-modularization.md) and the
  [sprawl reduction plan](../plans/2026-12-01-sprawl-reduction.md).
- **Git-backed document history** (`proposed`, 2026-06-26) — a separate subsystem
  that indexes Git history so agents can search how docs changed, kept distinct
  from current-truth retrieval. The
  [scope decision](../decisions/2026-10-16-conditional-document-history.md) defers
  it until document-evolution queries become a product goal. See the
  [research](../research/2026-06-26-git-backed-doc-history-research.md).

The retrieval default is settled: bge-m3 stays on CPU without default reranking,
under the [measured decision](../decisions/2026-10-16-retain-bge-cpu-retrieval.md).
Links to files outside a repository follow the
[external links decision](../decisions/2026-10-16-external-repository-links.md). The
[MCP responsiveness plan](../plans/2026-11-07-mcp-search-responsiveness.md) and the
[document-context gap research](../research/2026-06-27-agent-doc-context-management-gaps.md)
give background.

> Status-conflict detection, the `field_conflict` `last_verified` fix,
> abandonment detection, and the completion-verification gate shipped (v0.5.0) and
> were retired into [architecture](../architecture/agent-practice-docs-engine.md) § Governance
> & lifecycle engines on 2026-06-26; their forward-looking residue is in Deferred
> work below.
>
> The **async semantic daemon** and the **`agent-practice-docs check` reference-scan gating +
> incremental CLI build** both shipped and were retired into architecture on
> 2026-06-30 — the daemon into
> [retrieval-semantic](../architecture/retrieval-semantic.md), the check-perf work
> into [discovery-indexing](../architecture/discovery-indexing.md) § Check
> performance.

## Deferred work

The [October 16 conditional-defect audit](../decisions/2026-10-16-conditional-defect-audit.md) preserves the conditions below and verifies the configured-path repair in source. Its bounded probes and corpus scan do not establish universal absence of contention or date-format defects.

- **Cross-worktree daemon sharing** — residual risk recorded when the dogfood-
  hardening work shipped: the embedding daemon is keyed per user/device/model, but
  concurrent worktrees on one host can still contend for the shared model.
  Deferred until it bites; the honest lexical fallback limits the effect.
- **Abandonment per-doc subject mapping** — the shipped `subject_pathspec` is
  coarse (repo-minus-docs), so unrelated churn in the same subject tree can flag a
  spec. Config-narrowable `subject_paths` + advisory, human-gated triage mitigate
  it; a narrower per-doc subject map is unbuilt. (From the retired abandonment-
  detection spec's Adversarial Review.)
  Source commit `3407605` now makes configured `subject_paths` effective for both velocity and churn. Previously the field was accepted but ignored. This repairs the stated mitigation; it does not build per-document mapping or update installed consumers.
- **`last_verified` non-zero-padded-date false-positive** — `_parse_temporal`
  parses only ISO dates, so a non-zero-padded value (`2026-6-26`) falls back to raw
  scalar comparison and can false-positive a `field_conflict` against `2026-06-26`.
  Accepted (YAGNI) when the temporal fix shipped; revisit only if such dates appear
  in practice.
- **Zero-window daemon reaper** — the shipped reaper waits the recorded pid with
  `WNOHANG`, leaving a brief zombie between idle-TTL self-exit and the next
  `status`/`daemon_status`/`ensure_daemon` call (accepted; idempotent; bounded by
  the normal health/serve cadence). A double-fork / reparent-to-init reaper would
  close the window but is rejected for now — it makes the live daemon a grandchild
  with a different pid, breaking `daemon_status`/`stop_daemon`/`kill_daemon` (which
  validate `command_matches` against the recorded pid) and needs a full nonce+pid
  handoff redesign. Revisit only if that handoff is fully designed.

## Rejected directions

- **RRF (k=60) fusion for hybrid retrieval** — rejected in favor of
  normalized-weighted fusion (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5).
  See [architecture](../architecture/agent-practice-docs-engine.md) § Retrieval & semantic
  stack ("deliberately **not** RRF").

- **Single action-dispatched handoff tool** — rejected by the [October 16 decision](../decisions/2026-10-16-handoff-tool-family.md). Retain the tested seven-tool contract; reopening requires measured client benefit and a compatible tested migration.

## Open issues

- **Codex misses deferred tools; worktree semantic indexing loses vectors**
  (`active` / Open, High, 2026-08-29) — `using-agent-practice-docs` tells Codex to run
  `tool_search`, which the observed host does not expose, so agents drop to the
  CLI. Separately `CLIENT_REQUEST_TIMEOUT_SEC = 30.0` collides with the daemon's
  own `EMBED_LOADER_WAIT_SEC = 300.0`, and `hybrid._index_locked` embeds the whole
  corpus in one all-or-nothing call that deletes before it writes. One timeout
  strands a fresh worktree at zero vectors, or deletes the vectors of the
  documents just edited. See
  [the issue report](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md).

### Recently resolved

- **Five link and writing-payload defects** (`retired` / Resolved, 2026-12-18) — raw-source
  heading slugs, skipped HTML links and encoded fragments, and missing self-link edges are fixed
  in `cb88f9c` and `4fbd10a`. CLI and MCP writing payloads share `doc_standard_payload`, and
  retirement tombstones use distinct H3 headings, both since `ecd9f34`. The installed 0.15.1
  runtime passed scratch-repo checks. The reports are retired in place; see the
  [issues README](../issues/README.md#resolved-issues).

- **Decisions guidance contradicted the `decision` kind** (`retired` / Resolved,
  was Medium, 2026-08-13) — all four defects fixed across `5ee0c8b`, `d3f9d85`
  and `b87b5b9`, and both owner questions answered on 2026-08-26. The single-file
  log is not legacy; supersession promotes an entry into `docs/decisions/`. And
  `agent-practice-docs new` now scaffolds `decision` and `issue`. The rules are in
  `AGENT-PRACTICE-DOCS.md` § Injected ground truth; the report was deleted on 2026-08-28.

- **doc-retirer apply defects** (`retired` / Resolved, was Medium, 2026-07-01) —
  all four fixed on 2026-08-26 in `b87b5b9`. Apply now rescans each source file
  immediately before splicing instead of trusting plan-time byte offsets, writes
  status to frontmatter as well as the Agent Index, and treats every inbound
  reference to a keep-file item as report-only, because the target never moves.
  Move and delete still rewrite but never under `docs/_archive/`. The rules are
  in [lifecycle-engines](../architecture/lifecycle-engines.md); the report was
  deleted on 2026-08-28.

- **Link resolution probed outside the repo** (`retired` / Resolved, was Low,
  2026-07-14) — fixed on 2026-08-26 in `09fa7d8`. `_norm_join` treats a leading
  `/` as repo-root-relative, so a target like `/etc/passwd` no longer escapes the
  repository, and `_resolve_doc_link` uses `is_file()` so a directory target no
  longer resolves. Described in
  [lifecycle-engines](../architecture/lifecycle-engines.md) § Link resolution
  stays inside the repo; the report was deleted on 2026-08-28.

- **`using-agent-practice-docs` had no absent-`AGENT-PRACTICE-DOCS.md` fallback** (`retired` /
  Resolved, was Medium, 2026-06-27) — fixed on 2026-08-26 in `5ee0c8b`. The skill
  now degrades to `agent-practice-docs.toml` plus whichever host file delegates to it, and
  to the issues README and template for authoring shape. The issue's claim that
  this repo has no root `AGENT-PRACTICE-DOCS.md` was false. The rule is in `AGENT-PRACTICE-DOCS.md`
  and `skills/using-agent-practice-docs/SKILL.md`, pinned by a test; the report was deleted
  on 2026-08-28.

- **Markdown worktree preflight + doctor** (`retired` / Resolved in **v0.5.13**,
  was Draft, 2026-07-03) — Git-mode index builds now preflight Markdown/Git state
  before reading candidate files, `agent-practice-docs doctor md` reports blocking and
  advisory Markdown state, and MCP/CLI surfaces return structured
  `markdown_state_blocked` / `markdown_state_inspection_failed` payloads. Durable
  behavior lives in [discovery-indexing](../architecture/discovery-indexing.md)
  and [MCP/CLI parity](../architecture/mcp-cli-parity.md).

- **`agent-practice-docs check` fixed cost + advisory noise** (`retired` / Resolved, was
  Medium, 2026-06-27) — `check` rebuilt the whole index every CLI run and ran a
  repo-wide reference scan as dead work for error-only runs. Resolved by the
  reference-scan gate (`reference_edges`/`--blocking-only`) and the incremental
  parse-cache CLI build; durable behavior now lives in
  [discovery-indexing](../architecture/discovery-indexing.md) § Check
  performance. The report was deleted on 2026-08-28.

- **Completion-gate uvx pin + live hook smoke test** (`retired` / Resolved in
  **v0.5.8**, was Deferred, 2026-06-30) — `scripts/completion_gate.py` now derives
  the agent-practice-docs CLI runner from the installed plugin MCP manifest, translating the
  `agent-practice-docs-mcp` server entry point to the `agent-practice-docs` CLI entry point for both
  local `uv run --project ...` and repo-pinned `uvx --from ...` installs. The
  installed Codex Stop hook was smoke-tested with `--snapshot` and `--gate`
  exiting 0.

- **Semantic search falls back to lexical despite a built embedding index**
  (`retired` / Resolved in **v0.5.4**, was High, 2026-06-26) — found under
  `agent-practice-docs-mcp 0.5.3`. Root cause was empty-chunk embedding poisoning vector KNN
  (not a lexical fallback), masked by a blind/destructive `agent_practice_docs_status`. Fixed
  on branch `fix/semantic-serving-diagnosability` and shipped in v0.5.4. The
  durable behavior is in
  [retrieval & semantic stack](../architecture/retrieval-semantic.md); the report
  was deleted on 2026-08-28, per the
  [issues folder convention](../issues/README.md).

## Blocked (waiting on)

- None.

## Needs owner decision

- None open. Settled questions are recorded in [decisions](decisions.md).
