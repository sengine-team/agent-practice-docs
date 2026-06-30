---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-30
Kind: architecture
Level: C1
---

# Docgraph Engine Architecture

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-30
- **Read when:** you need the durable, current-truth description of how docgraph
  retrieval, the semantic daemon, repo-wide discovery, the token-efficient read
  surface, and the governance/lifecycle engines work.
- **Search terms:** docgraph architecture, hybrid retrieval, embedding daemon,
  repo-wide discovery, summary mode, body modes, index health, cleanup,
  doc-retirer, MCP CLI parity, lifecycle model.

This is the current-truth home for the docgraph engine. The design specs and
implementation plans that produced this behavior have been promoted here and
retired; see § Historical sources and the retirement tombstones in
[decisions](../context/decisions.md).

## Retrieval & semantic stack

- **Lexical default.** The base install indexes docs into SQLite FTS5 and ranks
  with BM25 (`SqliteFtsBackend`). It is importable and fully functional without
  any ML dependency.
- **Optional hybrid retrieval.** With the `[semantic]` extra present at runtime,
  `HybridBackend` (`src/docgraph/hybrid.py`) adds sqlite-vec chunk vectors
  (`src/docgraph/chunk.py`, `src/docgraph/embed.py`, BAAI/bge-m3, 1024-dim) and
  fuses per-doc scores with **normalized-weighted fusion**
  (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5) — deliberately **not** RRF.
  `build_index` selects the backend at runtime from `embed.EMBED_AVAILABLE` and
  falls back transparently to lexical when ML deps are absent.
- **Single shared embedding daemon.** `src/docgraph/embed_daemon.py` is a
  per-user/device/model Unix-socket broker so parallel docgraph processes share
  one CUDA model instead of each loading their own. `DOCGRAPH_SEMANTIC_MODE`
  selects `daemon | inproc | disabled`; forced daemon mode fails loudly through
  indexing/search; idle TTL unloads the model; readiness probes are no-ops;
  startup is lock-guarded with stale-socket/metadata recovery. Failures degrade
  honestly to lexical with `embeddings_available=false`. **Read-only commands
  stay lexical** (proven by `tests/test_cli.py`, `tests/test_server.py`). The
  daemon is reaped by recorded pid: a best-effort `os.waitpid(recorded_pid,
  WNOHANG)` (`_reap_recorded_daemon`) — never `-1`, so it cannot steal the
  children asyncio's own SIGCHLD watcher owns — runs from `ensure_daemon`
  (socket-dead path), `daemon_status`, and `docgraph_status`; no-op on non-POSIX
  and for a living pid, so an idle-TTL self-exit no longer leaves a lingering
  zombie past the next health/serve call.
- **No empty-chunk embeddings.** `chunk_doc` (`src/docgraph/chunk.py`) never emits
  a section whose body is empty after strip: heading-only sections are dropped and
  a wholly-empty body yields no sections, so the indexer never embeds `""`. This
  prevents a block of identical `embed("")` vectors from collapsing vector-KNN
  top-k and driving hybrid fusion to a constant score; an index built before this
  fix self-heals on the next semantic reindex (changed chunk counts re-embed the
  affected docs).
