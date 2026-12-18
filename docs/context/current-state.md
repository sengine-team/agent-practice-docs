---
Status: active
Owner: agent-practice-docs
Created: 2026-06-25
Last verified: 2026-12-15
Kind: process
Level: I1
---

# Current State

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Read when:** starting any session in this repo, to learn what matters now,
  what is in flight, and where the risk is.
- **Search terms:** current state, operational digest, in-flight work, release
  status, red tests, stale areas.

## What matters now

### Current source, 2026-12-15

The source checkout supports sidecar workspaces for CLI and MCP, bounded graph
exports, local installs from built runtimes, and remote daemon transport with
local fallback. The [user manual](../user-manual.md) describes those interfaces.
The deployment records below are dated observations.

### Overnight gardening, 2026-12-10

The [rescoped gardening plan](../plans/2026-12-09-overnight-gardening-rescoped.md)
replaced the original after its first unit hit a scope error. The run ledger for
`r-20261209-2302-1f4e` records a failed `just ci` check on the budget unit. Documentation
hygiene and Git cleanup still depend on that unit.

### 0.15.1 released; shared daemon still on 0.13.0, 2026-12-06

Agent Practice Docs 0.15.1 is released and tagged `v0.15.1`, and the host CLI and both
plugins run it. The shared CPU embedding daemon was rolled back to the 0.13.0 image because
the 0.15.1 daemon embeds too slowly on CPU. The
[daemon rollout handoff](../handoff/2026-12-03-130820-daemon-0151-rollout.md) records the
diagnosis and the resume steps; the next step needs the owner's OK.

### Layered package layout released in 0.15.0, 2026-12-02

