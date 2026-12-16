---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: N/A
Disposition: Active until the requirement audit proves no required roadmap work remains.
---

# Complete the remaining Agent Practice Docs roadmap

The task results below describe the October roadmap run. The [intent map](../context/intent-map.md) carries forward its remaining product work, and [current state](../context/current-state.md) records later releases.

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** how-to
- **Read when:** continuing the owner's request to finish the remaining roadmap.
- **Search terms:** roadmap completion, open issues, memory, history, retrieval evaluation, host verification, rollout
- **Relates to:** [intent map](../context/intent-map.md); [backlog review](../process/2026-10-15-backlog-review.md)
- **Evidence:** `docs/issues/`, `docs/specs/`, `docs/research/`, `docs/process/2026-08-26-host-and-shared-devtools-work.md`

## Goal

Finish the remaining Agent Practice Docs roadmap and verify each requirement against current source, tests, installed consumers or an explicit decision. Keep this plan active until that audit proves no required work remains.

## Architecture

Build on the current graph, lexical/vector retrieval, shared embedding daemon and governed Markdown. Keep live document retrieval separate from raw memory and historical content. Source integration, release publication, installed packages and loaded processes need separate evidence.

Release 0.11.0 is published from `5cab515`. Consumer pins `7eace91` are merged remotely.

The native host, shared CPU owner, and generic container client are installed and pass the [runtime acceptance checks](../research/data/2026-10-16-0.11-runtime-acceptance.json), including scoped memory and invented draft promotion.

Fleet-profile acceptance, installed active-promotion success, and the final requirement audit remain open.

### Earlier implementation checkpoints

These paragraphs record the implementation state before the release above.

Execution began at master commit `6e7fde8`. The verified source baseline through `2f4a416` includes the memory configuration/import foundation, private scoped index and retrieval core, external file-URI analysis, configured abandonment subject paths, and benchmark tools. Its serial suite passed 1,406 tests, with three semantic tests skipped. Matching CLI/MCP operations in source provide memory status, reindex, search, show, and bounded cited wakeup.

Isolated integration checkpoint `019c86a` combines reviewed promotion, the experimental daemon provider, and production-sized vector-failure tests. Its selected synthetic gate passed 59 tests. Final serial integration testing remains open. These features are not yet in master or installed. CPU deployment history is merged. The changed source behavior is not deployed. The installed 0.10.1 host runtime still uses the older nullable-reason envelope and skips file-URI analysis.

## Tech Stack

- **Language / runtime:** Python 3.13 or later, Typer and MCP.
- **Storage and retrieval:** Git, Markdown, SQLite FTS5, sqlite-vec and the shared bge-m3 CPU daemon.
- **Verification:** Ruff, BasedPyright, pytest, plugin artifact checks and real CLI/MCP calls.
- **Consumers:** host and configured container clients; shared-devtools deployment configuration; writing-docs; the Obsidian project card.

## Global Constraints

- Preserve unrelated edits, live indexes, model identity, existing releases and active sessions.
- Use an isolated worktree for lifecycle changes. Promote durable facts and preserve unresolved requirements before retiring their source documents.
- Do not treat a green narrow test as proof of broader deployment or acceptance criteria.
- Existing conditional deferrals and rejected proposals remain explicit. Do not silently relabel unfinished work to make the roadmap look empty.
- Research proposals need their design questions resolved before implementation. Evaluate conditional model changes before deciding whether to deploy them.
- Use a new release version for changed release bytes. Verify every requested consumer independently.
- Capture any action that needs owner input without blocking independent work.

## Task 1 — Fix the two confirmed product defects

**Files:** `src/agent_practice_docs/cli.py`, `src/agent_practice_docs/server.py`, `src/agent_practice_docs/doc_retire.py`, shared writing helpers and corresponding tests.

**Interfaces:** CLI and MCP writing payloads; per-document retirement decision headings.

**Steps:**

- [x] Use one writing payload contract: separate communication body and doc addendum, plus dictionary-valued active region kinds.
- [x] Verify repo, nested-cwd, environment, off-repo and hermetic communication behavior through both real surfaces.
- [x] Preserve text rendering and inspect executable consumers before changing JSON.
- [x] Write one H3 retirement entry per document with its relative path in the heading.
- [x] Prove two-document section retrieval, retained evidence and transactional rollback.
- [x] Run lint, formatting, types, scoped tests and independent review before integration.

## Task 2 — Finish host and consumer verification

**Files:** host launcher and plugin registrations; shared-devtools CPU deployment, fleet pins and status integration; host setup and read-only bridge reports; [sibling-link decision](../decisions/2026-10-16-external-repository-links.md).

**Interfaces:** installed plugin startup, project writes, shared socket access and cache ownership.

**Steps:**

