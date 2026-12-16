---
Status: active
Owner: local-user
Created: 2026-10-17
Last verified: 2026-12-15
Kind: research
Level: I1
---

# Agent Practice Docs session delivery and remaining work

Installed-module comparisons and trials here belong to the October session. For later release receipts and known deployment gaps, see [current state](../context/current-state.md).

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Read when:** assessing what the long roadmap session shipped and what remains unfinished.
- **Search terms:** 0.11.1, memory, CPU, GPU, Codex marketplace, rollout, unfinished cleanup
- **Relates to:** [roadmap completion plan](../plans/2026-10-16-roadmap-completion.md)

## Goal

Agent Practice Docs 0.11.1 shipped, but the original repository, documentation, Obsidian and rollout cleanup remains unfinished. This report records the delivered work and the remaining obligations. The user paused implementation and requested this report, a handoff, and pane closure.

## Method

This report consolidates session results, published source, release artifacts and local acceptance receipts. It distinguishes source tests, prepared runtime checks and actual activation. It does not claim that every older session or fleet profile loaded the new release.

## Evidence

### Released source and memory features

Published master and tag v0.11.1 point to `e1d95022e779c718551f115bba47df44ecb8a573`. The preceding source fix is `b14b4cb99ac7403efd92c940c5fad4583a6fb972`. The [GitHub release](https://github.com/sengine-team/agent-practice-docs/releases/tag/v0.11.1) includes a wheel and source archive. No PyPI publication is claimed.

The release adds scoped private Markdown memory. Explicit read-only Claude and Codex adapters support profile and repository isolation. Seven CLI/MCP operations cover status, reindex, search, show, bounded cited wakeup, and promotion plan/apply. Promotion uses hash-bound plans, receipts, replay and recovery after failed publication. Evidence-free research/spec drafts are allowed; active promotion still requires evidence and approval.

Follow-up fixes prevent YAML diagnostics from echoing private source text. Missing or incomplete memory tables now report degraded availability. Healthy empty indexes remain available without loading a model. Fully evidence-backed promotion rendering remains byte-compatible with the earlier renderer. MCP response handling and off-repository memory operations also received fixes.

### Verification and its limits

The final source gate passed 1,529 tests with three opt-in skips. Scoped checks, lint, format, typing, plugin validation and independent source review passed. Master CI run 38991396736 and tag CI run 38991401261 passed. The optional Codex validator was absent and skipped.

Fresh prepared native and container clients passed synthetic memory acceptance. Checks covered missing, empty and incomplete indexes; private diagnostic suppression; source immutability; vector reuse; hybrid retrieval; six promotion apply/replay cases; and rejected unsupported active promotion. These used invented notes, not personal memory. Receipts live under `.agentic-docs/release-0.11.1/`, especially `prepared-memory-acceptance.json`.

The wheel SHA256 is `5896e201614e8cc1ae04a5ec1da860beaa1b5a595ab1ac8a2ce37ae734d3b117`. The source archive SHA256 is `6be0cb06aa57b1878284dd85b2f96dfe1353a9be8d330e0a1b9e8bb0dd0215b4`. Prepared native and container clients matched all 56 packaged modules and contained neither Torch nor Sentence Transformers.

### Actual runtime activation

The maintained native updater activated `/home/local-user/.local/share/agentic-docs-host/0.11.1-a066a5efbe84`. Claude registration now selects 0.11.1. A fresh installed Claude manifest exposed 35 MCP tools and returned the solar fixture first through hybrid search. All 34 older Claude cached asset files were preserved byte-for-byte. Busy older processes were left running.

The shared CPU owner was activated and became healthy with loaded package 0.11.1. It uses BAAI/bge-m3, revision `5617a9f61b028005a4858fdac845db406aefb181`, 1,024 dimensions and protocol 4. It requests no GPU. The global container selector now points at the prepared 0.11.1 client image. A fresh global container acceptance check after owner restart remains outstanding.

The CPU image is `sha256:109001081d25ba2202484acd1283cd6b6b54feecc6c8415cd6af7afc3fbf3a27`. The client image is `sha256:96ff908119f335f40ba85e1bf0103caebbb44775b65fe1512fbecbb37ec341c9`. Rollback assets remain in `/mnt/tools/agentic-docs-cpu/rollback-0.11.1-sgijmk00`. Native transaction records remain in `/home/local-user/.local/state/agentic-docs-host/updates/transaction.VmwzH5`. Other running containers were preserved.

### Codex registration stopped before replacement

Codex still selects 0.11.0. The 0.11.1 marketplace was prepared, but adding it failed because `agentic-docs-local` already points at another source. The CLI required removing that marketplace before adding the replacement. Plugin installation never ran after that failure.

Backups are in `.agentic-docs/release-0.11.1/codex-before-update/`. Before another attempt, compare the current configuration and old cache hashes against that backup. Replace the marketplace through a guarded transaction with rollback. Preserve unrelated settings, enabled state and all old cache assets. Do not remove the plugin itself to refresh it.

### Deployment source and preserved user work

Shared-devtools published pin commit `bf19391`. Its primary checkout fast-forwarded to merge `c790f786e9263ed7ff62e67f9b8587f3a05a2eaa`, preserving nine unpublished local commits and all 25 unrelated dirty files with their staging state. That local merge was not pushed. Native and fleet dry runs passed without pin or registry overrides.

The product roadmap worktree remains at feature commit `7df839f`, behind the release version bump. The clean release worktree holds e1d9502. These worktrees and rollback assets have not been reaped.

### CPU and GPU model trials

CPU and temporary GPU trials ran. The retained production decision is BGE on CPU with no default reranker. The evaluation used 40 queries, 37 documents, 64 provisional positive judgments and 508 vectors. These judgments limit the strength of quality conclusions.

Qwen reranking averaged 645,627.802 milliseconds per query on CPU and 3,358.006 on CUDA. Its nDCG values were 0.416960 and 0.422771 respectively. The original windowed BGE CUDA reranker averaged 9,885.963 milliseconds, with nDCG 0.453894. These results did not justify changing the default.

Gemma BF16 dense retrieval scored 0.428777 without reranking and 0.429863 with it. The 16 source files were byte-verified; four calibration examples passed with maximum difference 0.000651624. The Q8 trial failed its 0.001 threshold with difference 0.001775744. A Torch-free Qwen CPU daemon passed a single-pair probe. The BGE CPU daemon conversion probe failed at 0.0274 against 0.001. These bounded probes do not establish full corpus quality, memory or startup acceptance.

Fourteen fleet profiles passed controlled 0.11.0 acceptance. This is not evidence that all profiles now run 0.11.1. Household checks covered copied governance documents only, not private financial records or a full-root performance diagnosis.

## Conclusions

The session delivered a released memory feature set, MCP fixes and a working native/Claude/shared CPU deployment. It did not finish the original cleanup request. Implementation, benchmarking and repeated verification expanded the session without closing the initial backlog efficiently.

The most immediate gap is Codex marketplace replacement. The next gap is fresh global container verification and document-cache comparison after the CPU owner restart. Documentation and Obsidian still contain earlier checkpoints and need reconciliation before the roadmap can be called complete.

## Next steps

1. Resume only when the user requests it. Read the scoped handoff and inspect changes since its base commit.
2. Verify Codex backups, replace its marketplace safely, preserve old assets, and test the installed manifest in a fresh process.
3. Verify the actual global container wrapper against the existing two-document fixture. Compare vectors, chunk IDs, sequence, model identity and source hashes with `document-cache-before-owner.json`.
4. Audit the numbered roadmap requirements. Separate completed 0.11.0 fleet evidence from pending 0.11.1 checks. Decide what further fleet acceptance the existing scope actually requires.
5. Close the Torch-free corpus, memory, startup and installation criteria audit without rerunning the nine-hour CPU benchmark. Hugging Face access is approved, but local authentication remains unresolved. Never put credentials in chat or committed docs.
6. Resolve the bounded household opener/performance questions and remaining Series/tray/source follow-ups. Do not expand into private household records or broad lifecycle hook changes.
7. Reconcile architecture, current-state, intent, decisions, resolved issue/spec/plan records and old handoff obligations. Use lifecycle tools and link-impact checks. Seven inherited stale warnings remained at the last full governance checkpoint.
8. Update the Obsidian project note through the installed vault CLI. Its last recorded commit was `1e000966b7289f4dcecaa8e733d4c145fb88e9bc`; 0.11.1 facts are not yet reflected there.
9. Run the guarded git-cleanup workflow. Preserve user edits, active worktrees, unreaped release evidence, older session assets and rollback material. Empty GitHub issue/PR lists do not close in-repository requests.

## What this does NOT establish

- Full roadmap completion or completion of the original cleanup request.
- A refreshed Codex registration, every fleet profile on 0.11.1, or refreshed busy session tool catalogs.
- Post-restart global container cache persistence, reboot survival, or full normal devcontainer startup.
- Full Torch-free model acceptance, resolved Hugging Face login, or a new general CPU/GPU benchmark runner.
- Final documentation retirement, current-state reconciliation, Obsidian reconciliation or branch/worktree cleanup.
