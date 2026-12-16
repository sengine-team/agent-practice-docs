---
Status: active
Owner: agent-practice-docs
Created: 2026-06-26
Last verified: 2026-12-15
Kind: research
Level: I1
---

# Git-backed Document History Research

This research supplies design evidence for the [conditional history decision](../decisions/2026-10-16-conditional-document-history.md). The current product indexes current files and has no Git-history search mode.

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** I1
- **Owner:** agent-practice-docs
- **Last verified:** 2026-12-15
- **Read when:** evaluating a future agent-practice-docs extension that can search how
  markdown documents changed over Git history, recover claims that were true in
  past revisions, or show the evolution of a governed document.
- **Do not read when:** looking for current repo truth. Use the normal
  agent-practice-docs search, show, graph, check, and lifecycle documents for the live
  state of the repository.
- **Search terms:** Git document history, historical doc search, object
  history, commit snapshots, blob dedupe, diff hunks, reflog, temporal search,
  doc evolution, current truth boundary.

## Research Question

How should Agent Practice Docs model and expose a future Git-backed document history
extension so an agent can search documentation claims that may no longer be
current, while preserving agent-practice-docs's existing role as a current-truth governed
documentation index?

The target user need is not generic artifact history. The user wants an agent to
ask questions such as:

- "Was this design ever documented?"
- "When did this doc stop saying X?"
- "What did this runbook recommend before the migration?"
- "Show me the evolution of this spec, including stale and retired phases."
- "Find older docs that mentioned an API or operational rule that current docs
  no longer mention."

## Goal

Determine how Agent Practice Docs should model and expose a future Git-backed
document-history extension that lets an agent search documentation claims which
may no longer be current, without eroding agent-practice-docs's role as a current-truth
index. The research aims to unblock a design decision on whether and how to
build such a historical retrieval subsystem, as elaborated in the Research
Question above.

## Summary

Doc history should be a separate index and search mode, not a new default
behavior in current agent-practice-docs search. Current agent-practice-docs search is optimized around
the live working tree and lifecycle-aware truth labels. A history extension
would deliberately index facts that may be obsolete, contradicted, or deleted.
Mixing those result sets would make stale truth confusion the default failure
mode.

The durable backbone should be Git object history: commits, trees, blobs, file
snapshots, and diffs. Reflog should not be the backbone. Git reflogs record
local ref movement, are explicitly local to a repository, and are normally
expired. Reflog data can still be useful as an optional local recovery or
activity supplement, especially after rebases or force-pushes, but it should be
presented as non-durable evidence with expiration and locality warnings.

At research level, the clean shape is a new history subsystem with its own
tables and tools:

- content-addressed blob storage for deduped historical markdown bodies;
- commit metadata and commit-to-document mapping;
- historical document snapshots keyed by commit, path, and blob id;
- diff records and hunk-level text for changed regions;
- FTS and optional vector chunk indexes scoped to historical snapshots and/or
  hunks;
- explicit temporal, ref, path, lifecycle-status, and change-status filters;
- CLI/MCP commands named as history operations, not aliases of current search.

This preserves agent-practice-docs's current "what is true now?" surface while adding a
clearly labeled "what did the docs say then?" surface.

## Method

The research was conducted by inspecting the current agent-practice-docs codebase and docs
(README, the agent-practice-docs-engine architecture doc, and the indexer, hybrid, search,
gitdiff, server, and cli modules) and by reviewing external primary Git
documentation for reflog, gc, log, pretty-formats, diff, ls-tree, cat-file, and
rev-list, all enumerated under Sources Used. It is a design and
source-inspection study; no implementation, migration, or benchmarking was
performed.

## Local agent-practice-docs Context

The existing repo already has most retrieval primitives needed for a future
history index, but those primitives are wired today around current markdown
documents:

- `README.md` defines agent-practice-docs as a queryable graph plus lexical search over a
  repo's markdown, with CLI and MCP entry points. It also documents the Agent
  Index convention and required `kind` and `status` metadata.
- `docs/architecture/agent-practice-docs-engine.md` states the current architecture:
  lexical SQLite FTS5 is the default, optional hybrid retrieval uses
  sqlite-vec, and the lifecycle model separates live docs from `retired`,
  `superseded`, and `abandoned` docs.
- `src/agent_practice_docs/indexer.py` discovers current markdown files, parses the
  Agent Index block or frontmatter, builds `Node` objects, derives current
  staleness from `last_verified`, builds graph edges, and chooses FTS or hybrid
  backend.
- `src/agent_practice_docs/hybrid.py` is explicitly doc-shaped: it has `docs`,
  `chunk_meta`, `chunks_vec`, and `vec_meta` tables, chunks markdown at heading
  boundaries, hashes chunks, embeds changed chunks, and fuses BM25 and vector
  scores.
