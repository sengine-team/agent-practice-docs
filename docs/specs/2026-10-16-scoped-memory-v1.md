---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: N/A
Disposition: Reviewed V1 build accepted; implementation and consumer acceptance remain required.
---

# Scoped read-only memory and evidence-backed promotion

Scoped indexing, recall and evidence-backed promotion are implemented in source. Use the [scoped memory walkthrough](../features/scoped-memory.md) for current commands. The [intent map](../context/intent-map.md) tracks installed-consumer acceptance.

## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Audience:** reference
- **Read when:** implementing scoped memory recall or promotion into governed documents.
- **Search terms:** memory V1, profile, repo identity, Claude Markdown, Codex Markdown, wakeup, evidence, promotion.
- **Relates to:** [memory research](../research/2026-06-25-agent-memory-systems-and-agent-practice-docs-extension.md), [remaining roadmap](../plans/2026-10-16-roadmap-completion.md).
- **Evidence:** `src/agent_practice_docs/index/store/chunk.py`, `src/agent_practice_docs/semantic/embedding/embed.py`, `src/agent_practice_docs/semantic/daemon.py`, `src/agent_practice_docs/index/store/backend.py`, `src/agent_practice_docs/index/store/hybrid.py`, `src/agent_practice_docs/workflows/retire/service.py`.

## Problem

Agent Practice Docs cannot yet retrieve existing agent memory through a bounded, cited interface. Mixing raw memory with governed documents would let unverified recollections appear as current architecture or instructions. The research leaves profile identity, repo identity, import formats and promotion evidence unresolved.

This design resolves those questions for implementation review. It does not authorize automatic capture or make imported memory authoritative.

## Goals

1. Index explicitly configured Claude and Codex Markdown sources without changing their files.
2. Provide matching CLI and MCP status, reindex, search, show and wakeup operations.
3. Restrict every lookup to an explicit profile and selected user/repo namespaces before ranking.
4. Reuse document chunking, lexical scoring, vectors and the shared embedding client while keeping memory tables separate.
5. Promote selected memory through a reviewable plan with source and evidence fingerprints, safe destinations, strict checks and rollback.

## Non-goals

- Automatic conversation capture, transcript ingestion, source rewriting or hidden memory writes.
- A second graph engine, automatic policy extraction, instruction injection or automatic session hooks.
- Team authorization, remote memory servers, synchronization or mounting private stores into containers.
- Git-history retrieval. Its ref scope, deleted-content privacy and cost decisions remain a separate roadmap item.
- Editing or overwriting an existing governed document during promotion. V1 creates new documents only.

## Design

### Explicit profiles and configured sources

The caller selects a profile through a CLI/MCP argument or `AGENT_PRACTICE_DOCS_MEMORY_PROFILE`. An explicit argument wins. Missing selection fails with configuration guidance; the operating-system username is never an implicit profile. Profile names use lowercase letters, digits and hyphens, with a maximum of 64 characters. Reject separators, dot segments and empty names.

Load profiles from a private configuration file under the user's configuration directory. `AGENT_PRACTICE_DOCS_MEMORY_CONFIG` can select another file. Each profile declares source records with a unique source ID, `source_kind` (`claude-markdown`, `codex-markdown` or `markdown`), `scope` (`user` or `repo`), an absolute source root and, for repo sources, an exact repo ID. Configuration does not search home directories or infer agent-private locations.

The default file is `$XDG_CONFIG_HOME/agent-practice-docs/memory.toml`, falling back to the platform user-config directory when that variable is absent. A command-level `--memory-config` overrides `AGENT_PRACTICE_DOCS_MEMORY_CONFIG`, which overrides the default. Load exactly one file; never merge profiles across files.

Its TOML schema has `schema_version = 1`, optional absolute `state_root`, and `[profiles.<name>]` tables containing `sources` arrays. Each source has exactly `id`, `source_kind`, `scope`, `root` and optional `repo_id`; `repo_id` is required only for repo scope. IDs follow the profile-name grammar. Reject duplicate IDs, unknown fields, relative paths and unsupported schema versions.