- **Truthful, inert status.** `docgraph_status` reports two independent truths:
  the **bound** backend (`"hybrid"` | `"lexical"` from the live backend type —
  honestly `"lexical"` on a cold server that hasn't searched yet) and **on-disk
  embedding availability** from `read_semantic_index_health` (`src/docgraph/db_health.py`),
  which reads the regular `vec_meta`/`chunk_meta` tables over a short-lived
  read-only connection — no `sqlite_vec` extension, no torch. A stale-model index
  (`model_id` ≠ `embed.MODEL_ID`) or any DB error reads unavailable; vectors on
  disk always read `available:true` even while the bound backend is lexical.
  Status is inert: it never imports torch, never calls `is_available(load=True)`,
  never spawns/polls the daemon, and never rebuilds or downgrades the backend on an
  unchanged corpus (`_ensure_graph_fresh` rebuilds lexical only on an actual mtime
  change, preserving a live `HybridBackend`). `device` is a best-effort torch-free
  marker, often `None`, explicitly non-load-bearing.
- **Surfaced serving fallbacks.** Server-process semantic fallbacks are not
  silent. `HybridBackend._search_locked` clears a process-local latch at entry
  (`embed.record_serving_fallback(None)`) and records the reason on every swallowed
  exception / empty-result branch; `_index_locked` records invalid-embedding skips.
  `docgraph_status.semantic_error` reports the first of {in-process serving
  fallback, daemon marker}, preferring the in-process channel because the daemon
  marker self-heals after idle-TTL. `reindex` adds `semantic_backend` (selected
  backend type) and `semantic_warning` (the recorded reason or null) and clears the
  latch, so a degraded build is visible and a stale search error cannot leak into a
  clean rebuild.

## Token-efficient read surface

The read tools expose graduated views so agents load only what a decision needs,
instead of whole bodies. This is one expanded surface (params, not new tools),
with MCP and CLI at parity.

- **`find_docs` / `docgraph_search` views.** `view = snippet` (default) |
  `compact` (path/title/kind/level/status/score/caution, **no** snippet) |
  `agent_index` (adds the Agent Index map + headings, no prose body).
  `max_snippet_chars` caps the snippet window. `src/docgraph/search.py` owns the
  shared view builders.
- **`get_doc` / `docgraph_show` body modes.** `body_mode = none | agent_index |
  headings | agent_index+headings | section` (with `heading`) | `range` (with
  `start_line`/`end_line`) | `full`. The parser gains a **heading substrate** so
  sections are addressable by slug; the Agent Index is re-parsed on demand, not
  persisted on the node.
- **Truncation metadata.** Section/range bodies honor `max_chars` and return
  `returned_chars`/`total_chars`/`truncated` so a caller knows when output was
  capped. The default view stays `snippet`; skills own the budget ladder.

## Repo-wide discovery & indexing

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

## Governance & lifecycle engines

- **Index health** (`src/docgraph/index_health.py`) compares the DB baseline to
  current discovery **without rebuilding first**; non-mutating. Lifecycle
  candidates are docs whose parsed status is `implemented`/`retired`/`superseded`/
  `abandoned`.
- **Cleanup** (`src/docgraph/cleanup.py`) does mechanical-only tidy-up and
  **cannot delete** — destructive lifecycle changes route to doc-retirer.
- **Doc-retirer** (`src/docgraph/doc_retire.py`) performs retirement with a
  read-only plan → confirmed apply. It captures `retained_knowledge`, writes an
  in-place tombstone (`<!-- docgraph-retired ... replacement: ... -->`) or moves
  to archive, appends a `decisions.md` entry, and **requires a clean isolated
  worktree**; apply self-reindexes, runs a strict check, and rolls back on
  failure. Reference rewriting uses atomic span replacement, excludes append-only
  logs and self-links, and blocks unrewritable references. Both a `kind=spec`
  profile (stricter: requires an `## Adversarial Review` section) and a
  `kind=plan` profile (promote plan-unique durable content, never checklist
  scaffolding) are supported.
- **Parsing & resolution hardening.** Field parsing is scoped to the Agent Index
  block; field-edge targets (`evidence`/`supersedes`/`promotes`) resolve so that
  both `../`-relative and repo-root-relative forms reach the same node; semantic
  availability is reported honestly rather than silently downgraded.
- **Bulk migration.** The `doc-migrator` skill fans out **read-only** analyzer
  subagents (one per doc/batch) for classification; all writes stay single-writer
  (one worktree, one index DB, the inter-wave reindex barrier, and the
  `intent-map`/`decisions` writes) to protect shared state.
- **Migration & checks** (`src/docgraph/migrate.py`, `checks.py`, `issues.py`)
  provide structured issue output, baselines, and shared repo-root resolution.
- **MCP/CLI parity** is the tested release contract: both surfaces share repo
  resolution, issue shape, and the canonical tool/command set
  (`src/docgraph/server.py`, `src/docgraph/cli.py`). The MCP surface covers the
  full handoff lifecycle — `docgraph_handoff_name`/`_active`/`_check_pointers`/
  `_scan`/`_retire`/`_prune` — plus `docgraph_list_issues`, each wrapping the same
  pure functions (`src/docgraph/handoff.py`, `Tools.list_issues_tool`) the CLI
  calls; the mutating handoff tools (`_retire`/`_prune`) are `confirm=True`-gated
  like `docgraph_cleanup` and `docgraph_doc_retirer_apply` (raise before any
  filesystem mutation). Every handoff tool validates its path args repo-relative via
  `path_safety` (`validate_repo_relative_path` for file args;
  `validate_repo_relative_base` for directory-base args that default to the repo
  root) before the `resolved_repo / <arg>` join, so no absolute or `..` arg can
  escape the repo root — the guard runs before any read or filesystem mutation. The
  CLI handoff group is intentionally left at the caller's own shell privilege. Where
  the CLI smuggled state through exit codes, the MCP
  tool exposes it as data: `docgraph_handoff_active` returns
  `{selected, others, malformed}` as fields (CLI exit 2/3) and
  `docgraph_handoff_scan` returns a list of masked hits, one per flagged line,
  non-empty meaning a secret (CLI non-zero exit). Every registered tool is
  asserted in `build_server` and pinned by the `CANONICAL_MCP_TOOLS` test set.
  Skills prefer the MCP tools and keep the CLI as a documented fallback for the
  two contexts that lack MCP — Bash-only subagents (the doc-migrator analyzer
  fan-out) and a disconnected/absent server; `docgraph warm` is CLI-only (no MCP
  equivalent).
- **Field-conflict detection.** `src/docgraph/conflicts.py` `detect_field_conflicts`
  flags when the Agent Index and frontmatter disagree on `status`/`kind`/`level`/
  `last_verified`. `status`/`kind` compare by normalized scalar; `level` compares
  as a token **set** (`_level_set`), so `C1-C2` == `C1, C2` and an inverted
  `C2-C1` == `C1-C2` are not conflicts; `last_verified` compares by parsed calendar
  date with a `date`→`datetime` ISO fallback (`_parse_temporal`), so the same
  instant in two formats (`2026-06-26` vs `2026-06-26T00:00:00`) is not a conflict
  while genuinely different or unparseable dates still surface. Dead `status`
  values (`retired`/`superseded`/`abandoned`) are excluded, because the retirement
  writer rewrites only the Agent Index status row and intentionally leaves
  frontmatter stale — without the exclusion every retired doc would emit a
  perpetual, meaningless conflict. Surfaced as a node `parse_warning` and an
  advisory `field_conflict` finding in `check` and `index_health`; the finding's
  `target` carries the field name so per-`(path, field)` baseline issue-ids stay
  unique, and `Node.field_conflicts` is computed in-memory only (not a DB column,
  which would break `db_identity`/baseline reads). Lifecycle-candidate detection is
  conflict-aware: any *declared* lifecycle status makes a doc a candidate, so a
  stale Agent Index status cannot hide it. The `status-reconciler` skill resolves
  conflicts behind a human gate.
- **Abandonment detection.** `index_health` emits an advisory
  `abandonment_candidate` finding for a live `spec`/`plan` whose *subject area*
  moved on while the doc sat unverified. `src/docgraph/abandonment.py` counts
  non-merge commits to the subject pathspec (the repo minus the docs roots) since
  the doc's anchor (declared `last_verified`, else `git_mtime` — deliberately
  *not* `max()` of the two, because `git_mtime` is itself the doc's last-commit
  date, so `max` would reset the anchor on every touch) and derives a
  velocity-scaled age threshold `X_days = clamp(commit_budget / velocity,
  min_age, max_age)`. A doc is flagged only when its *resolved* status is not
  already a lifecycle candidate, `subject_churn` exceeds `commit_floor`, and
  `age_days > X_days` (so the two findings do not co-fire on a doc whose resolved
  status is dead/implemented — though a status *field-conflict*, where the resolved
  status is live but a declared status is a lifecycle one, can surface both); the
  effective `min_age_days` is `max(config, freshness_days)`, so abandonment is
  never looser than `stale`. The path is git-aware and degrades safely (no git /
  no history / shallow clone → not a candidate); `check` stays git-free and never
  emits it. Configuration lives under `[workflow.abandonment]` (`AbandonmentConfig`).
  Triage is folded into the `doc-retirer` skill: per candidate, read-only evidence
  then still-active (refresh `last_verified` in both sources), implemented/superseded
  (promote-then-retire), abandoned (tombstone), or uncertain (needs-owner-decision).