- `src/agent_practice_docs/search.py` returns lifecycle-aware `SearchHit` objects,
  including `status`, `provenance`, `stale_since`, `excluded_reason`, and
  `caution`. It sorts results so deprioritized current docs trail normal live
  hits.
- `src/agent_practice_docs/gitdiff.py` is narrow today: it verifies a base ref and reports
  touched markdown paths from a base diff, working tree diff, and staged diff.
  It is useful precedent for Git integration, but not a history subsystem.
- `src/agent_practice_docs/server.py` and `src/agent_practice_docs/cli.py` expose current agent-practice-docs
  surfaces: search, show, graph, check, reindex, index health, cleanup,
  migration planning, and doc-retirer workflows.
- The adjacent memory research memo recommends a similar separation principle:
  reuse shared semantic machinery where appropriate, but keep non-current recall
  data in separately named tables and tools so it does not silently become repo
  truth.

The key local design constraint is therefore separation rather than invention.
Agent Practice Docs already has useful indexing, chunking, FTS, optional vector retrieval,
daemonized embeddings, repo resolution, path safety, and MCP/CLI patterns. The
future extension should reuse these where they remain semantically correct, but
not insert old snapshots into the existing `docs` current-truth table or current
`Node` graph without a clear historical namespace.

## Evidence

The evidence base is the survey of existing agent-practice-docs retrieval primitives above
(Local agent-practice-docs Context) together with the Git source model, proposed data
model, retrieval-mode, and boundary analyses in the sections that follow, all
grounded in the local repo modules and external Git documentation listed under
Sources Used. The findings are analytical and design-level rather than
experimental measurements.

## Why History Must Be a Separate Search Mode

Current agent-practice-docs search answers "what should an agent read to understand the
repo now?" It reads the current working tree, parses current Agent Index
metadata, and uses lifecycle status to keep stale or dead material visible but
deprioritized. That model is appropriate for current truth.

Historical doc search answers a different question: "what did the docs say at
some time, ref, path, or commit?" Its corpus intentionally includes content that
may be:

- deleted from the working tree;
- renamed or moved;
- replaced by current architecture;
- marked `stale`, `retired`, `superseded`, or `abandoned` now;
- never tagged with modern Agent Index metadata;
- true only for a specific commit range or branch;
- contradicted by later docs.

If historical snapshots were mixed into current `agent-practice-docs search`, every query
would need to defend against obsolete answers. Agents could quote an old
runbook as if it were live, retrieve superseded specs ahead of current docs, or
miss that a result was an as-of claim rather than current guidance.

A separate mode gives the UI and API room to make the authority boundary
visible:

| Question | Current agent-practice-docs search | History search |
|---|---|---|
| Corpus | Current discovered markdown files | Historical snapshots and diffs from Git |
| Truth label | Current lifecycle status | As-of commit/ref/time plus current comparison |
| Primary key | Current repo-relative path | Commit id, path at commit, blob id, snapshot id |
| Default ranking | Current relevance, stale deprioritized | Historical relevance plus temporal/ref filters |
| Safe default | Helps find current docs | Must warn that hits may be obsolete |
| Typical command | `agent-practice-docs search` | `agent-practice-docs history search` |

The separation should be visible in table names, command names, MCP tool names,
result payloads, and snippets. A history hit should never look like a normal
current `SearchHit`; it should carry commit, date, path-at-commit, blob id,
current-path relationship, and an explicit `historical=true` or equivalent
authority label.

## Git Source Model

### Durable Backbone: Commits, Trees, Blobs, and Diffs

Git's durable model is object-based. For agent-practice-docs history, the relevant durable
objects are:

- **Commit objects.** A commit has an object id, parent ids, author and
  committer metadata, message, and a root tree. Git log traversal follows parent
  links from selected commits; `--all` treats all refs plus `HEAD` as starting
  points. Pretty formats expose fields such as full commit hash, tree hash,
  parent hashes, author/committer dates, and names.
- **Tree objects.** A tree records path entries, modes, and object ids for a
  directory state. `git ls-tree` lists contents of a tree object, including
  recursive listings for a commit's tree.
- **Blob objects.** A blob is file content addressed by object id. `git
  cat-file` can provide object contents and metadata. The same blob can appear
  at many paths and commits, which makes blob-id dedupe natural.
- **Diffs.** `git diff`, `git log -p`, or lower-level plumbing can derive
  path-level status and patch hunks between trees or commit-parent pairs.
  `--name-status` reports changed path names and status letters; patch output
  carries hunk context and changed lines. Diff filters distinguish added,
  copied, deleted, modified, renamed, type-changed, unmerged, unknown, and
  broken-pairing paths.

The indexer should treat Git object ids as source identity, not merely as a way
to shell out for text. That lets agent-practice-docs answer both content questions and
provenance questions:

- "Which commits introduced this text?"
- "Which docs shared this exact blob?"
- "Which path did this blob occupy at this ref?"
- "Which hunk removed this claim?"
- "Was this text on `main`, only on a topic branch, or reachable from a tag?"