Both default and override files must be regular, non-symlink files owned by the effective user, with mode `0600` and no hard-link aliases. Their ancestor directories must not be writable by another user; validate each component without following symlinks. An override does not weaken these rules.

Repo configuration remains the existing `agent-practice-docs.toml`: its optional `[memory]` table accepts only nonempty `repo_id` and `project_marker` strings, each at most 256 characters without control characters. It cannot select a profile, add a source root or override private state storage. Read it through the existing repo-resolution boundary, reject a symlinked config file, and fingerprint its bytes in every promotion plan. Profile selection is argument, then environment, then a missing-profile error; no config file supplies a default profile.

The source adapters accept UTF-8 Markdown with optional YAML frontmatter. Preserve the complete original body. Claude-specific metadata such as name, description, type and nested metadata is descriptive only. Codex Markdown is imported as an explicitly configured external source; V1 does not assume a stable generated-memory schema or read its databases. Unknown metadata is retained as data and never executed. Unsupported encodings or malformed frontmatter produce file-level diagnostics.

Only regular `.md` files under a declared source root are eligible. Do not follow directory symlinks or accept file symlinks. Resolve and validate boundaries again before reading. Detect a source changing during the read and retry once, then report it without replacing the prior entry. Do not execute links, scan linked files or import instructions merely because a memory names them.

Set a 1 MiB per-file and 100 MiB per-reindex source-byte limit. Report each excluded oversize file and stop before exceeding the aggregate limit. An incomplete source scan cannot delete previously indexed entries. A complete scan removes derived entries for files no longer present; it never removes the source files.

### Stable repository identity

An explicit `[memory].repo_id` in `agent-practice-docs.toml` overrides identity derivation. Otherwise hash the canonical origin remote plus an optional explicit project marker. Normalize equivalent SSH and HTTPS host/repository spellings, remove credentials and the terminal `.git`, and preserve repository path case. Never persist raw credential-bearing URLs.

For repositories with no origin, hash the resolved Git common-directory path. This shares identity across local worktrees but does not promise identity across container path changes. Status must label this fallback as path-dependent and explain the explicit override. Origin changes and private forks create different identities unless the owner configures a shared override. Do not merge namespaces based on matching basenames.

Repo sources must declare the resulting ID exactly. Reject a repo-scoped operation without a resolvable repo ID. Cross-repo recall requires an explicit requested repo ID; it never means every repo in a profile.

### Private storage and provenance

Store rebuildable indexes under the platform user-state directory at `agent-practice-docs/memory/<profile>/index.sqlite`, with a configurable state-root override. New directories are owner-only and include `.nobackup`; database files are owner-readable and owner-writable only. Reject unsafe profile paths, symlinked state components and unsafe existing permissions rather than silently using a shared store. Source Markdown and profile configuration remain backed-up inputs.

Use separate `memory_entries`, `memory_fts`, `memory_chunk_meta`, `memory_chunks_vec`, `memory_vec_meta` and `memory_promotions` tables. Existing document tables and graph nodes are unchanged. Share helper implementations for chunking, FTS scoring, vector operations and embedding transport; do not copy a second embedding lifecycle into memory code.

An entry ID hashes the profile, source ID and source-relative path. Reindexing changed content preserves that ID and updates its content hash. Each entry records profile, scope, repo ID when applicable, source kind/ID/path, original content, content hash, memory type, trust level `raw`, visibility `private`, observed source modification time, last-seen time and available verification/expiry metadata. Unknown timestamps stay unknown; importing a file does not verify it. Promotion records belong to the derived index and never modify imported frontmatter.

Reindex supports unchanged-content reuse. Acquire one profile-level build lock; a concurrent writer returns a bounded busy response. Readers see a committed snapshot. Stage changed lexical entries and replacement vectors before committing each successful source update. An embedding failure preserves prior vectors and reports degraded coverage. A dimension or model mismatch must not reuse incompatible vectors. Rebuilding a deleted derived index from its declared inputs must restore recall without restoring a hidden source database.

