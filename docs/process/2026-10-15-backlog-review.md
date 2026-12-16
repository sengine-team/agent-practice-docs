---
Status: active
Owner: agent-practice-docs
Created: 2026-10-15
Last verified: 2026-12-15
Kind: process
Level: I1
---

# Agent Practice Docs backlog review and cleanup record

This is the October backlog receipt. Use the [intent map](../context/intent-map.md) and [issue index](../issues/README.md) to find work that remains open. The inventory below describes the original review.

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Read when:** reconciling the backlog, deployment branch, old handoff, or Obsidian project card.
- **Search terms:** backlog review, cleanup, October 2026, deployment divergence, open issues

## Follow-up on 2026-10-16

The October 15 observations below are historical. Fresh-session MCP checking,
ranked retrieval and an independent launch through the installed manifest now
pass. Status reports CPU hybrid retrieval, 477 vectors and no semantic error.
The old transport closure was not reproduced, and its original cause remains
unconfirmed. No installed runtime or model owner was restarted.

The integration retains CPU release commit `15f7b28` through a merge rather
than rebasing the installed release history. Existing checkout edits were copied into an isolated
integration worktree for review and testing. The additional source changes use
an explicit search-degradation boolean; the installed 0.10.1 runtime retains its
older envelope until a separate rollout. Preserve that distinction when planning
the next release.

The full serial integration suite passed: 1,263 tests, with three model-dependent
skips. Ruff, formatting and BasedPyright passed. Both generated plugins passed
startup and hybrid retrieval checks.

The first suite run exposed stale 0.10.0 root plugin manifests. Aligning them
with project version and tag 0.10.1 fixed the two packaging failures.

No new runtime was installed or release published.

Repository artifact validation and Claude plugin validation passed. The optional
external Codex validator was unavailable. The generated Codex plugin passed
repository validation, startup and retrieval checks.

## Current priorities

Preserve the unmerged CPU deployment fix and reconcile it with master before planning another release. Local branch `release/cpu-shared-index-0.10.1` contains commit `15f7b28`, which is absent from master. Its worktree is `/mnt/tools/agentic-docs-cpu/release-source`. Master is at `226e53b` and declares version 0.10.0. The [October setup issue](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md) records deployed 0.10.1; that is recorded evidence, not a runtime check in this review.

The current checkout contains pre-existing source, test, packaging and staged documentation changes. This review preserves them. It does not establish that those changes pass the product tests.

## Handoff inventory

There is one open handoff: `docs/handoff/2026-08-26-213551-backlog-cleared-renamed-to-master-four-decisions-made.md`. Its scope is master, but its recorded worktree is `/workspaces/agentic-docs-mcp`, rather than this host checkout. Its base commit `9883745` predates substantial product and documentation changes. Its instructions to consider releasing 0.9.6 are historical: master already contains the 0.10.0 release commit `ab2f22e` and merge `ec0fdbf`.

Pointer checking finds one missing target: `docs/feature-requests/2026-07-03-context-aware-handoff-timing.md`. The request was removed after promotion; current behavior lives in [handoffs](../architecture/handoffs.md). Preserve the handoff as history until a successor is written for its scope. Do not follow its clean-checkout assumption or outdated rollout instructions.

## All open issue records

| Record | Evidence and disposition |
| --- | --- |
| [October host setup](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md) | Keep open. The report records successful synthetic retrieval and Codex plugin verification. Claude authentication, household latency and sibling-repository link policy remain unresolved. No household retrieval was run here. |
| [August discovery and vectors](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md) | Product fixes merged in `ec0fdbf`; architecture promotion landed in `28c0030`. The issue still says Open, its spec says accepted, and its plan says draft. Retirement candidates, with rollout and cross-container evidence to separate from product completion before closure. |
| [Writing payload parity](../issues/2026-08-27-writing-scope-doc-shapes-diverge-across-cli-and-mcp.md) | Keep open. CLI still emits `freeze_contract` and list-valued region kinds; MCP emits dict-valued `active_region_kinds`. The CLI doc-standard command reproduces its side of the mismatch. |
| [Tombstone headings](../issues/2026-08-27-doc-retirer-tombstone-format-breaks-heading-retrieval.md) | Keep open. `src/agentic_docs/doc_retire.py` still generates `## <date> Doc Retirement`. Preserve existing decision entries as reproduction evidence. |
| [Read-only bridge](../issues/2026-08-01-host-bridge-read-only-mount-breaks-mutating-tools.md) | Keep open pending current bridge verification. Historical mount evidence does not prove today's behavior. This session's MCP check and handoff-list calls both failed with Transport closed, before any mutation could be tested. |