### Ref and Reachability Scope

The first research decision is what commit universe "history" means. Useful
scopes include:

- `HEAD`: current branch history only.
- `--all`: all local refs under `refs/` plus `HEAD`.
- named refs: `main`, release branches, tags, or remote-tracking branches.
- explicit revision ranges: `A..B`, `A...B`, or a commit list from stdin.
- optional reflog-derived objects for local recovery mode.

Defaulting to `HEAD` is predictable but misses docs that lived only on other
branches. Defaulting to `--all` is more complete for local refs but can include
experimental branches and stale remote-tracking refs. A future extension should
make the commit universe explicit in index metadata, for example:

```text
history_index_scope = refs/heads/main, refs/tags/v*, refs/remotes/origin/main
history_indexed_at = 2026-06-26T00:00:00Z
history_git_head = <commit>
history_include_reflog = false
```

The result payload should also say whether a hit is reachable from current
configured refs and which indexed refs contain it.

### Path History and Renames

Path history is not the same as content history. A doc can be renamed, split,
merged, deleted, restored, or copied. Git can follow a single file beyond
renames with `git log --follow`, but that is not enough for a repo-wide history
index because:

- `--follow` is single-file oriented;
- rename detection is heuristic and can be expensive;
- content can be copied into multiple docs;
- branch topology can give multiple valid lineages.

The index should model both:

- path lineage: path status changes across commits, including rename source and
  destination when detected;
- blob lineage: identical content observed at one or more paths and commits.

For "what did this doc evolve from?" path lineage is useful. For "where did
this old text survive?" blob and chunk hashes are often more reliable.

### Reflog as Optional Supplement, Not Backbone

The earlier conclusion is correct: reflog is not the durable backbone for this
need.

Primary Git docs describe reflogs as records of when branch tips and other refs
were updated in the local repository. The same docs note that entries are
expired, with defaults controlled by `gc.reflogExpire` and
`gc.reflogExpireUnreachable`. Git GC documentation lists default expiration of
90 days for reachable reflog entries and 30 days for unreachable entries, unless
configuration changes that behavior.

This means reflog can help answer:

- "What did my local branch point to before a rebase?"
- "Can I recover a commit that is no longer reachable from named refs?"
- "What local activity happened around this doc?"

It cannot reliably answer:

- "What is the durable history of the repo?"
- "What did everyone on the team have access to?"
- "What can be reconstructed from a fresh clone?"
- "What should an MCP server promise as shared historical knowledge?"

If indexed at all, reflog events should be a separate optional table and result
class. Reflog-backed results need labels such as `source_kind=reflog`,
`durability=local_ephemeral`, `ref`, `old_oid`, `new_oid`, `selector`,
`observed_at`, and `expires_under_config`. They should never be blended into
normal durable history ranking without a visible filter.

## Proposed Research-level Data Model

This is a conceptual schema, not an implementation plan. Names are intentionally
concrete so tradeoffs are clear.

### Core Git Tables

| Entity | Purpose | Important fields |
|---|---|---|
| `git_commits` | One row per indexed commit | `commit_id`, `tree_id`, `parent_ids`, `author_name`, `author_email`, `author_time`, `committer_name`, `committer_email`, `committer_time`, `subject`, `message_hash`, `reachable_refs`, `generation`, `indexed_scope_id` |
| `git_refs` | Refs included in the history index | `ref_name`, `commit_id`, `ref_kind`, `indexed_at`, `is_remote`, `is_tag`, `is_default_scope` |
| `git_trees` | Optional tree cache | `tree_id`, `entry_count`, `indexed_at` |
| `git_tree_entries` | Path-to-object mapping per tree or per commit tree | `tree_id`, `path`, `mode`, `object_type`, `object_id`, `size` |
| `git_blobs` | Deduped file contents | `blob_id`, `byte_size`, `sha256`, `is_binary`, `encoding`, `first_seen_commit`, `first_seen_path` |

`git_trees` and `git_tree_entries` may be derived and rebuildable, but caching
them makes path/ref filtering and snapshot construction cheaper. The main
dedupe boundary is the Git blob id, with an optional SHA-256 content hash for
cross-repo comparison or non-Git-derived imports.

### Historical Document Snapshot Tables