- **Completion-verification gate.** A docgraph plugin SessionStart+Stop hook pair
  (`hooks/hooks.json` driving `scripts/completion_gate.py`) keeps the index honest
  before "done" is claimed, but only for sessions that touched docs. At
  SessionStart, `--snapshot` records `git rev-parse HEAD` and the known-issue
  baseline under gitignored `.docgraph/` scratch. At Stop, `--gate` computes the
  changed-markdown set as the union of `git diff <start-sha>..HEAD` (committed) and
  `git status --porcelain` (working tree); if no `.md` changed it exits 0 silently,
  so code-only work is unaffected. When docs changed it reindexes, runs `docgraph
  check` against the session baseline, and blocks the stop (exit 2) only on a
  **newly introduced** `dangling`, surfacing new `field_conflict`/`orphan`/
  `legacy_unverified` advisories on stderr without blocking — pre-existing debt
  never blocks. It honors `stop_hook_active` to avoid loops and degrades to
  non-blocking on any missing-snapshot/git/docgraph error. The script is
  stdlib-only; `scripts/build_plugin.py` (`_copy_hooks`) packages both files into
  the plugin artifact.

## Session-continuity handoffs

A handoff is a plain-markdown document the next agent session reads to resume work
without re-deriving context. The convention and its two skills (`create-handoff`,
`pickup-handoff`) ship in the docgraph plugin and work in any docgraph repo; the
deterministic mechanics live in unit-tested pure functions
(`src/docgraph/handoff.py`) wrapped by both the `docgraph handoff` CLI group and
the `docgraph_handoff_*` MCP tools (see § Governance & lifecycle engines).