### Scope before ranking

Every operation resolves the profile and namespace selection before reading entry content. `scope=repo` is the default and selects only the current repo. `scope=user` selects that profile's user sources. `scope=all` means user plus the selected repo, never every repo. An explicit repo-ID argument selects one other repo; it does not broaden profile access.

Apply these predicates before both FTS candidate generation and vector nearest-neighbor selection. Filtering a global top-N afterward is incorrect: unrelated entries could consume every candidate slot. Use scoped vector partitions or supported constrained candidate queries. Keep the existing normalized weighted hybrid scoring; this feature does not change document ranking policy.

Use a `memory_namespaces(namespace_id INTEGER PRIMARY KEY, scope TEXT, scope_id TEXT, UNIQUE(scope, scope_id))` table within each profile database. User scope has that profile's ID; repo scope has the canonical repo ID. Entries and chunk metadata carry `namespace_id` foreign keys. The FTS table stores entry ID as an unindexed column; join to `memory_entries` and apply the selected namespace predicate in the same query before `ORDER BY bm25(...) LIMIT ...`. Bind all values, including the FTS query.

The vector table is `vec0(chunk_id INTEGER PRIMARY KEY, namespace_id INTEGER PARTITION KEY, embedding FLOAT[DIM] distance_metric=cosine)`. Run one constrained KNN query for each selected namespace, using the query below. Never issue an unconstrained KNN request for memory. `DIM` comes from the validated model identity, not a caller-supplied SQL fragment.

```sql
SELECT chunk_id, distance
FROM memory_chunks_vec
WHERE embedding MATCH :query_vector
  AND namespace_id = :namespace_id
  AND k = :candidate_count;
```

The [scope probe](../research/data/2026-10-16-memory-scope-probe.json) executed this partition constraint with installed sqlite-vec `v0.1.9` and SQLite `3.53.1`. The selected namespace's less-similar chunk was returned despite 1,000 closer chunks in another namespace. This proves the selected query shape for the installed library; the implementation must retain it as a regression test. The [upstream partition-key documentation](https://alexgarcia.xyz/sqlite-vec/features/vec0.html#partition-keys) describes the same boundary.

Accept result limits from one through 50. For each selected namespace, request `3 * limit` lexical entries and `12 * limit` vector chunks, each capped at the namespace's eligible population. Group vector chunks by entry using their best similarity. Union candidates from the selected namespaces, then normalize lexical and vector scores once over that union and apply the existing equal-weight fusion. Sort ties by entry ID and return the requested limit. `scope=all` runs these queries for exactly two namespaces: the selected user and repo scopes. Candidate limits bound work; they do not promise exhaustive ranking across every chunk of a long entry. A missing namespace contributes no candidates, not an unscoped query.

Search results cite entry ID, source ID and source-relative path, scope, repo ID when applicable, memory type, content hash, age when known, promotion state and serving health. A profile-scoped `show` resolves an ID through the same namespace predicates before returning the original body. A known ID from another namespace behaves as not found and does not reveal that namespace's content.

CLI and MCP expose the same explicit degradation fields as document search. Intentional lexical mode is healthy. Unavailable semantic service yields labelled lexical fallback; an empty result still carries its serving health. Status reports configured sources, last complete scan, counts, exclusions, model identity and vector coverage without loading a model or scanning a source.

### Bounded wakeup packets

Wakeup defaults to current-repo memory. User memory requires an explicit inclusion option. Select within the requested namespaces, prioritize available recent verification and observation dates, and break ties by entry ID. Expired entries are excluded and counted. Unknown verification remains clearly labelled.

Return at most eight entries and 6,000 total characters, including citations and the warning that memory is unverified recall. Allow lower caller limits; reject values above these maxima. Build complete cited items that fit the remaining budget. Do not truncate away a citation or return uncited prose. If no complete item fits, return an empty packet with the omission count. Do not generate a summary with a model or automatically inject the packet into another host.

### CLI and MCP contracts