| Entity | Purpose | Important fields |
|---|---|---|
| `doc_history_snapshots` | One row per observed doc at a commit/path/blob | `snapshot_id`, `commit_id`, `tree_id`, `path`, `blob_id`, `doc_kind`, `declared_status`, `declared_level`, `declared_owner`, `declared_last_verified`, `title`, `heading_hash`, `line_count`, `word_count`, `is_current_path`, `current_path`, `current_status`, `deleted_after_commit` |
| `doc_history_snapshot_attrs` | Parsed Agent Index/frontmatter as-of snapshot | `snapshot_id`, `key`, `value`, `source`, `parse_warning` |
| `doc_history_chunks` | Chunked historical body text | `history_chunk_id`, `snapshot_id`, `blob_id`, `chunk_hash`, `heading`, `ordinal`, `start_line`, `end_line`, `text` or content pointer |
| `doc_history_fts` | FTS5 virtual table for historical snapshots/chunks | `snapshot_id`, `history_chunk_id`, `commit_id`, `path`, `ref_names`, `status`, `title`, `terms`, `body` |
| `doc_history_chunk_meta` | Vector metadata, analogous to current `chunk_meta` | `history_chunk_id`, `snapshot_id`, `blob_id`, `chunk_hash`, `model_id`, `revision` |
| `doc_history_chunks_vec` | Optional sqlite-vec vectors | `history_chunk_id`, `embedding` |

The snapshot row answers "this doc body existed at this path in this commit."
The blob row answers "this exact body content may have appeared many times."
The chunk row answers "this section-level text appeared in this snapshot."

The extension should avoid storing duplicate full bodies in SQLite if Git can
serve them cheaply by blob id. Practical options:

- store no full body, only blob id plus chunk text for search snippets;
- store compressed body text in a separate table for speed;
- store only chunk text and reconstruct full bodies via `git cat-file` when
  users call history show.

The best choice depends on repo size and latency requirements.

### Commit-to-document Mapping

A commit can touch zero, one, or many markdown docs. A doc snapshot can be
present in a commit even when the commit did not modify it. Those are different
questions.

Recommended conceptual split:

| Entity | Meaning |
|---|---|
| `doc_history_presence` | Doc exists at path/blob in commit tree. Useful for as-of search. |
| `doc_history_changes` | Commit changed a doc path relative to one or more parents. Useful for timeline and diff search. |
| `doc_history_lineage` | Heuristic relationship across paths, renames, copies, deletes, and restores. Useful for doc evolution UX. |

For search, `presence` supports "find snapshots that said X at date/ref Y."
For timelines, `changes` supports "show commits that changed this doc." For
evolution, `lineage` supports "follow the doc even after a rename."

### Diff and Hunk Tables

Diff search is distinct from snapshot search. Snapshot search finds old states.
Diff search finds transitions.

| Entity | Purpose | Important fields |
|---|---|---|
| `doc_history_diffs` | One row per commit-parent-path comparison | `diff_id`, `commit_id`, `parent_commit_id`, `path_old`, `path_new`, `change_status`, `old_blob_id`, `new_blob_id`, `similarity`, `is_merge_parent`, `is_combined_diff` |
| `doc_history_hunks` | Parsed text hunks | `hunk_id`, `diff_id`, `old_start`, `old_lines`, `new_start`, `new_lines`, `header`, `context_hash` |
| `doc_history_hunk_lines` | Optional line-level details | `hunk_id`, `line_no`, `side`, `marker`, `text`, `text_hash` |
| `doc_history_diff_fts` | FTS over added/removed/context text | `hunk_id`, `commit_id`, `path_old`, `path_new`, `added_text`, `removed_text`, `context_text` |

Diff hunk indexing enables queries that snapshot indexing alone handles poorly:

- "When was this phrase removed?"
- "Which commit introduced this warning?"
- "Show additions matching `sqlite-vss`."
- "Find commits where status changed from `active` to `retired`."
- "Find changes to the Agent Index block."

Diff results should report whether a query matched added text, removed text, or
context. That distinction is essential for correctness.

### Temporal Metadata

Historical search needs several time concepts:

- author time: when the author says the change was authored;
- committer time: when the commit was created or applied in this repo;
- index time: when agent-practice-docs observed/indexed the commit;
- ref time: when a ref was observed pointing to the commit, if tracked;
- declared document dates: frontmatter `Created`, `Last verified`, Agent Index
  `last_verified`, and any retirement tombstone dates;
- commit topology order: parent/child generation, not a wall-clock time.

No single date is "the" historical date. Result payloads should expose at least
commit time and declared doc dates separately. Filtering should name the time
axis, for example `--since-commit-date`, `--since-author-date`, or
`--declared-last-verified-before`.

### Optional Reflog Events

If reflog support is added, it should live outside the durable source tables:

| Entity | Purpose | Important fields |
|---|---|---|
| `git_reflog_events` | Optional local ref movement observations | `event_id`, `ref_name`, `selector`, `old_oid`, `new_oid`, `actor`, `actor_time`, `message`, `worktree_id`, `indexed_at`, `durability`, `reachable_at_index_time` |

The most useful join is from `new_oid` or `old_oid` to `git_commits` when the
object still exists. A reflog event without an indexed commit should remain a
recovery clue, not a searchable doc snapshot.

## Retrieval Modes

### Exact and FTS Search

FTS should support two related corpora:

- snapshot FTS: titles, Agent Index terms, headings, and body/chunk text as it
  existed at a commit;
- diff FTS: added text, removed text, and context from hunks.