The source is split into layered subpackages: `core`, `semantic`, `index`, `retrieval`,
`memory`, `workflows` and `interfaces`, with `writing` beside them. The layout is on master
and shipped in 0.15.0. The
[engine overview](../architecture/agent-practice-docs-engine.md#package-layers) lists the
layers and their Sprawl charters, and the
[user manual](../user-manual.md#upgrading-to-the-layered-package-layout) lists what changes
on upgrade. [`src/agent_practice_docs/cli.py`](../../src/agent_practice_docs/cli.py) is a shim for 0.14.1 console scripts, due for
removal in 0.16.0.

The [sprawl reduction plan](../plans/2026-12-01-sprawl-reduction.md) drove the split. Its goal
of no Sprawl `FAIL` findings is met: `just agent-practice-sprawl` reported 0 failures and 164
warnings on 2026-12-06. The plan is still marked draft.

### November roadmap audit awaiting review, 2026-12-01

A [roadmap audit from 2026-11-28](../plans/2026-11-28-roadmap.md) was written in the old
checkout before the rename and never committed. It is kept as a draft for review. Check each
item against the current code before acting on it.

### Agent Practice Docs source migration, 2026-11-30

The checkout uses `agent-practice-docs` for the CLI and MCP server, `agent_practice_docs` for
the Python package and MCP tool prefix, and `AGENT_PRACTICE_DOCS_` for environment
variables. The [upgrade steps](../user-manual.md#upgrade-an-existing-repository)
cover the direct move from Agent Practice Docs, including MCP registrations and private
state. Earlier releases retain their original names and interfaces.

The [refactor plan](../plans/2026-11-29-agent-practice-docs-refactor.md) records the
source changes and [Agent Practice Sprawl](https://github.com/sengine-team/agent-practice-sprawl)
findings.

The refactor gave the core a separate document-inputs charter, and the embedding client
owns request orchestration. It left the runtime boundary and the larger lifecycle and memory
charters for later work. The layered package layout above replaces
those charters.

### Earlier implementation and deployment checkpoints

The writing checker engine is built on branch `writing-engine` and is not
released. The owner approved the [design](../specs/2026-11-24-writing-checker-engine.md)
on 2026-11-24. The branch adds `agent-practice-docs writing check`, `prepare`, `verify-edit`
and `link-commits`, the `agent_practice_docs_writing_check` MCP tool, and frozen linked
headings. `writing verify` now warns, without failing, when a linked heading is
renamed. A whole-branch review, the measurement run and the release are still to
do. Behavior is in
[writing standard and freeze contract](../architecture/writing-standard.md#the-writing-checker-engine).
Three link-handling defects found along the way were fixed in `cb88f9c` and `4fbd10a`; their
issue reports were retired on 2026-12-18 (see the [intent map](intent-map.md#recently-resolved)).

The [MCP responsiveness patch](../plans/2026-11-07-mcp-search-responsiveness.md) adds a 10-second search deadline, current lexical fallback, and responsive index tools. It preserves incremental embeddings and CLI behavior. Source review and the 1,570-test suite pass; three opt-in semantic tests were skipped. Fresh source MCP probes verify healthy retrieval, fallback, concurrent status, and same-process recovery. The patch is isolated and unreleased.

A fresh installed connection completed the earlier stalled query in 0.91 seconds. The original session stall's trigger remains unproven. The plan records two daemon tests that failed in one broader run before passing isolated and final reruns.

The [agent-structure investigation](../research/2026-11-07-agent-structure-generation.md) traces redundant CODEX.md stubs to current context-init scaffolding. Its shallow audit records seven other exact-stub candidates for individual owner review. The focused source fix remains isolated and unreleased.

Agent Practice Docs 0.11.0 is published and installed in the native host client, shared CPU embedding owner and container client. The release uses source `5cab515` and consumer pins `7eace91`. The [runtime acceptance receipt](../research/data/2026-10-16-0.11-runtime-acceptance.json) records the published artifact digests, exact installed-module matches and real retrieval results. The CPU owner is healthy and retains the same bge-m3 revision. Previous runtime and configuration copies remain available for rollback.

Release validation passed on `cb75cfc`. That commit adds an explicit Git identity to a test fixture that failed on GitHub while passing locally. Product source, version and lockfile match the immutable release tag. GitHub CI passed. The final local serial suite passed 1,515 tests, and all three opt-in model tests passed separately.

Fresh native and container MCP processes expose 35 tools, including seven memory operations. Both passed scoped user-memory recall, unchanged-entry reuse and source-immutability checks outside Git. Native CLI and both MCP paths also passed invented draft promotion with strict publication and stable receipts on replay. The container rejected active promotion without approval and an incorrect confirmation digest before publication. These checks cover the generic clients; they do not establish fleet-profile acceptance or a successful active promotion through an installed client.

The reviewed SeriesEngine client fix is on its remote master at `302861c`. The Agent Practice Docs development-container client fix is on its remote master at `5fe21ce`.

A private mount table resolves all 14 maintained fleet profiles and 60 mounts without registry drift or missing bind sources. The rollout preview passes.

Those profile runtimes remain unverified. Their primary working trees contain unrelated edits, and no fleet container was started for these checks.

Continue the [roadmap](../plans/2026-10-16-roadmap-completion.md): verify the remaining plugin and fleet consumers, household latency and opener behavior, model-evaluation requirements, documentation lifecycle, and Obsidian state.

Reboot readiness remains unverified beyond the enabled socket mount and the owner's restart policy.

Keep bge-m3 on CPU without default reranking under the [measured decision](../decisions/2026-10-16-retain-bge-cpu-retrieval.md).

### Earlier integration and candidate checkpoints

The following paragraphs preserve earlier verification states. Their installation and publication statements describe those checkpoints, not the current rollout above.

Local master contains the reviewed roadmap implementation at `1816b4d`, byte-identical to tested integration `222b18e`. The final serial gate passed 1,515 tests with three opt-in semantic skips. All three real-model opt-in tests passed separately. Lint, formatting, types, and both focused source reviews passed. Earlier baseline `2f4a416` passed 1,406 tests with three semantic skips. The installed host and CPU runtime remain 0.10.1. Source integration is not a release or fleet rollout.

The private memory core now indexes declared Markdown sources. It provides scoped internal search, show, and status operations. It shares vector and fusion helpers with document retrieval. Its 16 dedicated tests cover namespace flooding, source rebinding, embedding failures, atomic model rebuilds, writer locking, and committed reader snapshots. Five matching CLI/MCP operations are merged at `f3754d9`: status, reindex, search, show, and bounded cited wakeup. Real CLI and MCP tests verify their payloads, scope, and error responses.

Promotion planning, apply, and recovery are implemented and reviewed in feature commit `50fd821`. Its parent-scoped gate passed 367 tests. Isolated integration checkpoint `019c86a` combines that source with the experimental daemon provider and production-sized vector-failure regressions. Its selected synthetic gate passed 59 tests. Those were earlier integration checkpoints. Promotion, the experimental provider and the vector-failure regressions are now in master. Production installation remains open.

The unpublished 0.11.0 candidate at `f9ec366` passed [packaged memory fixture checks](../research/data/2026-10-16-packaged-memory-acceptance.json). Actual CLI and MCP plans matched; publication passed the strict check, and fresh processes returned the same receipt. Reindex reused all three fixture entries with identical vector bytes. The base-only candidate used the existing shared CPU embedding owner without Torch or Sentence Transformers. Source, config, template and anchor bytes stayed unchanged. This verifies the private fixture, not production rollout or every V1 requirement.

Candidate `f9ec366` remains unpublished and is not releasable. A later packaged MCP probe found that it could create an index before returning a Markdown-state error. The [discovery audit](../architecture/discovery-indexing.md#source-verification-on-2026-10-16) records the negative result and isolated source corrections. The replacement package at `cdadc1f` passed native CLI/MCP checks on four invented Markdown-state fixtures. It preserved source, Git, and existing-index bytes. Final serial testing and master integration are now complete. Rollout remains open. The [new private wheel](../research/data/2026-10-16-packaged-offrepo-memory-acceptance.json) also passed native CLI/MCP user-memory checks outside Git. It preserved the invented source, created no document index, and correctly rejected implicit repo scope. This verifies the candidate fixture, not every V1 or fleet requirement.

The first candidate exposed an unresolved canonical template link during promotion. Its strict check failed and rollback removed the output. The renderer fix now fills that link; tests using the real research and spec templates pass. The combined promotion and surface regression gate passed 43 tests, with clean lint, formatting, types, parent backstop and focused renderer review. Earlier candidate artifacts remain unpublished and retained.

The [retrieval baseline](../research/2026-10-16-real-corpus-retrieval-baseline.md) now includes a fresh run of the 40-query reviewed pooled dataset. All 508 vector identities match, and a separate process reproduced all 40 raw and public hybrid controls. The labels remain provisional. The corpus reports now include the named embedding and reranking candidates. Bounded torch-free embedding and reranking daemon trials are recorded separately. The [measured decision](../decisions/2026-10-16-retain-bge-cpu-retrieval.md) retains bge-m3 on CPU without default reranking. Failed numerical calibrations remain negative evidence. Task 4 and its remaining comparison/verification requirements stay active. The [handoff decision](../decisions/2026-10-16-handoff-tool-family.md) retains the seven explicit tools. Configured abandonment subject paths now take effect in source.

Continue the [roadmap](../plans/2026-10-16-roadmap-completion.md), including host-consumer verification, the model-evaluation audit, promotion acceptance, documentation lifecycle work, and a new immutable rollout. The [history scope decision](../decisions/2026-10-16-conditional-document-history.md) keeps implementation conditional and deferred. Earlier snapshots below preserve evidence and unresolved audit inputs. They do not establish the current installed state.

Both packaged Codex and Claude source-plugin MCP checks now pass startup and hybrid retrieval through the existing CPU owner with four-document batches. Their catalog contains 35 tools, including seven memory operations. A private 0.11.0 wheel from `222b18e` matches all 56 source Python modules. No tag, publication, production package or registration was changed. Earlier failed probes and candidate artifacts remain preserved.

Fresh Claude plugin-only verification now passes through the actual installed registration. The catalog includes nine workflow skills and 28 MCP tools, and the invented fixture query used hybrid retrieval without degradation. Its duplicate standalone registration is removed. The [host verification record](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md#claude-plugin-only-verification-on-2026-10-16) preserves the process controls and remaining household, updater and fleet obligations.


The installed native client now also passes cleanup and retirement apply through
fresh MCP calls on invented isolated-worktree data. The
[mutation and consumer receipt](../research/data/2026-10-16-installed-native-mutations-and-consumers.json)
records preserved content, repaired links and appended decision evidence. A local
snapshot found 41 native MCP clients. Legacy updater integration and fleet
migration remain open in the [bridge report](../issues/2026-08-01-host-bridge-read-only-mount-breaks-mutating-tools.md#installed-native-mutation-verification-on-2026-10-16).

### Historical verification snapshots

- **The remaining roadmap is now an active execution goal.** The
  [roadmap plan](../plans/2026-10-16-roadmap-completion.md) tracks the full scope.
  Writing-payload, retirement-heading and scaffold-status repairs are merged
  into local master at `ad6b219`. Its serial suite passed 1,284 tests with three
  skips; lint, formatting, types and independent review passed. The installed
  runtime has not changed. Native host MCP mutation checks and
  the writing-docs pin snapshot passed. Memory/history design, retrieval
  experiments, legacy bridge checks and rollout still require work.

- **2026-10-16 integration and MCP verification:** the CPU deployment commit
  `15f7b28` is retained through a merge with its history intact. The existing source changes
  add explicit search-degradation reporting; they remain separate from the
  installed runtime. Fresh-session MCP checking, ranked search and an independent
  launch through the installed plugin manifest pass. Status reports CPU hybrid
  retrieval, 477 vectors and no semantic error at verification. The old session's
  Transport closed failure was not reproduced; its original cause is unconfirmed.
  The [review record](../process/2026-10-15-backlog-review.md) preserves the
  October 15 findings and records the follow-up. Earlier release and fleet
  statements below are historical evidence.

- **The 2026-08-29 issue is fixed on `fix/deferred-discovery-and-worktree-semantic-vectors`,
  and the fix is breaking.** Two independent defects: `using-agent-practice-docs` told Codex to run
  `tool_search`, which the observed host does not expose, so agents dropped to the CLI; and
  the embedding path abandoned work the daemon was still doing, then discarded vectors when
  it did. The daemon now answers busy instead of holding a connection, client budgets scale
  with the request, and the hybrid index commits vectors group by group and never deletes
  before it holds replacements. Search responses carry the backend that served them.
  Full suite 1242 passed / 3 skipped; ruff, format and basedpyright clean.

  **Two breaking changes gate rollout.** `PROTOCOL_VERSION` is `"4"`, which changes the
  socket path, and the search result is now an envelope rather than a flat list. Both reach
  a container only on reinstall. Reverting restores `"3"` and the old socket path, so a
  rolled-back client never reaches a `"4"` daemon and both can run in the fleet at once; the
  cost is a resident `"4"` daemon holding VRAM nothing will use, so a rollback includes
  stopping it. See the
  [issue](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md),
  [spec](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md) and
  [plan](../plans/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md), and the
  [rollback runbook](../runbooks/2026-08-30-rolling-back-the-0-10-0-breaking-release.md).
  How a release reaches the containers at all, including why a checkout-based container
  ignores the pin, is in
  [rolling an agent-practice-docs release into the fleet](../runbooks/2026-08-30-rolling-an-agent-practice-docs-release-into-the-fleet.md).

- **Version 0.9.6 clears the open issue backlog and lands two fixes that sat
  unmerged for two weeks.** Full serial suite: 1188 passed, 3 skipped. `make ci`
  passes, including both MCP startup smokes and the semantic smoke.
  `agentic-docs check --strict` exits 0 with no dangling and no `field_conflict`.
  Run this suite serially — `test_embed_daemon_multiprocess.py` spawns real
  processes and fails under `pytest -n 4`.

  **0.9.6 is rolled out.** Verified 2026-08-30:
  `shared-devtools/shell/agentic-docs/agentic-docs-pins.sh` pins `AGENTIC_DOCS_REF=v0.9.6` and
  `AGENTIC_DOCS_COMMIT=c1a8ee71fa0ef82762a5a4c4f2b319be3c192467`, and this container's
  installed tool reports `agentic-docs-mcp v0.9.6`. That closes the v0.9.4 lag described
  in [work this repository cannot finish](../process/2026-08-26-host-and-shared-devtools-work.md),
  whose rollout section is now historical. 0.10.0 is the release awaiting a pin bump.

  Three defects were in the shared daemon read path. `daemon_status` and
  `loader_status` refused a healthy shared daemon whenever the metadata's
  recorded `source` differed from the caller's own `__file__`, which for a
  connect-only client is the normal case; the source check now applies only to
  `stop_daemon` and `kill_daemon`, which signal the recorded pid. Relaxing it
  exposed a second defect, so `daemon_status` no longer reaps or probes the
  recorded pid in connect-only mode, where that pid belongs to the owner's
  namespace and can name an unrelated local process. An independent review then
  found the same hazard on `reap_recorded_daemon_if_any`, which `agent_practice_docs_status`
  calls on every health check; it is guarded too.

  Two fixes from 2026-08-08 had never reached `main`. The Codex SessionStart hook
  stamped a container-only absolute path into the artifact and failed on the host
  with exit 2; it now resolves the path when the hook runs. `make test` rewrote
  `dist/claude-bridge` and `dist/codex-bridge` in place, which are the roots a
  live session loads from; `AGENT_PRACTICE_DOCS_DIST_DIR` now names the staging location.
  Both need a fleet reinstall before they take effect anywhere.

  Four open issues closed. `doc-retirer` apply no longer splices at stale byte
  offsets, no longer half-flips status into a `field_conflict`, and no longer
  rewrites references to a document that is not moving. Link resolution no longer
  probes outside the repository or resolves a directory. `using-agent-practice-docs` gained
  the deferred tool discovery gate its accepted spec had specified with no
  implementation, and a real fallback when `AGENT-PRACTICE-DOCS.md` is absent. The
  append-only decisions guidance no longer contradicts the `decision` kind.

  It also wired `decision` into `agent-practice-docs new`, typed nine MCP tool parameters
  as `Literal`, and shipped handoff timing guidance. Typing the parameters made
  the tool surface 687 characters *larger*, not smaller, which is recorded in
  [the retained consolidation rationale](../decisions/2026-10-16-handoff-tool-family.md#retained-consolidation-rationale);
  it bought tool selection and three silent acceptances that now fail up front.

  What this release cannot finish is recorded in
  [work this repository cannot finish](../process/2026-08-26-host-and-shared-devtools-work.md):
  seven items needing the host, the shared-devtools repo, the host bridge or
  another container. All six owner questions are now decided.
- **Version 0.9.5 fixes a stray private embedding daemon.** The completion gate
  read `command` and `args` from the plugin manifest's agent-practice-docs MCP server entry
  and ignored the `env` block beside them, so the shared-daemon pins never
  reached the `agent-practice-docs` CLI it shells out to. The CLI fell back to its defaults
  and loaded a second copy of the model on `/tmp/agent-practice-docs-<uid>`, which showed up
  as a stray daemon holding GPU memory even in containers whose Claude, Codex and
  Grok registrations were all correct. Command and env now travel together, a
  malformed env block is skipped with a stderr warning, and
  `scripts/validate_plugin_artifacts.py` checks the shape at build time. See
  [Completion-Verification Gate](../architecture/completion-gate.md).
- **Version 0.9.4 is released and deployed.** Its bounded request
  framing implementation keeps the 1 MiB daemon limit, batches exact encoded
  document frames, allows one logical recovery, and bounds server reads at
  2 MiB under the original deadline. Focused tests, independent reviews, Ruff,
  BasedPyright, and the full serial suite pass. The released source, owner,
  bridge, client image, and active container plugins all use v0.9.4.

  The live household MCP proof rebuilt 113 documents into 1,502 chunks and
  stored all 1,502 vectors. Its MCP server reported `HybridBackend` with
  semantic data available. The shared owner moved from `unloaded` to `ready` on
  `cuda:0`. It also reset its embed activity age. See
  [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md); the
  request-framing design was deleted on 2026-08-28 after promotion there.
- **CLI and MCP status now report configured semantic-search intent.** Normal
  `agent-practice-docs status` and registered `agent_practice_docs_status` results add
  `semantic_search_configured`, `semantic_search_backend`, `semantic_mode`,
  `semantic_connect_only`, and `semantic_device_policy`. Semantic search reports
  configured `hybrid` unless it is explicitly disabled. Daemon reachability,
  loader state, and runtime fallback remain separate health facts. The feature is
  implemented and verified on `feat/configured-semantic-status`. The `0.9.3`
  source contains it, and the 0.9.3 client rollout completed. See
  [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md).
- **Architecture is the single source of truth.** How the engine works today —
  retrieval, semantic daemon, repo-wide discovery, the token-efficient read
  surface, governance/lifecycle engines, and the lifecycle model — lives under
  [docs/architecture/](../architecture/agent-practice-docs-engine.md). As of 2026-06-30 it is
  a C1 **overview/map** (`agent-practice-docs-engine.md`) plus seven focused subsystem docs
  (retrieval-semantic, read-surface, discovery-indexing, lifecycle-engines,
  mcp-cli-parity, completion-gate, handoffs), each with its own Agent Index and
  Evidence block. The design specs and implementation plans that produced it have
  been promoted there and retired (see [decisions](decisions.md) § Doc Retirement).
- **v0.5.13 added Markdown/Git state preflight.** It added a read-only
  preflight for Git-mode index builds and a read-only `agent-practice-docs doctor md` so
  agents get exact tracked-missing, untracked, ignored/excluded, and misplaced
  `docs/superpowers/**` diagnostics instead of low-level indexing tracebacks.
  Durable behavior lives in
  [discovery-indexing](../architecture/discovery-indexing.md) and
  [MCP/CLI parity](../architecture/mcp-cli-parity.md).
- **v0.5.8 was the prior documented release baseline.** It carries the post-v0.5.7 doc-template
  P1/P2 work and fixes the completion gate to run the plugin-pinned agent-practice-docs
  command instead of relying on `agent-practice-docs` from `PATH`. The prior release line
  (v0.5.5–v0.5.7) delivered the MCP/CLI handoff parity surface and hardened it:
  v0.5.5 added the `agent_practice_docs_handoff_*` MCP tools + `agent_practice_docs_list_issues`;
  **v0.5.6** added path-traversal guards (`validate_repo_relative_path`/`_base`)
  on every handoff MCP tool arg; **v0.5.7** made live-handoff-dir exclusion a
  hard engine built-in (`discover.HARD_EXCLUDE_GLOBS`), replacing the per-repo
  `exclude` footgun. The plugin is installed at v0.5.8 on the Claude + Codex
  hosts. Full suite 813 passed / 2 skipped; `agent-practice-docs check --strict` -> 0 issues.
- **v0.5.4** fixed semantic search silently serving lexical-only despite a
  fully-built embedding index: `chunk_doc` emitted empty heading-only sections the
  indexer embedded as identical `embed("")` vectors, poisoning vector KNN so
  fusion collapsed to a constant score; the health surface was also blind and
  destructive. v0.5.4 shipped DB-derived torch-free status truth, a non-destructive
  `status`, surfaced serving fallbacks, a scoped embed-daemon reaper, and the
  empty-section fix. Durable behavior lives in
  [retrieval-semantic](../architecture/retrieval-semantic.md).
- **v0.5.3** was the cold-start fix, made honest: `install.sh` pre-warms the
  plugin's `uvx [semantic]` env (torch) **and** downloads the bge-m3 model at
  install time via `agent-practice-docs warm`, streaming the download live and reporting from
  the real `semantic_ready` result. Root cause: Claude gates MCP startup on
  `MCP_TIMEOUT` (~30s default); a cold `[semantic]` install is ~43s/5GB, so tools
  were dropped ("connected but no tools"). NOTE: v0.5.1's `startup_timeout_sec`
  180→600 is honored by **Codex** but **ignored by Claude**. v0.5.0 (`3a4bcd4`) shipped status/field-conflict
  detection, conflict-aware lifecycle, the `last_verified` fix, abandonment
  detection, and the completion-verification gate.
- The **canonical agent-practice-docs MCP toolset + CLI parity** is the tested release
  contract (`agent_practice_docs_search/check/status/reindex/show/...` plus the governance
  tools); both surfaces share repo-root resolution and issue shape — see the
  [architecture doc](../architecture/agent-practice-docs-engine.md).
- The [product architecture contract](../specs/0001-self.md) now covers the
  subsystem boundaries, failure paths and verification requirements in place of
  the former self-spec placeholder. Its October 16 review corrected discovery
  guidance and reconciled the context pointers. Detailed behavior remains in
  the subsystem architecture docs.

## In-flight work

Current work is memory promotion planning, apply and recovery, plus baseline-reranker comparisons on `feat/baseline-rerank-trials`. The public memory surface is merged; remaining source work stays isolated from master. The earlier entries below remain audit inputs until the roadmap reconciles their obligations.

### Earlier in-flight notes

- **Client and local MCP no longer hold the shared uv cache lock, but the cache is
  still not prunable.** Client and local plugin manifests now name an installed
  console script by absolute path instead of `uv run` / `uvx`, so no uv process
  outlives the launch. See the
  [spec](../specs/2026-08-03-mcp-launch-without-uv-cache-lock.md) and
  [plan](../plans/2026-08-04-mcp-launch-without-uv-cache-lock.md).

  **The lock is host-wide, not per-container.** `/cache/uv` is a bind mount of one
  host directory (`/caches/uv` on `/dev/md126p6`), shared by every devcontainer on
  the machine. A uv process in any container holds the lock on the same file, so a
  single holder anywhere blocks the host's prune. Verified 2026-08-04.

  Two things still block a clean `uv cache prune`. Other containers run their own
  uv-launched MCP servers against that same shared cache; the spec reports two such
  processes observed in the agentic-docs-maintainer devcontainer, which is a separate
  container — that side needs its own change, and its launch mechanism is not
  verifiable from here. And existing fleet containers keep launching agent-practice-docs
  through `uvx` until their client plugins are rebuilt — the plugin is rebuilt from
  a commit-pinned source cache, so `AGENT_PRACTICE_DOCS_COMMIT` in
  `shared-devtools/shell/agent-practice-docs/agent-practice-docs-pins.sh` must bump and
  `setup-plugins.sh` must rerun before the new manifest reaches them. Shipping this
  change does not fix a running container.
- **Shared semantic daemon supervision is deployed.** The supervision design
  split into a product phase and a host phase. The product phase
  completed on 2026-07-19: `agent-practice-docs embed-daemon loader-status` ships as a
  torch-free read of the existing daemon's loader state. The five live states
  (`idle`, `loading`, `ready`, `unloaded`, `error`) exit `0`; only
  `state=unavailable` exits `1`. It never spawns a daemon, loads the model, cleans
  stale artifacts, or kills anything, so a supervisor can poll it freely. It is not
  zero-write: the default socket path may create or `chmod` the runtime directory,
  and the connect probe may `chmod` a non-private socket. The contract is documented
  in the [README](../../README.md) and
  [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md).
  The separate `machine-configuration` host phase now runs as a user service. It
  refuses ambiguous owners, preserves the single-owner and UID 1000 trust
  boundaries, retains GPU and shared-cache mounts, and keeps the 300-second model
  unload policy. This repository still adds no supervision, Docker,
  devcontainer, or systemd behavior.
- **Deferred MCP tool discovery is accepted for implementation.** Codex and Claude
  must search their deferred tool catalogs before treating initially hidden
  agent-practice-docs tools as unavailable or falling back to the CLI. The contract is in
  [MCP / CLI parity](../architecture/mcp-cli-parity.md); the design spec was
  deleted on 2026-08-28 after promotion there.
- **No implemented spec/plan is left un-retired.** Retirement sweeps have
  promoted every shipped spec/plan into the architecture docs and removed them: the
  first (15 docs), a second (the v0.5.0 governance + v0.5.4 semantic-serving sets,
  10 docs), and a third on 2026-06-30 (the async-semantic-daemon spec and the
  `agent-practice-docs check` reference-scan-gating spec + its P1/P2 plans, 4 docs) alongside
  decomposing the architecture monolith. See [decisions](decisions.md)
  § Doc Retirement; the 2026-07-03 Markdown preflight spec/plan was promoted and
  retired into architecture on this branch.
- **Doc-templates P1/P2 shipped and P1 was promoted** (2026-06-30).
  Delivered: five per-kind authoring templates (`docs/{research,specs,plans,runbooks,decisions}/TEMPLATE.md`,
  each `agent-practice-docs: ignore`-marked); the `agent-practice-docs new <kind> <slug>` scaffolder
  (`src/agent_practice_docs/workflows/documents/scaffold_doc.py` + CLI wired in `interfaces/cli/`), valid kinds
  `{research, spec, plan, runbook}`; and an "Authoring by kind" routing table in
  `AGENT-PRACTICE-DOCS.md` + `skills/using-agent-practice-docs/SKILL.md`. P2 shipped first-class
  `issue`/`decision` `Kind` values plus default inference for `docs/issues/**`
  and `docs/decisions/**`; `agent-practice-docs new issue/decision` remains out of scope.
  Full suite 808 passed / 2 skipped; `agent-practice-docs check --strict` → 0 issues.
  P3 shipped on 2026-07-01: `required_section_live_status_severity` controls live
  `missing_section` severity, and this repo/generated configs set broad
  `research`/`plan`/`runbook`/`decision`/`issue` required sections to advisory so
  `agent-practice-docs check --strict` exits 0 while surfacing D6's migration work-list.
  P4 shipped on 2026-07-01: the conformance-migration profile lives in
  `skills/doc-migrator/SKILL.md` § Profiles (queue = `missing_section` findings,
  read-only analyzer fan-out, single-writer human-gated batches, optional
  per-repo `error`-severity lock-in with `required_section_exclude` carve-outs),
  locked by tests in `tests/workflows/documents/checks/test_workflow_checks.py` and
  `tests/project/test_skills_present.py`. The migration ran on 2026-07-01: all 26
  advisory findings closed in two owner-approved batches (issue-doc heading
  renames + research-doc stub sections), and this repo's
  `required_section_live_status_severity` is now `"error"` — new live docs
  missing required sections block `agent-practice-docs check --strict`. Generated-scaffold
  defaults for new repos stay advisory.
  Durable behavior lives in [lifecycle-engines](../architecture/lifecycle-engines.md)
  § Engines. D7 shipped on 2026-07-01: the optional unvalidated `Audience`
  reader-need field (parse from both sources, advisory `field_conflict` only,
  surfaced + filterable in `find_docs`/CLI, template lines live) — durable
  behavior in [read-surface](../architecture/read-surface.md). All phases are
  complete; the implementation plans and the design spec were retired after
  promotion and deleted on 2026-08-28, with tombstones in
  [decisions](decisions.md).
  The bet is closed in [intent-map](intent-map.md).

## Tests / risk

The current source gate is 1,399 passed and three opt-in semantic tests skipped at `f3754d9`. Real capture caught a missing sqlite-vec load that synthetic ordinary-table fixtures missed; the fix now has real virtual-table coverage. Private daemons started by the final test runs were stopped after their own identities were checked. The shared CPU owner was preserved.

### Earlier risk notes

- Test suite lives under `tests/` (e.g. `test_hybrid_*.py`, `test_embed_daemon.py`,
  `test_doc_retire.py`, `test_search.py`, `interfaces/cli/`, `interfaces/mcp/`,
  `test_scaffold_doc.py`). **813 passed / 2 skipped** before the v0.5.8 release
  tag; 2 skips are semantic-env-gated. The Markdown preflight branch added
  `tests/index/test_md_state.py` plus CLI/server/discovery/index-health coverage and
  verified the full suite at 883 passed / 35 skipped before release prep.
- **Engine gap (resolved, v0.5.0):** the status-source conflict that let a stale
  Agent Index bullet silently override frontmatter and hide implemented docs is
  fixed — `detect_field_conflicts` emits an advisory `field_conflict` and
  lifecycle-candidate detection is now conflict-aware (any declared lifecycle
  status flags the doc). See [architecture](../architecture/agent-practice-docs-engine.md)
  § Governance & lifecycle engines.
- **Legacy location removed:** `docs/superpowers/**` no longer exists; remaining
  docs live under `docs/{architecture,context,process,research,specs}/`.