- **Document & filename.** A handoff lives at
  `docs/handoff/<YYYY-MM-DD-HHMMSS>-<slug>.md`. The UTC, second-precision timestamp
  prefix is the **single sort key** (lexical sort = chronological); the slug is
  descriptive and never used for ordering. Frontmatter is quoted and carries a
  `base_commit` (the `git HEAD` at write time — the anchor a resume uses to compute
  drift) and `supersedes` (the prior handoff filename, or empty). The body is a
  fixed H2 template — Goal / Done / Not yet done / Failed approaches / Key decisions
  / Current state / Pointers / Resume steps / Setup & warnings — where "failed
  approaches" and "pointers, not duplication" carry the most value.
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
- **The two skills.** `create-handoff` writes the new handoff, runs a secret-scan
  gate (refuses to commit a detected key/token/PEM), retires the named predecessor,
  prunes the archive, and lands everything with a scoped
  `git add docs/handoff/ docs/_archive/handoff/` (never `git add -A`, so a contested
  primary tree stays safe and the predecessor's deletion is staged alongside the new
  file). `pickup-handoff` selects the newest `active` handoff (loud on malformed
  frontmatter, warns on >1 active), reads it, then drift-checks: `git log`/`diff`
  `<base_commit>..HEAD` for commits (skipped with a warning when the anchor is
  unreachable after a rebase/squash/shallow clone) and an existence check of every
  pointer. It never flips status — the handoff stays `active` until a successor
  captures its state.

## Lifecycle model

Nodes carry `status` (`active → draft → partial → built → implemented → stale →
retired → superseded → abandoned`) and `provenance` (`declared` vs `inferred`).
A doc with no metadata block gets an inferred-live status and is flagged
`legacy_unverified` until a human declares status. `retired`, `superseded`, and
`abandoned` are the dead set — not current truth. Status is read with precedence
Agent Index block → frontmatter → inferred; keep the two in sync. When both
sources declare a value and they disagree, `detect_field_conflicts` surfaces an
advisory `field_conflict` finding in `check` and `index_health` so the
discrepancy is visible rather than silently swallowed.

## Historical sources (retired)

The design specs and implementation plans that produced this engine have been
promoted into this document and retired. Their tombstones — old path, outcome,
and replacement — are recorded in
[decisions](../context/decisions.md) under the dated "Doc Retirement" entries.
This doc is what to read for how the engine works today.

## Evidence

- Code: `src/docgraph/` — `hybrid.py`, `chunk.py`, `embed.py`, `embed_daemon.py`,
  `db_health.py` (retrieval, daemon, DB-derived health); `search.py`, `server.py`,
  `cli.py` (token-efficient read surface + MCP/CLI parity); `discover.py`,
  `config.py` (repo-wide discovery + `AbandonmentConfig`); `index_health.py`,
  `abandonment.py`, `conflicts.py`, `cleanup.py`, `doc_retire.py`, `migrate.py`,
  `checks.py`, `issues.py`, `indexer.py`, `handoff.py` (governance & lifecycle;
  `handoff.py` + `skills/create-handoff`, `skills/pickup-handoff` for
  session-continuity handoffs); `scripts/completion_gate.py`, `hooks/hooks.json`
  (completion-verification gate).
- Tests: `tests/test_hybrid.py`, `test_embed_daemon.py`, `test_db_health.py`,
  `test_chunk.py`, `test_search.py`, `test_server.py`, `test_cli.py`,
  `test_parse.py`, `test_discover.py`, `test_config.py`, `test_index_health.py`,
  `test_abandonment.py`, `test_conflicts.py`, `test_cleanup.py`,
  `test_doc_retire.py`, `test_checks.py`, `test_indexer.py`,
  `test_completion_gate.py`, `test_handoff.py`, `test_server.py` (handoff CLI +
  MCP tools).
- Verified: 2026-06-26 via `docgraph check --strict` (clean) on this repo; the
  v0.5.4 semantic-serving fixes independently verified green at commit `897dbdd`;
  the session-continuity handoff convention promoted + verified 2026-06-30.