Exact search modes should support:

- literal phrase search over historical chunks;
- path or glob filters;
- blob id and commit id lookup;
- metadata key/value lookup from historical Agent Index/frontmatter;
- hunk-side filtering: added, removed, context, or all.

For query safety, the extension can reuse the existing backend's FTS query
construction patterns, but historical search should use history-specific FTS
tables and result types.

### Semantic Search

Semantic search is useful for "find old docs about this concept even if wording
changed." It should reuse the same embedding daemon and markdown chunking
principles where possible, but it should not share current `chunks_vec` rows.

Semantic history search should return:

- matching snapshot/chunk id;
- commit and path-at-commit;
- heading and snippet;
- as-of status and current status;
- date/ref filters that constrained the candidate set;
- nearest current doc if known.

Embedding every historical snapshot can be expensive. Research-level mitigation
options:

- embed only unique chunk hashes, deduped across snapshots;
- embed only commits reachable from configured refs;
- skip very large docs unless explicitly opted in;
- provide FTS-only history search by default and semantic history indexing as an
  explicit mode;
- cache model metadata separately for history vector tables.

### Hybrid Search

The current hybrid backend fuses BM25 and vector scores for current docs. A
history backend can use the same ranking philosophy but should add temporal and
authority features before final ranking.

Candidate features:

- BM25 score from snapshot or diff FTS;
- vector similarity from historical chunks;
- exact phrase boost;
- path/ref filter match;
- recency or as-of proximity boost when the query includes a date/ref;
- status or current-status penalty when the user did not ask for stale/retired
  material;
- change-side boost for "introduced", "removed", or "changed" intent.

Hybrid ranking must not hide time. A high-scoring hit from 2023 should still
display as a 2023 hit, not as a current doc.

### Temporal Filters

History search is only useful if users can constrain time precisely:

- `--as-of <commit|ref|date>`: search snapshots visible at a point.
- `--since <date>` and `--until <date>`: filter commits by selected time axis.
- `--introduced-before` / `--removed-after`: diff-derived lifecycle of a term.
- `--commit <oid>`: exact commit snapshot.
- `--range A..B` or `--range A...B`: revision range search.
- `--first-parent`: favor mainline evolution.
- `--include-merges` / `--exclude-merges`: branch topology control.

Date filters must define whether they use author date or committer date.
Commit DAG filters must define which refs are in scope.

### Path, Ref, and Status Filters

Useful filters include:

- `--path docs/runbooks/**`
- `--path docs/specs/foo.md`
- `--follow-renames` for single-doc timelines
- `--ref main`
- `--reachable-from refs/tags/v1.2.0`
- `--branch origin/main`
- `--change-status A|M|D|R|C`
- `--declared-status active|draft|stale|retired|superseded|abandoned`
- `--current-status active|retired|missing`
- `--kind architecture|spec|research|runbook`
- `--level I1|C1|C2`

The distinction between `declared-status` and `current-status` matters. A
snapshot may have declared itself `active` in 2024 while the current doc is
`retired` in 2026. Both facts are useful, but they answer different questions.

## UX and API Concepts

These are surface concepts, not a command implementation plan.

### CLI Concepts

Potential CLI names should preserve the authority boundary:

```text
agent-practice-docs history index --repo . --scope HEAD|all|ref --semantic
agent-practice-docs history status --repo .
agent-practice-docs history search "query" --as-of main --path docs/**
agent-practice-docs history diff-search "removed phrase" --side removed
agent-practice-docs history show docs/path.md --at <commit>
agent-practice-docs history timeline docs/path.md --follow-renames
agent-practice-docs history refs
agent-practice-docs history reflog import --local --dry-run
```

Important UX defaults:

- `agent-practice-docs search` remains current-truth search.
- `agent-practice-docs history search` defaults to durable commits only.
- Reflog search requires an explicit flag, such as `--include-reflog`.
- Results show `HISTORICAL` or equivalent in text output.
- JSON output includes machine-readable authority fields.
- `history show` prints the as-of body plus commit metadata, not the current file
  from disk.
- `history timeline` groups by doc lineage and path changes, not raw commit log
  alone.

Example history search text shape:

```text
HISTORICAL docs/architecture/old-engine.md @ 9f3c... 2025-11-04 status=active current=retired
  matched snapshot body, heading="Retrieval"
  warning: historical result; verify against current docs before acting
```

Example JSON fields:

```json
{
  "source_kind": "git_snapshot",
  "authority": "historical",
  "commit_id": "9f3c...",
  "path": "docs/architecture/old-engine.md",
  "blob_id": "ab12...",
  "author_time": "2025-11-04T12:13:14Z",
  "committer_time": "2025-11-04T12:20:01Z",
  "declared_status": "active",
  "current_status": "retired",
  "current_path": "docs/architecture/agent-practice-docs-engine.md",
  "match_kind": "snapshot_chunk",
  "snippet": "..."
}
```