Expose `agent-practice-docs memory status`, `reindex`, `search`, `show` and `wakeup`, plus `agent-practice-docs memory promote plan` and `apply`. Each has JSON output and the shared profile/repo-scope resolution. Expose explicit MCP tools `agent_practice_docs_memory_status`, `agent_practice_docs_memory_reindex`, `agent_practice_docs_memory_search`, `agent_practice_docs_memory_show`, `agent_practice_docs_memory_wakeup`, `agent_practice_docs_memory_promote_plan` and `agent_practice_docs_memory_promote_apply`. Do not fold these into unrelated existing tools.

Memory configuration is opt-in. Without it, existing document commands behave exactly as before. Memory commands explain missing configuration without searching default agent stores. Installed host sandboxes and container mounts need a separate, reviewed deployment change before they can access external sources; source completion alone does not prove installed memory support.

### Evidence-backed promotion

Planning is read-only. It selects an entry through its profile and namespace, names a new destination under configured governed-doc roots, and proposes a kind, level, status and complete document body. Use canonical kind templates and include metadata and an Agent Index. The caller must prepare an inbound link from an existing governed document in the same reviewable working-tree patch; apply never edits that document. Planning records and hashes this anchor document, and apply rejects an absent or changed anchor. Its pending link can be dangling before publication, but the final integrity check must prove it resolves.

The plan also records hashes for the memory source, proposed output, configuration, destination-parent identity and each evidence file. It records every claim being promoted and the evidence supporting that claim. Do not treat an evidence path's existence as proof of its claim.

Memory-only promotion is limited to a `draft` research or spec document with explicit unverified provenance.

Promotion to `active` requires a separate governed review or owner-decision artifact under the current repo's configured roots. That artifact must be current, declared and active, with a structured approval record naming the proposed-output hash and every claim ID, evidence path/hash, verification method/result and approver identity. Hash the entire approval artifact into the plan and receipt. Accept repo-relative code, test results, governed documents or a separately recorded owner decision as supporting evidence. Reject free-form caller review text, an absent approval, mismatched output/claims, an expired or non-active approval, or changed approval/evidence bytes. The command validates the recorded binding; it does not pretend to validate a human's reasoning automatically.

#### Approval record format

Use a `promotion_approval` mapping in the approval artifact's YAML frontmatter.
The artifact must declare `active` in both its lifecycle metadata and Agent Index.

The following shape is schematic. Replace the placeholders with the exact plan
and evidence values. It is not a complete governed approval document.

```yaml
promotion_approval:
  proposed_output_sha256: "<SHA-256 of the complete proposed document>"
  approver: "<nonempty reviewer or owner identity>"
  expires_at: "<ISO timestamp with timezone, or YYYY-MM-DD>"
  claims:
    - id: "<planned claim ID>"
      evidence:
        - path: "<repo-relative evidence path>"
          sha256: "<SHA-256 of that evidence file>"
          method: "<nonempty verification method>"
          result: "<nonempty verification result>"
```

The record accepts exactly the four keys shown. Each claim accepts exactly `id`
and `evidence`. Each evidence item accepts exactly `path`, `sha256`, `method`
and `result`.

Reject unknown fields, duplicate mapping keys, duplicate claim IDs and YAML
aliases. Every planned claim must appear. Each claim's evidence paths and hashes
must match the saved plan. An approver name or free-form result alone does not
replace those bindings.

The expiry must be later than the current time. A timestamp must include its
timezone. A date alone expires at midnight UTC at the start of that date.
Reject timestamps without a timezone. Hash the entire approval artifact,
including its metadata and prose, so any change after planning invalidates apply.

Apply requires the saved plan and explicit confirmation of its exact digest. Re-read and hash all inputs, compare the current memory content and scope, and reject changed or missing evidence. Resolve the destination and linked-document paths inside the repo again. Reject absolute paths, traversal, symlinks, existing destinations, unsupported statuses, conflicting metadata and attempts to write instruction files or source memory.