## Requests, specs and plans

The feature-request directory contains only its README and template. There are no open request files there. The former timing request has already been promoted; its missing historical handoff pointer does not make it a new request.

The October 15 inventory found four non-template specs. The August 29 discovery/vector spec and its plan were retirement candidates described above. The August 3 cache-lock spec and August 4 plan recorded completed product work but three unrun host checks. The August 8 tool-consolidation spec was draft: enum typing had shipped, while family consolidation was deferred. The minimal self-spec was an explicit placeholder pending a full product architecture spec. These are historical inventory results, not the current spec count or lifecycle states.

The October 16 [handoff decision](../decisions/2026-10-16-handoff-tool-family.md) closes the remaining consolidation question by keeping seven explicit handoff tools. The original four-family design and enum-prose move were rejected. The consolidation draft is retired, with its corrected estimates and rationale preserved in that decision. No action dispatcher or client rename is required.

The [retrieval-stack research](../research/2026-10-04-retrieval-stack-alternatives.md) contains further proposals, including reranking and measured embedding trials. These are research follow-ups, not authorization to replace the deployed retrieval stack.

## Git cleanup boundaries

The deterministic git-cleanup status reports two merged branches eligible for deletion: `britons` and `fix/deferred-discovery-and-worktree-semantic-vectors`. It also reports the clean britons worktree as eligible. However, the old handoff explicitly calls britons externally managed. Keep that worktree until its ownership restriction is resolved. Do not remove the unmerged CPU release branch or its worktree.

One stash remains. The historical handoff calls it redundant, but this review did not inspect its contents. Keep it. No branches, worktrees, stashes or build directories were deleted.

## Obsidian reconciliation

The registered active vault is `vault` at `/home/local-user/obsidian/vault`. Its Agent Practice Docs project card previously presented the August fleet pin as the main next action. This review updated it to distinguish the deployed CPU branch, the product backlog and fresh-session MCP failure.

Keep the separate shared-tool installation follow-up active: it covers multiple tools and cannot close on Agent Practice Docs evidence alone.

## Runtime inventory

A read-only Docker listing found 38 running `agentic-docs-client:0.10.1` containers and one `agentic-docs-cpu:0.10.1` owner. The desktop project note recorded 73 clients earlier on October 15; counts have changed, so do not infer all remaining clients are abandoned. None were stopped.

The current user MCP launcher now delegates to `agentic-docs-host`, whose installed wrapper runs a host runtime through bubblewrap. The older `agentic-docs-container` wrapper still launches Docker clients. This establishes two available launch paths, not which path every running agent uses. Inspect client ownership before stopping containers.

## Verification and remaining work

Initial `agentic-docs check` reports 33 stale warnings, with no other issue types. These age warnings do not justify blanket date refreshes. No document was retired or deleted in this review. Retirement writes require an isolated worktree and evidence-backed lifecycle decisions under [the lifecycle process](spec-lifecycle.md).

MCP discovery succeeded, but both attempted MCP calls returned Transport closed. CLI fallback was used for that specific failure.

CLI handoff listing, pointer checking, neighbors, writing-standard retrieval and the Git cleanup audit completed. The initial vault check passed. Product tests, fleet rollout, live bridge mutation and household ranked searches were not run.

Next, reconcile the CPU release commit and existing source edits. Verify a fresh plugin session. Before retiring the discovery/vector documents in an isolated worktree, run the plan’s cross-container and dogfood checks or document superseding evidence. Write a successor handoff. Then address the two confirmed product defects and outstanding host checks. This review does not claim those steps are complete.
