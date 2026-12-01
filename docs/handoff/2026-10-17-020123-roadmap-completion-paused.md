---
kind: handoff
status: "active"
created: "2026-10-17"
created_at: "2026-10-17T02:01:23Z"
owner: "codex"
branch: "master"
scope: "roadmap-completion"
worktree: "/mnt/work/projects/agent-practice-docs"
base_commit: "e1d95022e779c718551f115bba47df44ecb8a573"
supersedes: ""
handoff_reason: "user_requested"
host: "codex"
---

# Roadmap completion paused after 0.11.1 rollout

## Goal

Finish the original Agent Practice Docs handoff, issue/request, repository, documentation and Obsidian cleanup. The user paused work after a long session, then requested this handoff, a delivery report and closure of this pane. Do not resume implementation merely because this handoff exists.

## Done

Released 0.11.1 with scoped memory, promotion and MCP fixes. The final source suite passed 1,529 tests with three skips; independent source review and both release CI runs passed. Activated the native client, Claude registration and shared CPU owner. Prepared and verified the new container client. CPU/GPU model trials retained BGE CPU without a default reranker.

Read the delivery report for evidence, exact versions, limits and remaining tasks. It is the companion record rather than another completion claim.

## Not yet done

Codex registration remains 0.11.0. Fresh global container verification and post-owner-restart document-cache comparison are pending. Full roadmap acceptance, selected fleet checks, Torch-free model criteria, household and Series/tray follow-ups, lifecycle reconciliation, Obsidian and guarded Git cleanup remain open. No new implementation is authorized by this closeout alone.

## Failed approaches

Adding the new Codex marketplace failed because its name was already registered from a different source. No subsequent plugin installation ran. Check configuration and old cache hashes against the backup before a guarded remove-marketplace/add/install transaction. Do not remove the plugin itself.

A cold tagged-source startup exceeded 30 seconds while dependencies downloaded. Warming with the CPU Torch backend allowed the exact tagged MCP gate to pass. This does not prove the default cold CUDA install meets startup limits.

A citation-age parity test crossed a wall-clock second. A retrieval-local controlled clock fixed the test; production timing semantics stayed unchanged. Fully evidence-backed promotion output remained byte-identical across four renderer comparisons.

The Q8 Gemma and BGE daemon conversion probes failed their numerical thresholds. Do not silently treat the single-pair Qwen probe as full corpus acceptance or rerun the nine-hour CPU trial.

## Key decisions

Keep BGE on CPU and no default reranker. Keep base/native/container clients free of Torch. Preserve busy sessions, user edits, private source bytes, shared caches and rollback assets. History expansion remains deferred. Household work is limited to governance documents; private financial records are outside this sweep.

## Current state

Master/tag v0.11.1 are at the base commit above. The roadmap worktree is at `7df839f`, behind the release version bump. The release worktree is frozen at the tagged source. The original August handoff belongs to another scope and was not superseded.

Native runtime is `/home/local-user/.local/share/agentic-docs-host/0.11.1-a066a5efbe84`. Claude's actual cache uses `0.11.1-local.e1d95022e779c718551f115bba47df44ecb8a573`, with a hyphen instead of a plus. Its fresh installed MCP manifest passed 35 tools and hybrid fixture retrieval.

Rollback assets remain at `/mnt/tools/agentic-docs-cpu/rollback-0.11.1-sgijmk00` and native transaction records at `/home/local-user/.local/state/agentic-docs-host/updates/transaction.VmwzH5`. Both directories exist on the host; the MCP pointer checker cannot see them.

The CPU owner loaded 0.11.1 and was healthy. The selector points at the new client. Prepared clients passed memory acceptance, but the final global container check after activation did not run.

Shared-devtools primary is at `c790f786e9263ed7ff62e67f9b8587f3a05a2eaa`. Its merge preserves nine unpublished commits and 25 dirty files with staging state. Published pin commit is `bf19391`; the local merge was not pushed. Do not reset that checkout.

No execution handle was known live at pause. No reboot, image prune, private index deletion or forced history change occurred. Obsidian remains at an earlier checkpoint.

## Pointers

- `docs/research/2026-10-17-session-delivery-and-remaining-work.md`
- `docs/plans/2026-10-16-roadmap-completion.md`
- `.agentic-docs/release-0.11.1/`
- `.agentic-docs/release-0.11.1/codex-before-update/manifest.json`
- `.agentic-docs/release-0.11.1/document-cache-before-owner.json`
- `.agentic-docs/release-0.11.1/owner-activation.json`
- `.agentic-docs/release-0.11.1/prepared-memory-acceptance.json`
- `docs/research/data/2026-10-16-0.11-runtime-acceptance.json`
- `.worktrees/roadmap-completion/.superpowers/sdd/2026-10-16-roadmap-completion/progress.md`
- `/home/local-user/obsidian/vault/Projects/Code/Documentation search and graph.md`

## Resume steps

1. Wait for an explicit resume request. Inspect Git drift and pointer existence before acting.
2. Read the report and local receipts. Verify Codex configuration/cache against backups. Consult installed CLI help for marketplace replacement and provide rollback before mutation.
3. Test the new installed Codex manifest. Preserve all older assets; prior plugin installs have pruned old caches.
4. Run the actual global container MCP/hybrid check using the existing solar/cooking fixture. Compare its `.agentic-docs/index.db` vectors, IDs, sequence, model and source hashes against the snapshot. Use the snapshot's hash method rather than older receipts' different method.
5. Audit the original plan and remaining criteria. Finish bounded obligations, then reconcile docs and Obsidian. Use guarded cleanup only after classifying worktrees and preserving rollback evidence.

## Setup & warnings

Use applicable repository and skill instructions. Root commands use pkexec-queued, never sudo. Do not print credentials, private source text or full environment/container configurations. The approved Hugging Face account still lacked saved local authentication at the last checkpoint.

The acceptance scratch directory `/mnt/work/.agentic-docs-0.11.1-acceptance-xvn9usgp` contains invented fixtures and private receipts. Do not confuse it with real user memory. The document fixture is under `.agentic-docs/setup-2026-10-12/fixture`; its document database is `.agentic-docs/index.db`. Memory state uses separate profile databases.

Only close the requesting session's verified Herdr pane. The inherited pane identifier and reported working directory must be checked before closure; do not close another agent's pane based on a stale environment value.