Serialize promotion by the physical worktree's `.agent-practice-docs/memory-promotion.lock`. Before acquiring the selected profile's write lock, recover every unfinished operation referenced by that worktree's locator directory, regardless of the new caller's selected profile or config path. Acquire each recorded original profile's lock separately while recovering its journal, then release it before the next recovery. Finally acquire the selected profile lock for the new operation. Always acquire the worktree lock before any profile lock; never hold two profile locks. Each acquisition has a five-second budget. A profile-only reindex never acquires a repo lock. The repo lock coordinates promotion operations, while existing document-index transactions still coordinate ordinary index writers. Do not restore an old database snapshot over concurrent document changes.

Store a versioned journal at `promotion-journal/<operation-id>.json` under the private profile state directory. Set `schema_version: 1`; a missing or unsupported version blocks recovery as `recovery_required`. Record the operation ID, plan digest, profile/namespace, physical repo path and repo ID, destination, output hash, source/evidence/approval hashes, staged-file device/inode, phase, check result, receipt ID, and recovery error. Write each journal update to a new temporary file, `fsync` the file, atomically replace the journal, and `fsync` the parent directory. Private journal and staging directories use mode `0700`; journal files use `0600`. SQLite commits use full synchronous durability for promotion metadata.

Discover journals through `.agent-practice-docs/memory-promotion-state/locators/<operation-id>.json`, protected by the worktree lock. Locator directories use mode `0700` and files `0600`; validate owner, regular-file identity and non-symlink components.

Each locator binds the operation ID to the original profile, private journal path, profile-lock path and private database path. Persist and `fsync` the locator before preparing the staged file or publishing the destination. Every apply scans this directory, including calls made with a different profile, config file or state-root override. Read original journal/receipt metadata only for recovery; do not return another namespace's memory body. A missing, unsafe or inconsistent locator target is `recovery_required` and blocks publication rather than being ignored. Retain terminal locators with their journal/receipt outcome. A crash between locator creation and journal preparation therefore blocks safely until its missing journal is explicitly reconciled; it cannot be mistaken for a completed operation.

Apply follows this durable sequence:

1. Acquire the worktree lock, recover all referenced unfinished operations, acquire the selected profile lock, and revalidate every plan input. Persist the locator. Write the full proposed body to a new private staging file under the destination parent's `.agent-practice-docs-memory-promotion-staging/` directory. Before creating or reusing that directory, validate its directory entry and parent components without following symlinks. An existing staging path must be a directory owned by the caller with mode `0700`; reject unsafe paths. Use a non-Markdown filename so governed discovery never indexes the staging file. Before publication, verify that the staging file and destination parent have the same device. `fsync` the staging file, record its device/inode and hash, and persist journal phase `prepared`.
2. Create the destination with a no-replace hard link to that staged inode, then `fsync` the destination directory. This is an exclusive publication of an already complete file. Revalidate parent-directory identity immediately around publication. Persist phase `file_created`. Keep the staging link until a terminal outcome.
3. Reindex governed documents lexically and run strict integrity checks. Any new dangling reference or strict error fails apply. This path does not build semantic vectors. Persist phase `checked` with the check result, then recheck source, evidence, approval and output hashes before committing metadata.
4. Insert the unique plan-digest receipt and reverse promotion metadata in one private-database transaction. After its durable commit, persist journal phase `committed`. Remove the staging link, `fsync` its directory and return the receipt.

An exception before the receipt commits triggers compensation. Remove the destination only if its current device/inode and hash match the staged identity recorded before publication. Rebuild the lexical document index from the current filesystem; this restores coherence while preserving unrelated edits and existing semantic vectors. Persist phase `rolled_back` after successful compensation. If identity, hashing, deletion or reindexing fails, persist `recovery_required`, retain the journal/staging material and block further promotion for that worktree. Never remove a changed or pre-existing file merely because its path or text matches.