### MCP Concepts

MCP tools should be explicitly named. Candidate tool concepts:

- `agent_practice_docs_history_status(repo=None)`
- `agent_practice_docs_history_index(repo=None, scope=None, semantic=False)`
- `agent_practice_docs_history_search(query, repo=None, limit=10, as_of=None,
  since=None, until=None, paths=None, refs=None, declared_statuses=None,
  current_statuses=None, semantic=True)`
- `agent_practice_docs_history_diff_search(query, repo=None, side="all",
  change_statuses=None, paths=None, refs=None)`
- `agent_practice_docs_history_show(path=None, snapshot_id=None, commit=None,
  include_body=False, repo=None)`
- `agent_practice_docs_history_timeline(path, repo=None, follow_renames=True,
  first_parent=False, include_diffs=False)`

The MCP result contract should be conservative:

- never return historical body content unless `include_body=True`;
- always include commit id and path-at-commit;
- always include `authority=historical`;
- include `current_status` and `current_path` when resolvable;
- include `source_kind=reflog` and `durability=local_ephemeral` for reflog
  results;
- include index scope metadata so agents can tell whether the history corpus was
  `HEAD`, `--all`, a ref subset, or a custom range.

### Timeline Concepts

A timeline view is the most doc-specific UX and should not collapse into a raw
Git log. It should answer "how did this doc evolve?"

Useful timeline event types:

- created path;
- content changed;
- Agent Index/frontmatter changed;
- declared status changed;
- title or heading set changed;
- path renamed or moved;
- doc copied or split, when detectable;
- doc deleted from a ref;
- doc retired or tombstoned;
- replacement relationship added.

Timeline entries should carry both the commit and the interpreted doc event.
The interpretation should be labeled as derived when rename/copy/split
detection is heuristic.

## Boundaries with Lifecycle Status and Stale/Retired Docs

Current agent-practice-docs lifecycle statuses are document-state metadata for the current
working tree. They should not be retroactively applied as if they were the
status at every historical commit.

History search needs three status concepts:

1. `declared_status`: what the snapshot's Agent Index/frontmatter said at that
   commit.
2. `derived_snapshot_state`: what the history index can infer, such as
   "deleted after this commit" or "no declared status."
3. `current_status`: what current agent-practice-docs says about the path or resolved
   replacement now.

Examples:

- A 2024 snapshot can have `declared_status=active` even if the current doc is
  `retired`.
- A deleted doc can still have searchable snapshots because Git preserves the
  blob in reachable history.
- A current `stale` doc can have earlier snapshots that were fresh according to
  their then-declared `last_verified`.
- A modern tombstone can point to replacement docs, but old snapshots before
  the tombstone should remain as historical evidence, not current guidance.

History search should help governance but not bypass it. If a historical result
appears relevant to current work, the agent should use it as evidence to update,
retire, or create a governed current doc through existing agent-practice-docs workflows.
It should not treat the old snapshot as promoted current truth.

## Relationship to Series Engine Librarian Artifact History

This agent-practice-docs extension is intentionally narrower than a Series Engine Librarian
artifact-history feature.

Agent Practice Docs scope:

- markdown documentation in a Git repo;
- evolution of docs, doc metadata, doc graph edges, and doc claims;
- current-truth boundary with agent-practice-docs lifecycle statuses;
- CLI/MCP retrieval for agents working in a repo;
- derived indexes that can be rebuilt from Git and current config.

Librarian artifact-history scope, if built elsewhere, would likely involve:

- broader artifact types beyond markdown docs;
- product or domain objects, not agent-practice-docs `Node` records;
- Git history projected into Series Engine artifact semantics;
- artifact provenance and lifecycle outside agent-practice-docs governance;
- Series Engine-specific workflows and semantics.

The two can share ideas such as temporal indexing, diffs, and provenance, but
agent-practice-docs should not import Librarian domain semantics into its core history
index. Its question is "how did this doc evolve?" not "what is the complete
artifact lineage for Series Engine?"

## Relationship to Existing Modules and Future Architecture Seams

The existing code suggests several seams for a future extension:

| Existing module | Relevance to history extension | Boundary |
|---|---|---|
| `agent_practice_docs.indexer` | Current doc discovery, parsing, node construction, backend selection | Do not overload current `build_index` with historical snapshots by default |
| `agent_practice_docs.search` | Current `SearchHit` shape and lifecycle-aware sorting | Add a separate history result type; do not reuse `SearchHit` without authority fields |
| `agent_practice_docs.hybrid` | FTS5 plus sqlite-vec schema, chunk hashes, normalized weighted fusion | Reuse ideas, not the current `docs`/`chunk_meta` tables |
| `agent_practice_docs.chunk` | Markdown-aware chunking | Good reusable primitive for snapshot chunks |
| `agent_practice_docs.embed` and `embed_daemon` | Shared embedding model and daemon | Reuse to avoid a second semantic stack |
| `agent_practice_docs.gitdiff` | Small Git wrapper for touched markdown paths | Could grow adjacent helpers, but history likely needs a richer module |
| `agent_practice_docs.server` | Lazy tool construction, repo resolution, MCP parity | Add history tools with explicit names and history index freshness |
| `agent_practice_docs.cli` | Typer command grouping for subcommands | Add `history` subapp rather than expanding current `search` |
| `agent_practice_docs.doc_retire` | Current doc retirement and tombstone semantics | History can read retirements but should not apply lifecycle changes |