- [x] Verify current installed MCP mutations on invented fixture data. On October 16, context initialization, handoff retirement and effective archive pruning succeeded through the installed host client.
- [x] Locate the writing-docs consumer and compare its vendored communication core. Canonical and vendored SHA-256 both equal `3ef32b886ed7d0647fb2655831c52c1401db25dd5d4c6d769aaaeda7c8c7e2c7`.
- [ ] Verify the original read-only bridge independently: identify configured and active consumers, then repair its mutations or prove their replacement migration before closing the report. Host-launcher success alone does not close this defect.
- [x] Complete fresh Claude plugin-only verification. The [October 16 test](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md#claude-plugin-only-verification-on-2026-10-16) used the actual installed registration, found nine skills and 28 tools, and retrieved the invented fixture through hybrid search. The duplicate standalone entry was removed after raw-response verification. Other local plugins and hooks were disabled for this process only; curator execution and fleet rollout were not tested.
- [ ] Inspect the current household ranked-request problem within an explicit governance-document scope; preserve record roots and existing vectors.
- [x] Resolve cross-repository link representation with a sibling fixture and navigation/integrity evidence. The accepted decision keeps graphs separate and uses portable HTTPS where available. It requires actual opener verification before using a file URI. The parser fix is merged; installed consumers still need the new release.
- [x] Complete the cache-lock probe, host cleanup-worker check and real-prune/restart proof, preserving active workloads. The [October 16 verification](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md#shared-cache-prune-and-installed-mcp-restart-on-2026-10-16) records a normal 111.9 GiB prune, an acquired and released exclusive lock, and successful fresh installed MCP hybrid retrieval. No cleanup service is installed, and no scheduled worker was added.
- [ ] Verify current agentic-docs-maintainer launch configuration and status-tray integration instead of relying on August observations. Reviewed SeriesEngine and Agent Practice Docs development-client source fixes are merged remotely at `302861c` and `5fe21ce`. Live profile acceptance remains open. All 14 maintained profiles resolve in the private rollout preview.
- [x] Verify deployed pins, paths and launchers against their maintained source without overwriting unrelated shared-devtools edits. The [October 16 audit](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md#installed-source-and-launcher-fingerprints-on-2026-10-16) confirms all three native launcher byte matches, the pinned wheel digest, and all 44 installed Python files in both the native host client and CPU owner container. This verifies the installed 0.10.1 baseline; the legacy updater, other consumer checks and Task 6 rollout remain open.

## Task 3 — Resolve memory and historical-retrieval work

**Files:** [memory research](../research/2026-06-25-agent-memory-systems-and-agent-practice-docs-extension.md), [memory V1 design](../specs/2026-10-16-scoped-memory-v1.md), [Git-history research](../research/2026-06-26-git-backed-doc-history-research.md), implementation and tests.

**Interfaces:** scoped recall, explicit memory sources, bounded wakeup packets, evidence-backed promotion and separately labelled historical retrieval.

**Steps:**

- [x] Resolve memory profile identity, repo identity/storage, import formats and evidence requirements in the memory V1 design.
- [x] Write and review the memory V1 spec, then record an accepted spec or explicit build decision before implementation. The October 16 design records the reviewed build decision. Implementation is in 0.11.0; the final acceptance audit remains open.
- [ ] Deliver the accepted scoped V1 requirements: read-only source indexing; search/show/status/reindex; bounded cited wakeup; promotion plan/apply; shared semantic core; separate memory tables. The foundation is merged at `c147412` and private index/retrieval core at `f553efd`. Sixteen dedicated core tests pass. Five public CLI/MCP operations and bounded cited wakeup are merged at `f3754d9`, with real transport payload and scope tests. Promotion was implemented and reviewed at feature commit `50fd821`, with 367 parent-scoped tests passed, then combined in `019c86a` before final integration. Release 0.11.0 now includes that source and passed the full serial gate. Installed generic native and container clients pass scoped recall and draft promotion; the complete V1 acceptance audit remains open.
- [ ] Preserve the V1 exclusions: no automatic conversation capture, second graph engine or unsolicited memory writes.
- [ ] Resolve Git history ref scope, changed snapshots versus full presence, cost limits, unreachable objects, garbage collection and deleted-content privacy before implementation.
- [x] Determine whether the history proposal's conditional product goal is active under the owner's roadmap request. The [scope decision](../decisions/2026-10-16-conditional-document-history.md) preserves the original research condition. History implementation remains deferred until an explicit product decision adopts document-evolution queries as a product goal; it is not implemented. The design questions above remain prerequisites for that future build.

## Task 4 — Evaluate retrieval improvements

**Files:** [retrieval-stack research](../research/2026-10-04-retrieval-stack-alternatives.md), [provisional corpus baseline](../research/2026-10-16-real-corpus-retrieval-baseline.md), evaluation corpus, runners and resulting decision/evidence.

**Interfaces:** existing hybrid ranking and proposed reranker, embedder and serving alternatives.

**Steps:**

- [x] Build the specified 30–50-query relevance set and measure recall@k and nDCG@10. The 40-query reviewed pooled dataset has 64 positive judgments and a fresh CPU baseline. All 508 vector identities and all 40 hybrid raw/public replays match. Labels remain provisional, not human gold or exhaustive judgments.
- [ ] Compare the named reranking candidates against added latency on this corpus.
- [ ] Compare Qwen3-Embedding-0.6B and EmbeddingGemma-300M against bge-m3, with and without reranking.
- [ ] Test the proposed torch-free backend for quality, memory, startup and installation cost.
- [x] Record measured decisions. The [measured retrieval decision](../decisions/2026-10-16-retain-bge-cpu-retrieval.md) retains bge-m3 on CPU without default reranking. Negative calibrations remain preserved. The remaining Task 4 comparison and verification criteria stay open; declining deployment does not close them.

## Task 5 — Reconcile every remaining proposal and conditional defect

**Files:** intent map, [handoff-family decision](../decisions/2026-10-16-handoff-tool-family.md), tool-consolidation draft, self-spec, discovery and lifecycle configuration/code/tests.

**Interfaces:** current tool contracts, abandonment subject mapping, temporal comparison and daemon process lifecycle.

**Steps:**

- [x] Resolve the handoff-family consolidation proposal using its corrected estimates and explicit tested tool-name contract. The October 16 decision retains the seven explicit tools and closes the handoff-only proposal without a rename.
- [x] Resolve the minimal self-spec placeholder against the current architecture map.
- [x] Fix the spec template and scaffold override path that emit unsupported `accepted` lifecycle status. Keep acceptance evidence separate from lifecycle metadata.
- [x] Audit cross-worktree sharing, per-document subject mapping, non-zero-padded dates and zero-window reaping against their stated triggers and accepted decisions. The [conditional-defect decision](../decisions/2026-10-16-conditional-defect-audit.md) records 33 scoped regressions, a bounded two-worktree probe and the 42-file metadata scan, with their limits.
- [x] Implement triggered or required fixes. Source commit `3407605` repairs the ignored `subject_paths` mitigation and has default/unrelated/matching-path regressions. The [audit decision](../decisions/2026-10-16-conditional-defect-audit.md) retains the other original limits without claiming per-document mapping, flexible date parsing or a zero-window reaper. The separate daemon test-quality follow-up remains in its active workset.

## Task 6 — Release and verify the requested runtime

**Files:** product version/manifests, release artifacts, consumer pins and installed runtime configuration.

**Interfaces:** immutable source/tag/artifact identity, plugin tool contracts, CPU owner and host/container launchers.

**Steps:**

- [x] Run the full serial gate and required independent review on final source. The local serial suite passed 1,515 tests, with all three opt-in model tests passing separately. GitHub CI passed at `cb75cfc`. That commit adds only explicit test-fixture Git identity to the release source.
- [x] Publish a new immutable version with a rollback for the search and writing response changes. Release 0.11.0 publishes the exact wheel and source archive from `5cab515`; prior runtime and owner configuration remain retained.
- [x] Update consumer version, commit and artifact digest pins together. Shared-devtools remote master contains pin commit `7eace91`.
- [ ] Install through the actual service owners and verify loaded version/fingerprint plus real retrieval per consumer. The native host, shared CPU owner, Claude registration, and generic container client are updated. All 56 installed Python modules match the wheel in each runtime. Fresh native/container MCP retrieval passed. Fleet-profile and remaining plugin acceptance stay open.
- [ ] Verify persistence and cache reuse without deleting existing indexes or starting private model owners. Installed native/container memory reindex reused the existing entry, and promotion replay returned the same committed receipt. Broader document-cache and consumer persistence verification remain open.

### Roll back the host and CPU owner

The [runtime receipt](../research/data/2026-10-16-0.11-runtime-acceptance.json) records the retained 0.10.1 images, runtime, configuration and launcher hashes. Its native backup matches the current activation. Automated restoration tests passed. A live downgrade was not run.

1. Coordinate new client launches and verify the retained hashes and image IDs in the receipt. Stop if the current launchers no longer match the native activation backup; the rollback installer refuses intervening edits. Check the active-file manifest and preserve the current owner files and container launcher before changing anything:

   ```bash
   set -euo pipefail
   sha256sum -c /mnt/tools/agentic-docs-cpu/releases/0.11.0/retained-rollback.sha256
   sha256sum -c /mnt/tools/agentic-docs-cpu/releases/0.11.0/active-runtime.sha256
   active_backup=$(mktemp -d /mnt/tools/agentic-docs-cpu/before-rollback.XXXXXX)
   cp -a -- /mnt/tools/agentic-docs-cpu/.env /mnt/tools/agentic-docs-cpu/compose.yaml /home/local-user/.local/bin/agentic-docs-container "$active_backup/"
   printf '%s\n' "$active_backup" > /mnt/tools/agentic-docs-cpu/rollback-0.11.0-20261016T235310/active-backup.path
   ```

2. Restore the prior Claude marketplace and plugin using the commands below. Preserve the prior enabled state recorded by the update transaction.

   ```sh
   claude --setting-sources user plugin marketplace add /mnt/work/projects/agentic-docs/dist/local-desktop-0.10.1/claude-local --scope user
   claude --setting-sources user plugin marketplace update agentic-docs-local
   claude --setting-sources user plugin update agentic-docs@agentic-docs-local --scope user
   ```

3. Restore the previous native runtime and its three launchers with the retained standalone installer:

   ```sh
   /mnt/tools/agentic-docs-cpu/releases/0.11.0/rollback-host-client.sh --rollback /home/local-user/.local/state/agentic-docs-host/20261016T235332-1138770
   ```

4. Restore the prior container launcher and CPU-owner configuration. Stage each file before replacing its active path:

   ```bash
   set -euo pipefail
   active_backup=$(cat /mnt/tools/agentic-docs-cpu/rollback-0.11.0-20261016T235310/active-backup.path)
   test -d "$active_backup"
   sha256sum -c /mnt/tools/agentic-docs-cpu/releases/0.11.0/retained-rollback.sha256
   sha256sum -c /mnt/tools/agentic-docs-cpu/releases/0.11.0/active-runtime.sha256
   cmp /mnt/tools/agentic-docs-cpu/.env "$active_backup/.env"
   cmp /mnt/tools/agentic-docs-cpu/compose.yaml "$active_backup/compose.yaml"
   cmp /home/local-user/.local/bin/agentic-docs-container "$active_backup/agentic-docs-container"
   rollback=/mnt/tools/agentic-docs-cpu/rollback-0.11.0-20261016T235310
   install -m 755 "$rollback/agentic-docs-container.before" /home/local-user/.local/bin/agentic-docs-container.rollback
   mv -T /home/local-user/.local/bin/agentic-docs-container.rollback /home/local-user/.local/bin/agentic-docs-container
   for name in .env compose.yaml; do
       install -m 644 "$rollback/$name" "/mnt/tools/agentic-docs-cpu/$name.rollback"
       mv -T "/mnt/tools/agentic-docs-cpu/$name.rollback" "/mnt/tools/agentic-docs-cpu/$name"
   done
   docker compose --project-name agentic-docs-cpu --project-directory /mnt/tools/agentic-docs-cpu -f /mnt/tools/agentic-docs-cpu/compose.yaml up -d --wait --wait-timeout 300
   ```

5. Verify loaded 0.10.1 versions and fresh CLI/MCP hybrid fixture retrieval. Existing sessions need fresh processes to load the restored code. This procedure covers the current host and generic container paths; a later fleet rollout needs its own per-profile rollback records.

## Task 7 — Close the documentation and roadmap audit

**Files:** architecture, intent map, current state, decisions, issue/spec/plan records, scoped handoffs and Obsidian project card.

**Interfaces:** current truth, historical evidence, unresolved decisions and continuation pointers.

**Steps:**

- [ ] Promote completed behavior and retire resolved issues/specs/plans after link-impact checks.
- [ ] Preserve remaining obligations from older handoffs and replace obsolete continuation instructions with verified current state.
- [ ] Reconcile Obsidian through its installed vault command and commit only affected notes.
- [ ] Run reindex, strict checks, protected-region verification and final readability review.
- [ ] Audit every numbered requirement, acceptance test, command and deliverable in the referenced roadmap sources. Leave the goal active whenever evidence is missing, weak or contradictory.

## Session closeout on 2026-10-17

The [delivery and remaining-work report](../research/2026-10-17-session-delivery-and-remaining-work.md) records the 0.11.1 release, actual activation, validation limits and unfinished obligations. The user paused implementation and requested a handoff and pane closure. The original roadmap remains incomplete.

## Complexity budget

This budget covers the December 15 documentation update. The original plan and
its implementation results remain above.

| Item | Budget | Planned | Over by | Reason |
| --- | --- | --- | --- | --- |
| New modules or packages | 0 | 0 | 0 | Documentation only |
| New external services or daemons | 0 | 0 | 0 | Documentation only |
| New protocols or wire formats | 0 | 0 | 0 | Documentation only |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | Documentation only |
| New lines, estimated | 0 | 0 | 0 | No code changes |

## Library search

Not needed: this documentation update only records current source behavior.
