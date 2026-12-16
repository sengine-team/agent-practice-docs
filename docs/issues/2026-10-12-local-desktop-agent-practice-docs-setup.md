---
Status: active
Owner: machine owner
Created: 2026-10-12
Last verified: 2026-12-15
Kind: issue
Level: I1
---

# Complete agent-practice-docs skill installation and investigate household search latency

The host inventory and latency evidence below are from October. Use the [current setup instructions](../user-manual.md#install) for a new install and the [current state](../context/current-state.md) for later rollout records. Household latency still needs its own measurement.

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Resolution:** Open
- **Severity:** Medium — household search latency and remaining consumer checks unverified
- **Affected version:** deployed 0.10.1; source metadata also declares 0.10.1, with unreleased changes
- **Read when:** completing agent-practice-docs setup on local-desktop or planning household record separation
- **Search terms:** local-desktop, context-curator, CPU daemon, container wrapper, household, cross-repository links
- **Relates to:** [Context curation](../process/context-curation.md)

## Summary

This issue records one machine’s October 2026 deployment. For current installation instructions, see the [user manual](../user-manual.md).

The Agent Practice Docs project’s installed CLI and shared CPU embedding owner work with a synthetic fixture. Fresh Codex and Claude sessions discovered context-curator and used plugin-provided hybrid retrieval. Claude's duplicate standalone registration was removed after the verified plugin-only test. Household's reported dangling link points to an existing sibling document. Installed agent-practice-docs clamps its target to the household repository. Household ranked-search latency remains unexplained.

The owner subsequently approved plugin installation and the CPU socket cutover. The CPU owner and host wrapper now use `shared-cpu`. Existing source edits remain intact. Household documents, records, vault notes and other services were untouched. The October 16 roadmap authorizes bounded governance-document inspection; household records remain untouched.

## Impact

Household separation planning can proceed independently. Semantic retrieval is useful but is not a prerequisite for inventorying code path consumers or designing separate record roots. Use bounded governance-document searches while ranked retrieval remains uncertain.

The curator is discoverable in fresh Codex and Claude sessions. The Claude test verified its catalog entry, not execution of the workflow. Record movement still needs its own custody, backup, configuration, testing, and owner approvals. Keep household documentation at its current paths during the first split.

## Environment / versions

This table preserves the October 12 inventory. The executable row includes the
October 16 follow-up; other version and checkout claims are historical.

| Part | Canonical home and observed state |
| --- | --- |
| Product source | `/mnt/work/projects/agentic-docs`; `src/agentic_docs`, `skills`, templates and plugin builder. HEAD `226e53b`; metadata declares 0.10.0. This dirty checkout is not the deployed runtime. |
| Released source | Local branch `release/cpu-shared-index-0.10.1` contains commit `15f7b28040f5425d1bc3b20cab3daad419d812b0`. Shared-devtools pins and deployment metadata name it. Remote publication was not checked. |
| Deployment source | `/mnt/work/projects/shared-devtools/services/agentic-docs-cpu/`; Dockerfile, Compose, build script, wrapper sources, constraints and release metadata. Fleet pins live in `shell/agentic-docs/agentic-docs-pins.sh`. |
| Installed deployment | `/mnt/tools/agentic-docs-cpu/`; copied build context, wheels, `.env` version 0.10.1 and diagnostic artifacts. `/mnt/work/tools` is a symlink to `/mnt/tools`. Saved release/consumer source directories are build artifacts, not replacements for project source. |
| Installed executables | On October 12, `/home/local-user/.local/bin/agentic-docs` and `agentic-docs-mcp` forwarded to `agentic-docs-container`, whose wrapper matched the shared-devtools source byte for byte. On October 16, both entry points forward to `agentic-docs-host`; its installed wrapper uses bubblewrap. The older Docker wrapper remains available. |
| Runtime | Docker images `agentic-docs-client:0.10.1` and `agentic-docs-cpu:0.10.1`; interpreter/package under `/opt/agentic-docs` in images. Compose owns `agentic-docs-embeddings-cpu`. |
| MCP registration | Installed plugin manifests invoke `/home/local-user/.local/bin/agentic-docs-mcp`. Codex standalone registration was removed after fresh verification. Claude user standalone registration in `~/.claude.json` was restored after expired login blocked fresh verification. |
| Plugin source | Product `.codex-plugin/plugin.json`, `.claude-plugin/plugin.json`, `skills/context-curator/SKILL.md` and `docs/process/context-curation.md`. Root manifest uses semantic uvx at v0.10.0; do not register it blindly on this shared CPU machine. |
| Plugin artifacts | Product `dist/claude-*` and `dist/codex-*` are generated packages. Host plugin caches under `~/.codex/plugins/cache` and `~/.claude/plugins/cache` are installed copies. The prepared agent-practice-docs plugin is now installed in both host caches. Before installation, no agent-practice-docs/context-curator skill was found there or in inspected host skill directories. |
| Repo configuration | Each repo's `agentic-docs.toml`, AGENT-PRACTICE-DOCS.md and authored context docs govern discovery and lifecycle. They are source configuration, not generated indexes. |
| Generated repo state | Each repo's `.agentic-docs/index.db`, session/baseline metadata and build-lock files. Household has `index.db.build-lock.sqlite` and its journal. Never delete the persistent lock while clients run. |
| Shared semantic state | Docker volume `shared-ai-cache`: `/cache/shared-ai/agentic-docs-models` and `/cache/shared-ai/embed-daemon` inside containers. Volume inspection reports host backing path `/mnt/nocow/docker/volumes/shared-ai-cache/_data`; that backing directory was not traversed. |

## Evidence

### The client is deliberately separate from the embedding owner

At initial inspection, the installed wrapper used network none, UID 1000, a writable project bind and a read-only shared cache bind. It selected CPU, daemon mode, connect-only, socket ID `shared-gpu`, a ten-second connection wait and document batch size four. Network isolation does not prevent Unix-socket access through the mounted volume. Connect-only forbids starting a private model owner.

The running owner reports healthy. Reading its existing status snapshot through `docker exec` reported protocol 4, state ready, resident true, device cpu and model revision `5617a9f61b028005a4858fdac845db406aefb181`. This establishes owner readiness at inspection time, not successful household retrieval. No warm, search, restart or model download ran during the initial inventory.

The deployment Dockerfile gives the owner the semantic extra with CPU PyTorch. The client installs the base package without that extra. The base includes sqlite-vec; the owner supplies embeddings. Missing torch in the client is expected.

### The paper-reader target has not disappeared

The link at household `docs/superpowers/specs/2026-09-08-filing-the-onedrive-paperwork-design.md:81` is:

```text
../../../../paper-reader/docs/superpowers/specs/2026-09-08-paper-reader-design.md
```

It correctly reaches `/mnt/work/projects/paper-reader/docs/superpowers/specs/2026-09-08-paper-reader-design.md`. The file exists and is tracked in paper-reader. Its last path commit is `6495a4a`. No record content was opened.

Both checkout and deployed wheel `agent-practice-docs/indexer.py::_norm_join` clamp parent traversal at the repository root. The checker therefore looks for household `paper-reader/docs/...`, rather than the sibling target. A different count of `../` or an absolute filesystem path will not solve that resolver policy.

Keep the valid link for now. The correct repair is explicit support for verified cross-repository document references, or an owner-approved external-reference representation that preserves navigation. Do not fabricate a local document, copy the design, or claim that the target moved. No link rewrite is prepared because no better supported representation was verified.

### Initial inventory found authoritative context-curator source without installation

The skill exists with name `context-curator` in this product checkout. The process document identifies the same source. Household's `agent-practice-docs:context-curator` instruction names this plugin skill; it is not evidence of a renamed or obsolete workflow.

The Codex configuration registers the MCP executable separately from its agent-plugins marketplace. A working MCP registration does not install workflow skills. No agent-practice-docs entry was found in inspected Claude installed-plugin metadata. Other hosts and container skill inventories remain unverified.

The product builder/installer should generate and install the complete agent-practice-docs plugin with a machine-compatible MCP binding. Source belongs in this repository; generated packages belong in `dist`; host copies belong in the host-managed plugin cache. Do not hand-author a replacement in `~/.agents/skills` or edit an installed cache as its source.

### Documentation commands work without proving semantic search

The household setup inventory reports reindex success with 165 nodes and 4,234 edges. It reports one dangling error, eleven orphan advisories and 153 stale warnings after its new plan. Those are inherited inventory results; household checks were not rerun here to avoid scanning sensitive records.

This session's product `agent-practice-docs writing standard --scope doc --format json` succeeded. Product `agent-practice-docs check --strict --summary` exited zero with 33 stale warnings before this report. The check path uses lexical indexing; success does not establish semantic retrieval health.

### Authorized synthetic retrieval and plugin preparation passed

The owner then approved preparation and a bounded synthetic test. A two-document fixture lives under `.agentic-docs/setup-2026-10-12/fixture`. Its documents contain only invented solar-charging and bread-baking text. It has its own Git index, with no commits. Fixture reindex found two nodes and four edges; strict checking reported zero issues.

Two ranked requests ran through the installed `agentic-docs-container` wrapper. Each used an in-container 45-second timeout with a five-second termination grace. The first completed in 1.238 seconds; the repeat completed in 0.904 seconds. Both exited zero, reported backend `hybrid` with no degraded reason, and ranked `docs/solar.md` first. This proves the small synthetic path works. It does not measure household indexing or explain its reported stall.

The release source was extracted from local commit `15f7b28040f5425d1bc3b20cab3daad419d812b0` into `.agentic-docs/setup-2026-10-12/release-source`. Its unchanged builder generated Codex and Claude packages under `dist/local-desktop-0.10.1/`, using local mode with an explicit host wrapper directory. The package version is `0.10.1+local.local-desktop-20261012`. Local mode here selects the manifest binding; it does not install an editable runtime.

Both manifests launch `/home/local-user/.local/bin/agentic-docs-mcp` with no arguments or environment overrides. The wrapper supplies the existing CPU/connect-only settings. Both manifests set startup and tool timeouts to 600 seconds. All packaged skills match the release source byte for byte. Context-curator's SHA-256 is `e1095080a76fe09c27dfc621ef9e27a09be4923e2449ca8ee02333e69eb83646` in both packages and the release source.

Claude's local validator accepted the Claude marketplace and both plugin component directories. The release's existing MCP smoke harness launched the prepared Codex manifest against the fixture. It passed initialization, expected-tool discovery, ranked retrieval and hybrid status assertions, without allowing lexical fallback. Each MCP operation had a 15-second budget and the harness had a 55-second outer limit.

The packaged completion hook created a fixture baseline and allowed its clean documentation. A deliberately missing synthetic link then made the hook exit two with a new-dangling-reference message. The invented link was removed, and the fixture was checked again. These tests changed only the synthetic fixture and its generated state, and used the existing model owner.

Raw search envelopes, timings, MCP output, hook output, manifest hashes and installer dry-run output are saved under `.agentic-docs/setup-2026-10-12/evidence/`. The dry-run performed no installation. No dependencies, models or browsers were downloaded.

### Installation procedure and rollback boundary

Use the prepared local packages rather than rerunning the stock installer. Its dry-run removes prior agent-practice-docs plugins and marketplaces before adding the new ones. It also builds through `uv run`. Neither step is necessary for these prepared packages.

After owner approval, add each prepared marketplace and plugin. Verify installation and enabled state, then save the current standalone entry before testing the plugin alone. Temporarily remove the standalone entry and immediately open a fresh verification session. This prevents an existing standalone server from masking a failed plugin registration. Keep the entry removed only if the fresh session discovers the plugin's MCP tools and passes synthetic retrieval. Restore it immediately if verification fails or the session cannot be opened. Claude has a user-level standalone registration; no project-level agent-practice-docs entries were found in its inspected user configuration.

```bash
codex plugin marketplace add /mnt/work/projects/agentic-docs/dist/local-desktop-0.10.1/codex-local
codex plugin add agentic-docs@agentic-docs-local
codex plugin list
# Temporary removal for immediate fresh-session verification:
codex mcp remove agentic-docs

claude plugin marketplace add /mnt/work/projects/agentic-docs/dist/local-desktop-0.10.1/claude-local --scope user
claude plugin install --scope user agentic-docs@agentic-docs-local
claude plugin list
# Temporary removal for immediate fresh-session verification:
claude mcp remove --scope user agentic-docs
```

Recheck the live registrations before execution. Preserve any intervening changes. The planned mutations affect host plugin configuration and caches, plus only the standalone agent-practice-docs entries. Plugin installation itself needs no container rebuild, daemon restart, Python package installation or household index rebuild. The separately approved socket cutover is recorded below. Fresh sessions must verify skill discovery and the plugin-provided MCP tools; this current session cannot prove that discovery in advance.

Targeted pre-install agent-practice-docs registration snapshots are saved in the evidence directory. Refresh them before the temporary removal. If fresh-session verification fails, restore the standalone entry immediately and stop that host's installation phase. Complete verification or restoration for one host before removing the other host's standalone entry. Rollback removes only newly installed agent-practice-docs plugins and marketplace entries, then restores the matching standalone entry using the saved command, arguments and scope. Do not restore entire agent configuration files over concurrent changes. Retain the prepared marketplace directories while they remain registered.

### Approved installation and shared-cpu cutover completed

Both prepared plugins are installed and enabled. Codex cache lives at `/home/local-user/.codex/plugins/cache/agentic-docs-local/agentic-docs/0.10.1+local.local-desktop-20261012`. Claude cache lives at `/home/local-user/.claude/plugins/cache/agentic-docs-local/agentic-docs/0.10.1-local.local-desktop-20261012`. Claude offline inspection lists nine skills, two hooks and one MCP server.

A fresh Codex session discovered `agentic-docs:context-curator` from that cache and used the plugin MCP search tool. The synthetic result used backend `hybrid`, had no degraded reason, and ranked `docs/solar.md` first. Codex's standalone agent-practice-docs entry remains removed. Only the two verified agent-practice-docs completion hooks were individually trusted. A fresh Claude session reported an expired login before verification. Its standalone user registration was restored immediately. At that checkpoint, plugin and standalone registration coexisted pending verification. Authentication was not changed.

The owner explicitly approved the socket cutover. The installed Compose file at `/mnt/tools/agentic-docs-cpu/compose.yaml` and host wrapper now select `shared-cpu` by default. Only `agentic-docs-embeddings-cpu` was recreated, with its existing 0.10.1 image, CPU limits and cached model. Offline model settings prevent downloads. The owner is healthy, has no GPU device requests and reports the same model revision `5617a9f61b028005a4858fdac845db406aefb181`. A bounded synthetic CLI request and the installed Codex manifest's MCP smoke test both passed hybrid retrieval after cutover. Refresh existing agent-practice-docs sessions to launch clients with the new endpoint.

Deployment source remains `/mnt/work/projects/shared-devtools/services/agent-practice-docs-cpu`. Its wrapper accepts `AGENT_PRACTICE_DOCS_DEVICE=cpu` by default or `AGENT_PRACTICE_DOCS_DEVICE=gpu` for the `shared-gpu` endpoint. The new `compose.gpu.yaml` is an optional owner override that requires a locally built CUDA-capable image. GPU images were not built and GPU services were not started. Mock routing tests and CPU/GPU Compose rendering passed; actual GPU retrieval remains unverified. Selecting GPU in the wrapper alone does not create an owner. Keep CPU active until a separate GPU deployment is authorized and tested.

Source changes are preserved alongside the pre-existing shared-devtools edits. Runtime backups, routing tests and post-cutover retrieval evidence live under `.agent-practice-docs/setup-2026-10-12/evidence/`. This cutover did not rebuild indexes, move records or change Obsidian integrations.

### Fresh-session host verification on 2026-10-16

The plugin MCP check and ranked search work in the October 16 session. Status
reports hybrid retrieval on CPU, 477 stored vectors, the existing bge-m3 model
revision and no semantic error. An independent MCP launch through the installed
Codex manifest passed tool discovery, expected-document retrieval and hybrid
status assertions. The runtime uses the installed `agentic-docs-host` bubblewrap
launcher. No model, package or service restart was needed for this verification.

The October 15 Transport closed error was not reproduced. This does not identify
its original cause or verify Claude authentication, household search latency,
sibling-link policy, reboot readiness or backup behavior. The installed 0.10.1
runtime still uses the older nullable-reason search envelope; source integration
of an explicit degradation boolean is a separate change.

### Shared-cache prune and installed MCP restart on 2026-10-16

Normal offline `uv cache prune` completed successfully and removed 2,448,485 files, reported as 111.9 GiB. The [verification receipt](../research/data/2026-10-16-host-cache-prune-mcp-restart.json) records the command, installed contract and restart assertions. No force option was used. Before pruning, no uv cache lock was held, no running container mounted the shared uv cache, and host configuration used clone mode. A separate exclusive nonblocking cache-lock probe acquired and released the lock.

The cleanup-worker check found no installed `uv-cache-cleanup.service` in either the user or system service manager. The machine-configuration source retains old service and timer templates; the service references a missing legacy helper. This verification used a manual prune and did not install or start a scheduled cleanup worker.

A fresh process launched from the installed Claude plugin's MCP manifest returned the invented `docs/hybrid-proof.md` document through hybrid retrieval. Its search envelope reported a null degraded reason. Status confirmed hybrid retrieval with embeddings available. The process listed 28 tools. This proved an installed MCP restart after pruning. Fresh Claude model-session discovery and retrieval were still unverified at that checkpoint. The later plugin-only test below supplies that evidence.

Two earlier checks exposed fixture and validator limitations. The current source validator required the newer degradation boolean, which installed 0.10.1 does not provide. The original handoff fixture had zero vector chunks and returned labelled lexical fallback.

Adding a longer invented process document and reindexing the fixture produced the successful hybrid proof. The installed runtime and shared embedding owner were not replaced or restarted.

A Qwen CPU corpus trial ran concurrently, so its timing observations include background cache maintenance.

Claude authentication now reports logged in. The installed Claude and Codex plugin manifests match their immutable artifacts and select the current host launcher. These configuration checks do not prove fresh Claude skill discovery.

The bounded household probe used only `AGENTIC-DOCS.md` and `FILING.md` in a scratch lexical index. Its original index hash remained unchanged. Full-root MCP latency and household vector completeness remain unverified.

### Installed source and launcher fingerprints on 2026-10-16

The installed native host client and CPU owner container match the pinned 0.10.1
wheel. All 44 Python files match in each environment, with no missing, extra or
changed files. The wheel's SHA-256 matches the maintained fleet pin. The running
container's revision label matches commit `15f7b28040f5425d1bc3b20cab3daad419d812b0`.
These checks compare installed files and container metadata; they do not attest
to Python bytecode already held in memory.

The three installed native launchers also match their maintained source byte for
byte: `agentic-docs`, `agentic-docs-mcp` and `agentic-docs-host`. The current host runtime is
`/home/local-user/.local/share/agentic-docs-host/0.10.1-130b3f0ee83e`. The CPU container is
`agentic-docs-embeddings-cpu`, running image `agentic-docs-cpu:0.10.1` with socket ID
`shared-cpu`. Its only mounted destination is `/cache/shared-ai`; no package-module
mount overrides were present.

The native installer's simulated mid-activation failure test passed. It restored
every wrapper and the runtime link in its temporary fixture. This was a rollback
regression test, not a live activation. This audit changed no package, wrapper, service or shared-devtools source.

The legacy `host-update-agentic-docs.sh` still hard-requires `agentic-docs-host-bridge`,
which is absent on this host. Matching native launchers do not repair that separate
update workflow or close the original bridge issue. The maintained shared-devtools
checkout has unrelated changes; they were inspected read-only and preserved.
Other consumer checks and the new source release remain open.

Evidence: [launcher and pin comparison](../research/data/2026-10-16-host-launcher-source-comparison.json)
and [installed wheel fingerprints](../research/data/2026-10-16-installed-source-wheel-fingerprints.json).

### Claude plugin-only verification on 2026-10-16

A fresh Claude Code 2.1.301 process loaded the actual installed
`agentic-docs@agentic-docs-local` registration. Its catalog listed all nine workflow
skills, including `agentic-docs:context-curator`, and 28 plugin MCP tools. ToolSearch
discovered the plugin search tool. It returned the invented
`docs/hybrid-proof.md` fixture through `hybrid` retrieval with a null degraded
reason. The [verification receipt](../research/data/2026-10-16-claude-plugin-only-verification.json)
records the raw tool result separately from the model's summary.

The duplicate user-level standalone entry was absent during the test. It was
restored immediately afterward. The parent then validated the raw tool response,
and the entry was removed. The installed plugin remains enabled. Unrelated user
MCP entries were preserved. No authentication settings, package, wrapper, or
service changed.

An earlier negative control used strict MCP configuration, which also hid the
plugin server. It still exposed the nine skills and reported no retrieval
success. The successful test used the installed user registration without an
explicit plugin-directory override.

Other local plugins and hooks were disabled for this process only. Account
connector servers appeared during initialization, but none was called. Shell and
file tools were unavailable. No workflow skill was invoked. This verifies skill
discovery and invented-fixture retrieval, not curator execution, all-plugin
coexistence, hook behavior, household latency, or the new source rollout.

## Root-cause hypotheses

1. The initially absent workflow plugin explained missing context-curator despite a working MCP executable. Installing its authoritative package repaired discovery in both fresh Codex and Claude sessions; the verified plugin-only paths also retrieve through the shared CPU owner.
2. Repository-bounded link normalization explains the household dangling warning despite an existing target. This is a resolver-policy mismatch, not evidence of missing paperwork.
3. CPU cold indexing or serialized build contention may explain ranked-search latency. The deployment runbook documents slow initial indexing and cross-process build serialization. Neither hypothesis was measured against the stalled household request. A healthy owner snapshot does not rule out client/index contention.

## Defects to fix

1. Claude fresh-session discovery and retrieval are verified, and its duplicate standalone entry is removed. Preserve the installed plugin registration and verification receipt.
2. Deploy the accepted cross-repository reference behavior and verify actual client navigation before changing the household link.
3. Diagnose the specific stalled ranked request before changing packages or service settings.

The initial inventory below records the state before the authorized cutover. Old-machine assumptions also need selective correction. The active deployment is now `/mnt/tools`, projects are under `/mnt/work/projects`, and `shared-gpu` is only a compatibility socket ID. Compose labels still record `/mnt/workspace/tools/agent-practice-docs-cpu`. Product context describes earlier GPU and 0.9.x/0.10.0 rollout states; deployment metadata now records 0.10.1. Do not bulk-replace historical paths or mark historical release claims current.

## Next steps

1. Preparation and bounded synthetic retrieval are complete under owner approval. Preserve all dirty source files; the prepared packages use verified release source.
2. Codex and Claude installation and plugin-only discovery/retrieval are complete. An expired login initially blocked Claude verification, so its standalone registration was restored at that time. The October 16 positive test now supports removing that duplicate entry.
3. Context-curator appears in both fresh host catalogs. Its execution remains a separate workflow. Run it only against session-owned documentation. Do not sweep household records or classify 153 stale documents during machine setup.
4. The synthetic CLI and MCP tests passed. The October 16 roadmap authorizes bounded governance-document diagnosis in household. Define its discovery scope before starting. Stop on unexpected record discovery. Do not delete lock files or restart a healthy owner to bypass contention.
5. The cross-repository-link decision and sibling-fixture parser fix are accepted in source. Install the new release. Verify that the consuming client opens the target and strict checking treats the reference correctly. Keep the existing household link until a verified replacement is agreed.
6. Continue household separation design independently: inventory path consumers, preserve docs, define explicit record roots and test missing-root refusal. Record custody and backup verification remain prerequisites to movement.
7. After an approved repair, verify plugin discovery, MCP startup, lexical integrity and ranked retrieval separately. Reindex changed documentation and report inherited warnings without hiding them. Rollback restores only newly changed plugin/config files; preserve records, generated vectors and pre-existing edits.

## What is NOT broken

The existing sibling paper-reader document, installed CLI wrapper and CPU model owner are present. Household lexical commands work according to its inventory. This investigation gives no reason to reinstall dependencies or download a model.

Obsidian remains separate: source `/mnt/work/projects/obsidian-integration`, vault `/home/local-user/obsidian/vault`, installed runtime `/home/local-user/obsidian/state/runtime/current`. The household inventory names its curated Reference source paths under household `docs/home/`. Preserve those paths. Vault notes, timers, services and running integrations were untouched and were not independently revalidated here.

## Resolution

Open. Plugin installation, the CPU cutover, manual shared-cache pruning, the post-prune installed MCP restart proof, and fresh Claude plugin-only skill discovery/retrieval are complete. Claude's duplicate standalone entry is removed. The [sibling-link policy](../decisions/2026-10-16-external-repository-links.md) is accepted in source. Installed parser support and actual opener verification remain pending. Household full-root ranked-request latency, remote release availability, Grok/container registrations, reboot readiness, model cache completeness, household vector completeness, and backup behavior remain unverified. The test used invented data and exposed no credential contents or remote backup data.

The original inventory limited curation to this report and its issue-navigation link. This update records the separately authorized October 16 roadmap verification. The issue remains active; it does not establish fleet completion or classify unrelated stale documents.
