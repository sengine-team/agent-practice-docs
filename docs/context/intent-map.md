---
Status: active
Owner: agent-practice-docs
Created: 2026-06-25
Last verified: 2026-11-24
Kind: process
Level: I1
---

# Intent Map

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-24
- **Read when:** deciding what to build next, or checking whether a direction is
  active, deferred, rejected, blocked, or needs an owner decision.
- **Search terms:** intent map, active bets, deferred work, rejected directions,
  needs owner decision, do-not-build, status conflict.

## Active bets

The owner requested completion of the remaining roadmap on 2026-10-16. The
[execution plan](../plans/2026-10-16-roadmap-completion.md) tracks product defects,
host verification, memory/history proposals, retrieval experiments, rollout and
final closure. Historical shipped entries below are evidence to reconcile, not
proof that the remaining work is finished.

The writing checker's engine is moving into agent-practice-docs, as the owner decided on
2026-11-24. The [writing checker engine design](../specs/2026-11-24-writing-checker-engine.md)
was approved on 2026-11-24 and is built on branch `writing-engine`. It is not
released, installed or pushed. It adds `agent-practice-docs writing check`, `prepare`,
`verify-edit` and `link-commits`, freezes linked headings on every surface and
makes `writing verify` warn when a linked heading is renamed. Durable behavior
is in [writing standard and freeze contract](../architecture/writing-standard.md#the-writing-checker-engine).
The build found three gaps in agent-practice-docs's own link handling, now open issues
below.

### Verified source checkpoint on 2026-10-16

The 0.11.0 release is published and installed in the native host, shared CPU owner and generic container client. The [runtime receipt](../research/data/2026-10-16-0.11-runtime-acceptance.json) proves matching packaged modules, fresh 35-tool MCP catalogs, hybrid retrieval, scoped memory reuse and invented draft promotion. Native and container MCP replay returned stable promotion receipts. Active promotion success through an installed client, fleet-profile acceptance and the remaining V1 audit stay open.

The consumer pin commit is `7eace91`. Reviewed SeriesEngine and Agent Practice Docs development-client fixes are on their remote masters at `302861c` and `5fe21ce`.

The 14-profile rollout preview passes against a private table derived from the maintained registry. This verifies resolution, not live profile installation.

Existing primary edits and long-lived agent sessions remain preserved.

Continue the execution plan through the remaining consumer checks, model-evaluation audit, lifecycle work, and Obsidian reconciliation.

#### Earlier source evidence

The following paragraphs record the source and candidate checkpoints before publication.

The accepted [memory V1 design](../specs/2026-10-16-scoped-memory-v1.md) has a reviewed source implementation on master at `1816b4d`. Its private indexing and retrieval core, five matching CLI/MCP operations, and bounded cited wakeup are merged through `f3754d9`. Evidence-backed promotion is implemented, reviewed, and merged. Candidate `f9ec366` passed [packaged CLI/MCP fixture checks](../research/data/2026-10-16-packaged-memory-acceptance.json), including strict publication, repeated receipts, fresh-process persistence, and exact vector reuse. The final serial gate passed 1,515 tests with three opt-in skips. Master integration is complete. All three real-model opt-in tests passed separately. Production rollout and the remaining V1 acceptance audit stay open. No automatic memory capture or source rewriting was added.

The [retrieval baseline](../research/2026-10-16-real-corpus-retrieval-baseline.md) has 40 reviewed pooled queries, a fresh CPU run and exact raw/public hybrid replay. Its labels remain provisional. The named corpus comparisons and bounded experimental daemon serving trials are recorded. The [measured replacement decision](../decisions/2026-10-16-retain-bge-cpu-retrieval.md) keeps the existing CPU owner and declines default reranking or a runtime/model replacement for this run. Task 4 remains active for its remaining comparison and verification criteria. Installed runtime is still 0.10.1.

The [handoff-family decision](../decisions/2026-10-16-handoff-tool-family.md) closes the handoff-only consolidation question by retaining the seven explicit tools. The earlier entries remain evidence for the final lifecycle audit, including their original unresolved conditions.

### Earlier bet records

- **Portable discovery and a semantic index that never loses a vector** (`implemented`,
  2026-08-29 → 2026-08-30) — one release closing both halves of the 2026-08-29 issue: the
  discovery gate stops naming `tool_search` as the only Codex mechanism, and the
  embedding path stops abandoning work the daemon is still doing. The daemon
  answers busy instead of holding a connection, the client budget scales with the
  request, the hybrid index commits per document group and never deletes vectors
  before it holds replacements, search rows carry the backend that served them,
  and `ensure` proves an embedding works. See the
  [design spec](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md),
  the [implementation plan](../plans/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md),
  and [the issue](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md).
  All nine plan tasks landed on `fix/deferred-discovery-and-worktree-semantic-vectors`;
  full suite 1242 passed / 3 skipped. Durable behavior is in
  [retrieval & semantic stack](../architecture/retrieval-semantic.md) and
  [MCP / CLI parity](../architecture/mcp-cli-parity.md). The bet stays open until the
  fleet pin moves, because `PROTOCOL_VERSION = "4"` and the search envelope are both
  breaking and reach containers only on reinstall.
- **Configured semantic-search status** (`shipped in 0.9.3`, 2026-08-12) — CLI
  and registered MCP status report five configuration
  fields from one environment-only helper. The configured backend remains
  `hybrid` unless semantic search is explicitly disabled, independent of daemon
  health or future runtime success. Code, tests, and architecture truth are
  complete on `feat/configured-semantic-status`, the `0.9.3` source contains it,
  and the 0.9.3 client rollout completed. Durable behavior lives in
  [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md).
- **MCP launch without the shared uv cache lock** (`accepted`, 2026-08-03) — client
  and local plugin manifests name an installed console script by absolute path
  instead of `uvx` / `uv run`, so no uv process outlives the launch and the shared uv
  cache stays prunable. See the
  [accepted spec](../specs/2026-08-03-mcp-launch-without-uv-cache-lock.md) and
  [implementation plan](../plans/2026-08-04-mcp-launch-without-uv-cache-lock.md).
  Code landed on 2026-08-04 and every repo gate passes. The bet stays **active**
  because rollout is not done: fleet containers keep the old `uvx` manifest until
  `AGENT_PRACTICE_DOCS_COMMIT` in shared-devtools bumps, the agentic-docs-maintainer MCP server in the
  same container still launches through `uv run`, and the spec's three host-side
  checks (exclusive lock, cleanup worker, restart after prune) are unrun.
- **Shared semantic daemon supervision** (`shipped`, 2026-08-12) — the host
  supervisor selects the single `_dc-agent-practice-docs-mcp` owner, recreates or restarts
  that container without VS Code, warms only after daemon failure, and preserves
  idle model unload. Durable behavior lives in
  [retrieval & semantic stack](../architecture/retrieval-semantic.md); the design
  and its product plan were deleted on 2026-08-28 (tombstones in
  [decisions](decisions.md)).
  The product phase shipped on 2026-07-19: `agent-practice-docs embed-daemon loader-status` is
  implemented, tested, and documented. The separate `machine-configuration`
  host phase is also deployed: the user service refuses ambiguous owners,
  preserves UID 1000, GPU access, `shared-gpu`, `shared-ai-cache`, and the
  300-second model unload policy, and warms the one owner through the product's
  safe recovery path. Supervision, Docker, devcontainer, and systemd behavior
  stay out of this repository by design.
- **Deferred MCP tool discovery** (`done`, 2026-07-13 → 2026-08-27) — an agent
  must search its host's deferred tool catalog before treating a hidden
  `agent_practice_docs_*` tool as unavailable. `skills/using-agent-practice-docs/SKILL.md` carries the
  ordered gate, names `tool_search` on Codex and `ToolSearch` on Claude, and says
  plainly that absence from the initial catalog is not evidence the server is
  down. The troubleshooting section that made exactly that mistake is rewritten.
  Two tests pin it, one on the source skill and one on the packaged copy. The
  durable contract is in
  [MCP / CLI parity](../architecture/mcp-cli-parity.md); the design spec was
  retired on 2026-08-27 and deleted on 2026-08-28.
- **Client hybrid search + pollable daemon status** (`implemented in 0.8.0`, 2026-07-12)
  — one **0.8.0** release closing two co-dependent gaps: torch-free clients ran
  lexical because the base wheel lacked `sqlite-vec` and the plugin never passed
  the daemon-connect env; and polling the daemon `status` op loaded the model,
  defeating idle-unload. Ships `sqlite-vec` as a base dependency, bakes the daemon
  env into the client manifest, makes `status` side-effect-free, adds an `ensure`
  load-trigger op and a daemon-written status file, and bumps `PROTOCOL_VERSION`
  to `"3"` for a single clean socket cutover + fleet reinstall. Durable behavior
  lives in [retrieval & semantic stack](../architecture/retrieval-semantic.md);
  the two specs and the combined plan were deleted on 2026-08-28 (tombstones in
  [decisions](decisions.md)).
  Tasks 1 to 6 all shipped and released; the plan said `draft` with every box
  unticked until 2026-08-26, when it was corrected to `implemented`. Task 7 is
  fleet rollout with no repo files, and its host status-tray migration was never
  done — see
  [work this repository cannot finish](../process/2026-08-26-host-and-shared-devtools-work.md).
- **Cross-container embed daemon sharing** (`shipped 0.7.0`, 2026-07-11) — several
  containers on one host share a single bge-m3 copy in GPU RAM: a two-tier daemon
  lifecycle (a long-lived socket-owner process, model residency freed
  independently on an idle timer), an honest `AGENT_PRACTICE_DOCS_EMBED_DEVICE` policy with
  CPU fallback, connect-only clients that never spawn a rogue model, an explicit
  "bring it up and wait" surface, and a `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` rendezvous pin.
  Landed and released in 0.7.0. Durable behavior lives in
  [retrieval & semantic stack](../architecture/retrieval-semantic.md); the design
  spec and its plan were deleted on 2026-08-28 (tombstones in
  [decisions](decisions.md)).
- **Native writing standard + freeze contract** (`done`, 2026-07-11 → 2026-08-27) — make
  agent-practice-docs the source of truth for the writing standard: ship the standard as
  package data, derive the machine-region freeze contract from parser spans +
  config, and expose `communication` (zero-config) and `doc` scopes over CLI +
  MCP. The agent-practice-docs side (Tasks 1–6) landed 2026-07-11 and every box in the plan
  is ticked; the plan itself said `draft` until 2026-08-26. Task 7, the
  writing-docs plugin becoming a pinned consumer, lives in shared-devtools. The
  spec records it as landed, but the plugin could not be located on that repo's
  working tree as checked out here — see
  [work this repository cannot finish](../process/2026-08-26-host-and-shared-devtools-work.md).
  Durable behaviour lives in
  [writing standard & freeze contract](../architecture/writing-standard.md),
  written on 2026-08-27 from source. That doc had to be written first: the
  subsystem shipped in July and the architecture map never listed it, so retiring
  the spec and plan ahead of it would have deleted the only description of the
  subsystem. Writing it corrected three of the spec's claims.
  The design spec and its implementation plan were retired on 2026-08-27 and
  deleted on 2026-08-28; their tombstones are in [decisions](decisions.md).
- **Context-aware handoff timing policy** (`done, reduced`, 2026-07-03 →
  2026-08-28) — teach agents that a commit alone does not require a successor
  handoff. Shipped as prose guidance in `skills/create-handoff/SKILL.md` plus two
  self-reported frontmatter fields, `handoff_reason` and `host`. A `context_state`
  field and a `agent-practice-docs handoff should-create` helper were both dropped; the
  reasons are in [session-continuity handoffs](../architecture/handoffs.md)
  § Timing. The feature request was deleted on 2026-08-28 (tombstone in
  [decisions](decisions.md)).
- **Agent doc templates, taxonomy & conformance** (`done`, 2026-06-27 → 2026-07-01) — close
  the authoring-scaffold gap surfaced by
  [the gap research](../research/2026-06-27-agent-doc-context-management-gaps.md).
  P1 shipped on 2026-06-30: per-kind fill-in templates, `agent-practice-docs new <kind>
  <slug>` for `research`/`spec`/`plan`/`runbook`, and passive authoring routing.
  P2 shipped on 2026-06-30: first-class `issue`/`decision` kinds and default
  inference for `docs/issues/**` and `docs/decisions/**`. P3 shipped on
  2026-07-01: live required-section severity is configurable and broad
  required-section conformance is advisory/non-blocking, producing the D6
  `missing_section` work-list. P4 shipped on 2026-07-01: the conformance-migration
  profile in `skills/doc-migrator/SKILL.md` § Profiles (the P4 plan was promoted
  to [lifecycle-engines](../architecture/lifecycle-engines.md) § Engines, then
  deleted on 2026-08-28).
  The conformance migration ran on 2026-07-01: all 26 advisory `missing_section`
  findings closed in two owner-approved batches, and the owner-approved lock-in
  flipped `required_section_live_status_severity` to `"error"` (see
  [decisions](decisions.md) § 2026-07-01 Conformance Migration). The D7 call
  went to BUILD on 2026-07-01 (owner go; agentic-docs-maintainer corpus shows
  kind-vs-need divergence) and D7 shipped the same day: the optional
  `Audience` retrieval field is live (the audience-field plan was promoted to
  [read-surface](../architecture/read-surface.md), then deleted on 2026-08-28).
  The design spec is fully implemented; it was promoted into
  [lifecycle-engines](../architecture/lifecycle-engines.md) and
  [read-surface](../architecture/read-surface.md) and deleted on 2026-08-28.
  Residual watch item: `Audience`
  stays provisional in use — cut the field later if corpus use shows it never
  diverges from `Kind`.
- **Agent Practice Docs-provided durable memory surface** (`active`, proposed 2026-06-25) —
  a repo-committed, agent-practice-docs-governed memory store that agents write durable
  insights to, instead of per-machine harness memory files that are not
  version-controlled and do not travel with the repo. Rationale: durable
  cross-session truth belongs in the graph (`decisions.md`/`intent-map.md` today;
  a first-class API ideally). Likely warrants its own spec. See
  [decisions](decisions.md) and the
  [agent-memory-systems research](../research/2026-06-25-agent-memory-systems-and-agent-practice-docs-extension.md).
- **Git-backed document history** (`proposed`, 2026-06-26) — a separate
  historical-retrieval subsystem that indexes Git object history (commits, trees,
  blobs, diff hunks) so agents can search how docs changed over time, kept
  strictly distinct from current-truth retrieval (separate tables, tools, UI
  labels). Research-level only; recommended *if* doc-evolution reasoning becomes a
  product goal. See
  [the git-backed doc-history research](../research/2026-06-26-git-backed-doc-history-research.md).
  The [October 16 scope decision](../decisions/2026-10-16-conditional-document-history.md) preserves this condition for the current roadmap run. History design and implementation remain deferred until an explicit product decision adopts document-evolution queries as a product goal. They are not implemented.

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
  Deferred until it bites; the honest lexical fallback bounds the blast radius.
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

## CPU integration on 2026-10-16

Preserve the history of deployed CPU commit `15f7b28` while merging it into
master. The current source also includes explicit search-degradation reporting.
Its new envelope is source-only until a separately versioned rollout; the
installed 0.10.1 nullable-reason envelope remains operational. Fresh-session and
independently launched MCP retrieval passed against the shared CPU owner.

The historical Transport closed finding is no longer reproducible in this
session. Fresh Claude skill discovery and plugin-only hybrid retrieval now have
their own [fixture evidence](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md#claude-plugin-only-verification-on-2026-10-16).
The duplicate standalone registration is removed. The accepted sibling-link
decision remains separate from installed parser and actual opener verification.
Household latency still needs its own evidence. A successful product or fixture
query does not close it.

## Open issues

The [2026-10-15 review](../process/2026-10-15-backlog-review.md) reconciled the five issue records present at that review. The August 29 product fix is merged. Original acceptance work remains open. Fresh Claude plugin-only discovery and retrieval are now verified. The October host-setup issue retains household latency and installed navigation checks. Entries below preserve the historical reported defects. Each issue's Resolution records its current source and runtime dispositions. Earlier rollout statements remain historical until independently checked.

- **Codex misses deferred tools; worktree semantic indexing loses vectors**
  (`active` / Open, High, 2026-08-29) — `using-agent-practice-docs` tells Codex to run
  `tool_search`, which the observed host does not expose, so agents drop to the
  CLI. Separately `CLIENT_REQUEST_TIMEOUT_SEC = 30.0` collides with the daemon's
  own `EMBED_LOADER_WAIT_SEC = 300.0`, and `hybrid._index_locked` embeds the whole
  corpus in one all-or-nothing call that deletes before it writes. One timeout
  strands a fresh worktree at zero vectors, or deletes the vectors of the
  documents just edited. See
  [the issue report](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md).

- **Host bridge mounts the repository read-only** (`active` / Open, High,
  2026-08-01) — `agent-practice-docs-host-bridge` bind-mounts the repo read-only, so every
  mutating tool fails with a raw `Errno 30`: handoff retire and prune, cleanup,
  doc-retirer apply, context init. The message names a path the caller can write
  from their own shell, and the `create-handoff` skill cannot complete because
  its retire step always fails. See
  [the issue report](../issues/2026-08-01-host-bridge-read-only-mount-breaks-mutating-tools.md).

- **The installed agent-practice-docs loses writing sessions outside `/mnt/work`** (`active` / Open,
  High, 2026-11-25) — the native launcher's sandbox shows agent-practice-docs only `/mnt/work`, so
  `writing prepare` exits 0 for a session folder in `/tmp`, the home folder or `/mnt/scratch`
  that the caller never sees. The proposed fix is a plain refusal. See
  [the issue report](../issues/2026-11-25-sandboxed-prepare-loses-sessions-outside-mnt-work.md).

- **The parser slugs raw heading source** (`active` / Open, Medium, 2026-11-24) — a
  correct link to a heading that holds a link or emphasis is reported as
  `dangling`, and a link to the raw-source slug passes. See
  [the issue report](../issues/2026-11-24-parser-slugs-raw-heading-source.md).

- **The parser skips HTML links and encoded fragments** (`active` / Open, Medium,
  2026-11-24) — a broken `<a href>` link is never reported, and a valid link with a
  percent-encoded fragment fails. The reference extractor also cuts a fragment at
  `%`. See
  [the issue report](../issues/2026-11-24-parser-skips-html-links-and-encoded-fragments.md).

- **Self-links produce no edge** (`active` / Open, Low, 2026-11-24) — a broken
  `[x](#slug)` link in the same document is never reported. See
  [the issue report](../issues/2026-11-24-self-links-produce-no-edge.md).

- **Writing `doc` scope shapes diverge across CLI and MCP** (`active` / Open,
  Medium, 2026-08-27) — same request, different JSON: the addendum is folded into
  `body` on the CLI and separate over MCP, and `active_region_kinds` is a dict
  over MCP but a list from `writing frozen-regions`. Found while writing the
  subsystem's architecture doc. See
  [the issue report](../issues/2026-08-27-writing-scope-doc-shapes-diverge-across-cli-and-mcp.md).

- **doc-retirer tombstones share one heading** (`active` / Open, Medium,
  2026-08-27) — `_append_decision` writes one `## <date> Doc Retirement` block per
  retired document, so the nine-document sweep left nine identical H2 headings.
  Section-mode retrieval cannot address them, and the level and title contradict
  the log's own `###` convention. No content is lost and `check --strict` reports
  nothing. See
  [the issue report](../issues/2026-08-27-doc-retirer-tombstone-format-breaks-heading-retrieval.md).

### Recently resolved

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

Six were opened on 2026-08-26 and all six are now decided. All are recorded with their evidence in
[work this repository cannot finish](../process/2026-08-26-host-and-shared-devtools-work.md)
§ Six questions need an owner:

1. ~~Merge or drop the `docs/retire-archive` branch.~~ **Decided 2026-08-26:
   merged.** The nine archived handoffs are deleted; see the tombstone in
   [decisions](decisions.md).
2. ~~Is the single-file `decisions.md` log legacy?~~ **Decided 2026-08-26: no.**
   Both mechanisms stay, and supersession is the trigger to promote a decision
   out of the log into `docs/decisions/`. See [decisions](decisions.md).
3. ~~Should `agent-practice-docs new` scaffold `docs/decisions/`?~~ **Decided 2026-08-26:
   yes for `decision`, not yet for `issue`.** The decision template already
   carries the four tokens the renderer substitutes; the issue template carries
   none and needs authoring first.
4. ~~Accept, revise, or drop the MCP tool-surface consolidation design.~~
   **Decided 2026-08-26: revise, and do the cheap part first.** `Literal` typing
   of the existing dispatch parameters ships on its own; the collapse is
   deferred pending a fresh decision on the handoff family alone. The spec
   records the measurements that changed the call.
5. ~~Build or drop context-aware handoff timing.~~ **Decided 2026-08-26: build
   it reduced.** Timing guidance plus self-reported `handoff_reason` and `host`
   ship; `context_state` and the `should-create` helper are dropped.
6. ~~Drop `stash@{0}` and the three fully-merged worktrees.~~ **Worktrees done
   2026-08-26.** The stash is still there and is redundant: both documents it
   holds were retired with tombstones in [decisions](decisions.md), and their
   pre-retirement content is in git history at `e7c79e4`.

Resolved earlier:
  - Retire vs. retain the implemented specs/plans → **bulk-retired 2026-06-26**;
    durable behavior promoted to [architecture](../architecture/agent-practice-docs-engine.md).
    See [decisions](decisions.md).
  - Superpowers output location → canonical `docs/<kind>/`, never
    `docs/superpowers/` (2026-06-26).
  - Token-efficient summary mode → implemented and shipped in v0.4.0, then
    retired into the architecture doc.