Possible future modules, at research level:

- `agent-practice-docs.history_git`: Git object traversal, ref scope, tree/blob access.
- `agent-practice-docs.history_model`: typed commit, snapshot, diff, hunk, and result
  models.
- `agent-practice-docs.history_indexer`: builds or refreshes history tables.
- `agent-practice-docs.history_backend`: FTS/vector tables and ranking for historical
  chunks and hunks.
- `agent-practice-docs.history_search`: search orchestration and result shaping.
- `agent-practice-docs.history_timeline`: path/blob lineage and interpreted doc events.
- `agent-practice-docs.history_reflog`: optional local reflog import and labeling.

The important seam is not the exact filenames. The important seam is a separate
authority model and table namespace, with shared low-level primitives where they
are already generic.

## Risks and Open Questions

### Repo Size and Index Cost

Indexing every markdown snapshot across every commit can grow quickly. Large
repos with many generated docs, vendored docs, or branch-heavy history could
produce many duplicate snapshots and chunks.

Mitigations to research:

- index only configured doc roots and include/exclude patterns;
- dedupe by blob id and chunk hash;
- index commit changes first, then materialize snapshots lazily;
- default to FTS-only history indexing;
- make semantic history indexing explicit and resumable;
- store index scope and make partial indexes visible in status output.

Open question: should V1 index full presence across commits, or only changed
doc snapshots? Full presence makes `--as-of` search easier. Changed-only
indexes are smaller but require reconstruction for as-of questions.

### Branch and DAG Semantics

Git history is a DAG, not a single timeline. A doc can say different things on
different branches at the same wall-clock time. Merge commits can combine,
drop, or rewrite doc history.

Open questions:

- What is the default ref scope: `HEAD`, configured default branch, or `--all`?
- Should `history timeline` default to first-parent for mainline readability?
- How should merge commits be represented when a doc differs across parents?
- Should remote-tracking branches be included by default?
- How should rewritten public history be reconciled with older local indexes?

### Force-push and Local-only Reflog

Force-pushes and rebases create exactly the kind of "it used to exist" question
users care about, but the commits may become unreachable from named refs.
Local reflog can temporarily preserve pointers to those commits, but it is not
shared and expires.

Open questions:

- Should history indexing ever pin unreachable commits to keep them searchable?
- If so, should that be opt-in with a privacy and storage warning?
- How should results distinguish "reachable from current refs" from "only seen
  in local reflog"?
- Should MCP expose reflog-derived content at all by default?

### Garbage Collection and Object Availability

Reachable commits and blobs are durable within normal Git history. Unreachable
objects can be pruned by garbage collection, and reflog expiration can remove
the last convenient references to them.

Open questions:

- Should the history index store enough text to survive Git GC of unreachable
  objects?
- Should it store only metadata for unreachable objects unless explicitly
  archived?
- Should status report missing blobs for previously indexed history?
- Should an index rebuild drop missing unreachable content or mark it as
  unavailable?

### Privacy and Sensitive Data

Git history can contain secrets or private operational details that were later
deleted. A history index makes old text easier to find.

Mitigations to research:

- honor existing agent-practice-docs include/exclude config;
- allow explicit history excludes for paths or refs;
- do not index reflog by default;
- provide a history index purge command for local derived indexes;
- surface `history_contains_deleted_content=true` in status;
- consider integration with secret scanning before embedding text.

Open question: should semantic embeddings be considered sensitive derived data
when they encode deleted doc content?

### Embedding Cost and Staleness

Historical semantic search can be expensive because duplicate concepts appear
across many commits. It also risks ranking old semantic matches higher than
nearby exact current evidence.

Mitigations:

- unique chunk-hash embedding;
- lazy semantic indexing for history;
- explicit `--semantic` flag on history index;
- model metadata table separate from current `vec_meta`;
- cap per-doc or per-commit chunk counts;
- always show historical authority labels in results.

Open question: should history semantic search rank by unique chunk first and
then expand to snapshots, or rank every snapshot separately?

### Stale Truth Confusion

This is the main product risk. The extension exists to find old truth, but old
truth is dangerous when presented without context.

Mitigations:

- separate commands and MCP tools;
- mandatory `authority=historical` field;
- current-status comparison in every result where possible;
- warnings in text output;
- no automatic promotion of history hits into current docs;
- current agent-practice-docs search remains default for unqualified searches.