Before another apply, recover `prepared`, `file_created` and `checked` journals under the same locks. If no committed receipt exists, perform the same compensation, including the crash between destination publication and its journal update. If a receipt exists, verify the destination's identity/hash and rerun lexical integrity checks before finalizing `committed` and cleaning staging. A mismatch after a committed receipt becomes `recovery_required`; preserve the file and receipt for inspection. Terminal `committed` and `rolled_back` journals are retained as receipts, not replayed. No atomicity across files and independent SQLite stores is claimed.

Reapplying a successful plan returns the existing receipt without creating a duplicate. A receipt contains the plan digest, destination, output hash, source hash, evidence hashes, check result and timestamp. It does not mark the source memory as verified or erase its original body.

## Error handling

Missing profiles, ambiguous repo identities, unsupported formats and unsafe paths produce typed errors before mutation. Partial source scans preserve prior rows and report incomplete coverage.

Embedding failures preserve existing usable vectors and report lexical fallback.

Busy locks have bounded waits and identify the operation type without exposing another profile's content.

Promotion failures retain a recovery receipt and never remove unrelated files.

Logs contain operation IDs and diagnostic categories, not complete private memory bodies, credentials or raw remote URLs. Error responses must not list entries outside the selected profile and namespace.

## Testing

1. Import synthetic Claude-style and plain Codex Markdown, including nested metadata, Unicode, malformed YAML, changed-during-read, symlinks, oversized files and interrupted scans. Assert the source tree is byte-identical before and after every operation.
2. Exercise two profiles, two repos, two worktrees and equivalent container remote spellings. Check overrides, private forks, credential stripping, path-dependent fallback and missing profile errors.
3. Flood unrelated namespaces with higher-scoring lexical and vector entries. Assert the correct eligible hits still win and search/show/wakeup never disclose the other namespace. Verify `all` means only user plus one repo.
4. Reindex unchanged, changed and deleted synthetic sources. Verify no document nodes are created, failed embeddings retain vectors, incompatible dimensions are rejected, readers see committed state and a second writer returns bounded busy.
5. Test healthy lexical, healthy hybrid, degraded fallback and empty-result envelopes through real CLI and MCP. Status must not load a model. Rebuild the derived index and compare IDs and recall.
6. Enforce wakeup entry and total-character limits including citations, expired/unknown dates, deterministic ties, tiny budgets and complete-item omission counts.
7. Test promotion draft and active evidence rules; stale source/evidence/plan hashes; missing or changed inbound-link anchors; namespace mismatch; existing destinations; traversal and symlink races; invalid lifecycle status; strict errors and dangling links; index/metadata failures; crash-journal recovery after profile/config/state-root switches; missing locator targets; concurrent edits; and idempotent replay. Assert only operation-owned files can be compensated.
8. Run lint, formatting, type checking, scoped tests, independent correctness review and the final serial suite before integration. Deployment verification must separately prove loaded tools, scoped synthetic recall and source immutability in each supported host/container.

## Adversarial Review

Independent design review and focused rechecks completed on 2026-10-16 with no remaining actionable findings.

Accepted findings led to an explicit partitioned SQL layout and candidate budgets, normative config trust rules, hash-bound approval artifacts, durable promotion phases and worktree locators that survive profile switches. The author also required a caller-prepared inbound-link anchor without expanding apply to edit existing documents.

The principal implementation risks remain private source exposure through configuration mistakes, invented verification during import and incomplete compensation across filesystem and index writes. The tests above make those boundaries observable; design review does not prove an implementation.

Rejected alternatives are implicit OS-user profiles, unbounded home-directory discovery, global vector top-N followed by filtering, automatic memory-to-policy promotion, a second semantic daemon and overwriting existing governed documents in V1. They either weaken scope separation or expand the initial mutation surface.

## Resolution

Build decision on 2026-10-16: proceed with this reviewed V1 under the owner's request to complete the roadmap. The main agent selected explicit profiles, declared Markdown imports, private profile storage and claim-bound evidence requirements after author revision and clean focused review. This accepts the source implementation scope; it does not claim that memory commands exist or that any installed sandbox can access a private memory source. Implementation, tests and per-consumer deployment verification remain required.
