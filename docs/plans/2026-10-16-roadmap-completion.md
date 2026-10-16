---
Status: active
Owner: docgraph
Created: 2026-10-16
Last verified: 2026-10-16
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: N/A
Disposition: Active until the requirement audit proves no required roadmap work remains.
---

# Complete the remaining Docgraph roadmap

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-10-16
- **Audience:** how-to
- **Read when:** continuing the owner's request to finish the remaining roadmap.
- **Search terms:** roadmap completion, open issues, memory, history, retrieval evaluation, host verification, rollout
- **Relates to:** [intent map](../context/intent-map.md); [backlog review](../process/2026-10-15-backlog-review.md)
- **Evidence:** `docs/issues/`, `docs/specs/`, `docs/research/`, `docs/process/2026-08-26-host-and-shared-devtools-work.md`

## Goal

Finish the remaining Docgraph roadmap and verify each requirement against current source, tests, installed consumers or an explicit decision. Keep this plan active until that audit proves no required work remains.

## Architecture

Build on the current graph, lexical/vector retrieval, shared embedding daemon and governed Markdown. Keep live document retrieval separate from raw memory and historical content. Source integration, release publication, installed packages and loaded processes need separate evidence.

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

**Files:** `src/docgraph/cli.py`, `src/docgraph/server.py`, `src/docgraph/doc_retire.py`, shared writing helpers and corresponding tests.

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
- [x] Complete fresh Claude plugin-only verification. The [October 16 test](../issues/2026-10-12-local-desktop-docgraph-setup.md#claude-plugin-only-verification-on-2026-10-16) used the actual installed registration, found nine skills and 28 tools, and retrieved the invented fixture through hybrid search. The duplicate standalone entry was removed after raw-response verification. Other local plugins and hooks were disabled for this process only; curator execution and fleet rollout were not tested.
- [ ] Inspect the current household ranked-request problem within an explicit governance-document scope; preserve record roots and existing vectors.
- [x] Resolve cross-repository link representation with a sibling fixture and navigation/integrity evidence. The accepted decision keeps graphs separate and uses portable HTTPS where available. It requires actual opener verification before using a file URI. The parser fix is merged; installed consumers still need the new release.
- [x] Complete the cache-lock probe, host cleanup-worker check and real-prune/restart proof, preserving active workloads. The [October 16 verification](../issues/2026-10-12-local-desktop-docgraph-setup.md#shared-cache-prune-and-installed-mcp-restart-on-2026-10-16) records a normal 111.9 GiB prune, an acquired and released exclusive lock, and successful fresh installed MCP hybrid retrieval. No cleanup service is installed, and no scheduled worker was added.
- [ ] Verify current agentic-docs-maintainer launch configuration and status-tray integration instead of relying on August observations.
- [x] Verify deployed pins, paths and launchers against their maintained source without overwriting unrelated shared-devtools edits. The [October 16 audit](../issues/2026-10-12-local-desktop-docgraph-setup.md#installed-source-and-launcher-fingerprints-on-2026-10-16) confirms all three native launcher byte matches, the pinned wheel digest, and all 44 installed Python files in both the native host client and CPU owner container. This verifies the installed 0.10.1 baseline; the legacy updater, other consumer checks and Task 6 rollout remain open.

## Task 3 — Resolve memory and historical-retrieval work

**Files:** [memory research](../research/2026-06-25-agent-memory-systems-and-docgraph-extension.md), [memory V1 design](../specs/2026-10-16-scoped-memory-v1.md), [Git-history research](../research/2026-06-26-git-backed-doc-history-research.md), implementation and tests.

**Interfaces:** scoped recall, explicit memory sources, bounded wakeup packets, evidence-backed promotion and separately labelled historical retrieval.

**Steps:**

- [x] Resolve memory profile identity, repo identity/storage, import formats and evidence requirements in the memory V1 design.
- [x] Write and review the memory V1 spec, then record an accepted spec or explicit build decision before implementation. The October 16 design records the reviewed build decision; implementation remains open.
- [ ] Deliver the accepted scoped V1 requirements: read-only source indexing; search/show/status/reindex; bounded cited wakeup; promotion plan/apply; shared semantic core; separate memory tables. The foundation is merged at `c147412` and private index/retrieval core at `f553efd`. Sixteen dedicated core tests pass. Five public CLI/MCP operations and bounded cited wakeup are merged at `f3754d9`, with real transport payload and scope tests. Promotion is implemented and reviewed at feature commit `50fd821`, with 367 parent-scoped tests passed. It is combined in `019c86a` but awaits the full serial gate before master integration and deployment.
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
- [ ] Record measured decisions. Deploy replacements only when the evidence supports them; preserve valid negative results.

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

- [ ] Run the full serial gate and required independent review on final source.
- [ ] Publish a new immutable version with a rollback for the search and writing response changes.
- [ ] Update consumer version, commit and artifact digest pins together.
- [ ] Install through the actual service owners and verify loaded version/fingerprint plus real retrieval per consumer.
- [ ] Verify persistence and cache reuse without deleting existing indexes or starting private model owners.

## Task 7 — Close the documentation and roadmap audit

**Files:** architecture, intent map, current state, decisions, issue/spec/plan records, scoped handoffs and Obsidian project card.

**Interfaces:** current truth, historical evidence, unresolved decisions and continuation pointers.

**Steps:**

- [ ] Promote completed behavior and retire resolved issues/specs/plans after link-impact checks.
- [ ] Preserve remaining obligations from older handoffs and replace obsolete continuation instructions with verified current state.
- [ ] Reconcile Obsidian through its installed vault command and commit only affected notes.
- [ ] Run reindex, strict checks, protected-region verification and final readability review.
- [ ] Audit every numbered requirement, acceptance test, command and deliverable in the referenced roadmap sources. Leave the goal active whenever evidence is missing, weak or contradictory.