Open question: should MCP clients require an explicit `history_intent=true` or
similar parameter before returning historical body snippets?

## Next steps

Resolve the open design questions raised in Risks and Open Questions before any
implementation — notably the default ref scope, whether a first version indexes
full per-commit presence or only changed snapshots, how to bound index and
embedding cost, how to handle unreachable or force-pushed commits and garbage
collection, and how to handle privacy for deleted content. These are open items
that this research does not yet decide.

## Research Position

Agent Practice Docs should pursue Git-backed document history as a separate historical
retrieval subsystem if the product goal is to help agents reason about doc
evolution. The extension is a strong fit because agent-practice-docs already owns
markdown parsing, lifecycle metadata, SQLite FTS5, optional sqlite-vec semantic
retrieval, MCP/CLI surfaces, and governance boundaries.

The non-negotiable design constraint is authority separation. Historical search
should be useful as evidence and provenance, not as silent replacement for
current truth. That means separate table names, result types, commands, MCP
tools, and UI labels.

The durable source model should be Git object history. Reflog is valuable only
as an optional local supplement with explicit caveats. Blob and chunk dedupe are
central to keeping the index practical. Diff hunk indexing is important because
many user questions are about when claims were introduced or removed, not just
which old snapshot contained them.

## Conclusions

The research concludes that agent-practice-docs should pursue Git-backed document history
as a separate historical retrieval subsystem, with authority separation
(distinct tables, result types, commands, MCP tools, and labels) as the
non-negotiable constraint, a Git object-history backbone, reflog only as an
optional local supplement, and blob/chunk dedupe plus diff-hunk indexing as
central concerns. This position is stated in full in Research Position above and
remains conceptual rather than an implementation commitment.

## Sources Used

### Local repo sources

- `README.md` - agent-practice-docs purpose, CLI/MCP entry points, Agent Index convention,
  required metadata keys, schema skew warning, and hybrid search summary.
- `docs/architecture/agent-practice-docs-engine.md` - current retrieval architecture,
  semantic daemon behavior, governance engines, MCP/CLI parity, and lifecycle
  model defining dead statuses.
- `src/agent_practice_docs/indexer.py` - current markdown discovery, Agent Index and
  frontmatter parsing, stale derivation, graph edge construction, backend
  selection, and current `Index` shape.
- `src/agent_practice_docs/hybrid.py` - current FTS5 plus sqlite-vec backend schema,
  heading chunking, chunk hash dedupe, vector metadata, and score fusion.
- `src/agent_practice_docs/search.py` - current lifecycle-aware search result fields,
  status filters, stale/deprioritized handling, and result ordering.
- `src/agent_practice_docs/gitdiff.py` - current narrow Git diff helpers for base
  resolution and touched markdown files.
- `src/agent_practice_docs/server.py` - MCP tool set, lazy per-repo tools, freshness
  checks, reindex/status/search/show/check surfaces, and doc-retirer MCP shape.
- `src/agent_practice_docs/cli.py` - Typer CLI command groups and current search, show,
  reindex, index-health, cleanup, check, migration, and doc-retirer surfaces.
- `docs/research/2026-06-25-agent-memory-systems-and-agent-practice-docs-extension.md` -
  precedent for keeping non-current recall data in separate scoped tables while
  reusing agent-practice-docs's semantic primitives.

### External primary sources

- [Git reflog documentation](https://git-scm.com/docs/git-reflog) - reflog
  records local ref updates and supports show, list, expire, delete, and drop
  operations.
- [Git gc documentation](https://git-scm.com/docs/git-gc) - reflog expiration
  defaults and object pruning behavior relevant to non-durable local history.
- [Git log documentation](https://git-scm.com/docs/git-log) - commit traversal
  by parent links, revision ranges, path limiting, `--all`, `--follow`, and
  temporal filters.
- [Git pretty-formats documentation](https://git-scm.com/docs/pretty-formats) -
  structured commit fields such as commit hash, tree hash, parent hashes, author
  and committer metadata.
- [Git diff documentation](https://git-scm.com/docs/git-diff) - patch output,
  name/status output, diff status letters, path limiting, and pickaxe-style
  text change search.
- [Git ls-tree documentation](https://git-scm.com/docs/git-ls-tree) - listing
  contents of tree objects.
- [Git cat-file documentation](https://git-scm.com/docs/git-cat-file) -
  retrieving repository object contents and metadata.
- [Git rev-list documentation](https://git-scm.com/docs/git-rev-list) - commit
  object listing by reachability and parent traversal.
## What this does NOT establish

This research does not provide an implementation plan or a committed schema —
the proposed tables, commands, and MCP tools are explicitly conceptual — and it
does not decide that the feature will be built, nor does it benchmark its index
or embedding cost. It also does not cover a Series Engine Librarian
artifact-history feature, which is scoped here as intentionally broader and
separate from this agent-practice-docs extension.
