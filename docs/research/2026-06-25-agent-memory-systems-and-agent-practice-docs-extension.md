---
Status: active
Owner: CT
Created: 2026-06-25
Last verified: 2026-12-15
Kind: research
Level: I1
---

# Agent Memory Systems and agent-practice-docs Extension Research

This survey predates the V1 implementation. Current usage is in [scoped memory](../features/scoped-memory.md). Its configured sources, scoped recall and evidence-backed promotion now have CLI and MCP entry points.

## Agent Index

- **Kind:** research
- **Level:** I1
- **Status:** active
- **Read when:** designing session-memory support for Agent Practice Docs, deciding
  how agents should use memory, separating user preference memory from repo
  memory, or comparing agent-practice-docs to memsearch, MemPalace, Codex memories, and
  third-party memory systems.
- **Do not read when:** looking for current repo truth or standing workflow
  rules. Read `AGENT-PRACTICE-DOCS.md` and governed process docs first.
- **Search terms:** session memory, auto memory, Codex memories, Claude Code
  MEMORY.md, memsearch, MemPalace, Basic Memory, Mem0, Zep, Letta, LangGraph,
  Cline Memory Bank, user memory, repo memory, cross-container memory,
  promote memory to doc.

## Goal

Determine whether and how Agent Practice Docs should add a second memory layer for
agent/session memory alongside its existing repo-doc retrieval, and how to
separate cross-repo user-preference memory from repo-bound memory. This research
is intended to unblock the design of an agent-practice-docs memory extension; the full
framing is in Research Question below.

## Research Question

Agent Practice Docs already owns repo documentation retrieval and governance:
markdown docs become a queryable graph, hybrid retrieval uses SQLite FTS5 plus
sqlite-vec semantic search, and governed docs carry lifecycle metadata.

The proposed extension is a second memory layer for agent/session memory:

- index Claude Code `MEMORY.md`-style session memories;
- add Codex memory awareness;
- expose memory-specific CLI/MCP tools and skills;
- reuse agent-practice-docs's existing embedding and retrieval core where appropriate;
- allow an agent to promote an ephemeral memory into a governed repo doc.

The main design pressure is scope separation: user preference memory should
travel across repos and containers, while repo memory should stay bound to the
repo unless explicitly promoted into governed documentation.

## Method

The research inspected the current Agent Practice Docs source (embedding, chunking,
hybrid retrieval, indexer, and config modules) to establish the reusable
semantic core, and observed a local Claude Code auto-memory directory for shape.
It then surveyed the public documentation of external memory and agent systems,
including Claude Code, Codex, memsearch, MemPalace, Basic Memory, Mem0, Zep,
Letta, LangGraph, and Cline, for reusable patterns. These findings are recorded
in Local agent-practice-docs Facts, Current Memory Inputs, and External Patterns.

## Local agent-practice-docs Facts

The reusable semantic core is real, but the existing doc index is doc-specific:

- `src/agent_practice_docs/embed.py` owns BAAI/bge-m3 embedding, GPU/CPU selection,
  daemon mode, and graceful disablement.
- `src/agent_practice_docs/embed_daemon.py` owns the local singleton embedding broker.
- `src/agent_practice_docs/chunk.py` owns markdown-aware heading and paragraph chunking.
- `src/agent_practice_docs/backend.py` owns SQLite FTS5 search helpers such as safe FTS
  query construction.
- `src/agent_practice_docs/hybrid.py` combines FTS5 and sqlite-vec, but its schema is
  named around docs: `docs`, `chunk_meta`, `chunks_vec`, and `vec_meta`.
- `src/agent_practice_docs/indexer.py` discovers markdown docs, parses `Agent Index`
  metadata, builds `Node` objects, and chooses lexical or hybrid backends.
- `src/agent_practice_docs/config.py` currently excludes `.claude/**`, `.codex/**`,
  `.cursor/**`, `.agent-practice-docs/**`, `skills/**`, `prompts/**`, and related tool
  state from the doc index by default.

Current code uses normalized weighted BM25/vector fusion, not RRF. Older
memories that describe agent-practice-docs as using RRF or `bge-small` are stale against
the current implementation.

## Current Memory Inputs

The local Claude Code auto-memory example is:

```text
/home/local-contributor/.claude/projects/-workspaces-agentic-docs-maintainer/memory/
```

Observed shape:

- `MEMORY.md` is a concise hand-maintained index.
- Topic files are markdown files, usually one fact each.
- Frontmatter includes `name`, `description`, and nested `metadata` with
  `node_type: memory`, `type`, and `originSessionId`.
- Types observed include `user`, `feedback`, `project`, and `reference`.
- Memories may be stale. They are useful recall hints, not current truth.

Design notes supplied with this research request, such as "use uv", "degrade
GPU features to CPU", "owner gates design forks in prose", and
"workflow-first", are examples of cross-repo user preference memory. They are
included here as design inputs, not as a new standing instruction layer for
this repo.

## Evidence

The evidence for this research is the local code inspection recorded in Local
agent-practice-docs Facts and Current Memory Inputs, together with the external-system
survey in External Patterns below. Each External Patterns subsection carries
source links to the documentation it draws from.

## External Patterns

### Claude Code Auto Memory

Claude Code now documents project auto memory at
`~/.claude/projects/<project>/memory/`, with `MEMORY.md` as the startup index
and topic files loaded on demand. The docs say all worktrees and subdirectories
within the same git repo share one auto-memory directory, but files are local
to the machine and are not shared across machines or cloud environments.

Useful patterns:

- small startup index, deeper topic files on demand;
- plain markdown users can inspect and edit;
- repo-derived memory root so worktrees share context;
- explicit `/memory` audit surface;
- memory is local by default.

Limits for agent-practice-docs:

- Claude auto memory is project-scoped, not cross-container by itself;
- nested YAML frontmatter needs a real YAML parser, not agent-practice-docs's current
  shallow metadata parser;
- raw auto memory must not become governed repo truth without evidence.

Source: [Claude Code memory](https://docs.anthropic.com/en/docs/claude-code/memory).

### Claude Code Scopes and Subagent Memory

Claude Code settings distinguish managed, user, project, and local scopes.
User scope applies across projects; project scope is checked into the repo;
local scope is personal to one repo and not shared. Claude subagents also have
persistent memory scopes:

- `user`: `~/.claude/agent-memory/<agent>/`
- `project`: `.claude/agent-memory/<agent>/`
- `local`: `.claude/agent-memory-local/<agent>/`

Useful patterns:

- explicit scope names rather than implicit path magic;
- project-scoped knowledge can be version-controlled;
- local scope handles machine-specific or private project context;
- subagents are told to consult and update their own memory.

Source: [Claude Code settings](https://docs.anthropic.com/en/docs/claude-code/settings),
[Claude Code subagents](https://docs.anthropic.com/en/docs/claude-code/sub-agents).

### Codex Memories, AGENTS.md, Skills, and Hooks

Codex has several persistent-context surfaces that must be treated separately:

- `AGENTS.md` is durable instruction/context. Codex loads global guidance from
  `~/.codex/AGENTS.md` or `~/.codex/AGENTS.override.md`, then walks from repo
  root to current directory and loads project `AGENTS.md` or override files.
  Later, closer files override broader guidance in the concatenated prompt.
- Codex memories are an opt-in local recall layer. When enabled, Codex stores
  generated memory state under `~/.codex/memories/`, can use `/memories` for
  per-thread control, skips active or short-lived sessions, redacts secrets
  from generated fields, and treats memory as helpful recall rather than the
  required place for team guidance.
- Codex skills are reusable task workflows. They use progressive disclosure:
  descriptions are listed up front, full `SKILL.md` content is loaded only
  when selected. User skills can live under `$HOME/.agents/skills`; repo skills
  can live under `.agents/skills` along the path to the repo root.
- Codex hooks can run on lifecycle events including `SessionStart`,
  `UserPromptSubmit`, `PreCompact`, `PostCompact`, `Stop`, `SubagentStart`,
  and `SubagentStop`. The official docs explicitly list automatic persistent
  memory summarization as a hook use case.
- Codex subagents can be custom TOML files in `~/.codex/agents/` or
  `.codex/agents/`, and can carry different configuration, MCP servers, skills,
  and sandbox defaults.

Useful patterns:

- separate "rules/instructions" from generated "memories";
- global user guidance is not repo guidance;
- project guidance is versioned and reviewable;
- generated memory is stored under user home and should be inspected before
  sharing;
- hooks are the right surface for capture, but should be opt-in and trusted;
- `CODEX_HOME` can deliberately switch profiles, which is useful for
  automation users or isolated memory experiments.

Sources: [Codex AGENTS.md](https://developers.openai.com/codex/guides/agents-md),
[Codex memories](https://developers.openai.com/codex/memories),
[Codex hooks](https://developers.openai.com/codex/hooks),
[Codex skills](https://developers.openai.com/codex/skills),
[Codex subagents](https://developers.openai.com/codex/subagents).

### memsearch

memsearch is a markdown-first memory layer for coding agents. Its docs describe
plugins for Claude Code, Codex CLI, OpenClaw, and OpenCode; a common markdown
memory format; Milvus as a rebuildable derived index; hybrid dense/BM25 search
with RRF; SHA-256 chunk deduplication; file watching; compaction; and
three-layer progressive disclosure: search snippets, expand sections, then
drill into transcripts.

Useful patterns:

- markdown is the source of truth, vector store is rebuildable;
- memory can be shared across multiple agent tools through one file format;
- per-project collections provide isolation by default;
- progressive disclosure keeps startup context small;
- content hashes avoid re-embedding unchanged chunks.

Do not copy directly:

- Milvus backend; agent-practice-docs already uses sqlite-vec and FTS5;
- automatic capture as the first milestone;
- compaction that rewrites truth without agent-practice-docs provenance.

Sources: [memsearch overview](https://zilliztech.github.io/memsearch/),
[memsearch architecture](https://zilliztech.github.io/memsearch/architecture/).

### MemPalace

MemPalace is a local-first memory system organized around a palace metaphor:
wings, rooms, halls, closets, and drawers. The useful technical idea is not the
metaphor itself, but scope-aware metadata filtering plus verbatim storage.
Drawers hold original text chunks. Wing and room identifiers act as predictable
metadata filters. The memory stack uses progressive disclosure:

- L0 identity, small and always loaded;
- L1 essential story, bounded startup context;
- L2 room recall, filtered on demand;
- L3 deep semantic search.

MemPalace also documents auto-save hooks for Claude Code and Codex that ask the
AI to save every N messages and before compaction.

Useful patterns:

- store raw/verbatim memory before summarizing;
- put identity/user preference context in a very small always-on layer;
- use metadata filters for project/person/topic scope;
- defer deep search until explicitly useful.

Do not copy directly:

- ChromaDB backend;
- a second knowledge graph beside agent-practice-docs's governed graph;
- lossy compression as a V1 default;
- automatic hooks as the default capture path.

Sources: [MemPalace palace](https://mempalaceofficial.com/concepts/the-palace.html),
[MemPalace memory stack](https://mempalaceofficial.com/concepts/memory-stack.html),
[MemPalace hooks](https://mempalaceofficial.com/guide/hooks.html).

### Basic Memory

Basic Memory is a markdown-backed personal knowledge system exposed over MCP.
It emphasizes plain markdown, semantic graph-style connections, local mode,
cloud sync, and integrations with Claude Code, Codex, Cursor, VS Code, Obsidian,
and other clients. Its Claude Code guide explicitly frames `CLAUDE.md` as "how
to work here" and Basic Memory as evolving knowledge such as decisions,
architecture notes, research, meeting notes, and cross-tool context.

Useful patterns:

- human-readable markdown as durable memory;
- local-first with optional cloud sync for cross-device/container memory;
- MCP tools plus skills that teach agents how to write useful memory;
- separate note-taking/knowledge from static instruction files;
- memory lifecycle skills such as reflection, defragmentation, schema, and
  archive-never-delete.

Do not copy directly:

- a broad personal knowledge manager as V1 scope;
- cloud dependency for agent-practice-docs memory;
- graph semantics that conflict with agent-practice-docs governance.

Sources: [Basic Memory overview](https://docs.basicmemory.com/),
[Basic Memory Claude Code integration](https://docs.basicmemory.com/integrations/claude-code/),
[Basic Memory skills](https://github.com/basicmachines-co/basic-memory-skills).

### Mem0

Mem0 provides memory APIs, open source and hosted modes, and distinguishes user,
agent, and session memory. Its README describes multi-level memory, hybrid
retrieval signals, entity linking, temporal reasoning, and a pattern where
retrieved user memories are inserted into the system prompt before generating
the response, followed by adding new messages to memory.

Useful patterns:

- explicit user/session/agent memory categories;
- retrieve first, generate second, then write memory;
- temporal reasoning and entity linking matter for stale facts;
- managed service and self-hosting are separate deployment choices.

Do not copy directly:

- LLM-driven extraction as the only source of truth;
- hosted service assumptions;
- memory overwrites without inspectable provenance.

Sources: [Mem0 docs](https://docs.mem0.ai/platform/overview),
[Mem0 GitHub](https://github.com/mem0ai/mem0).

### Zep

Zep models sessions under users. Messages are added to a session, but the
derived knowledge graph is user-level: memory retrieval for one session can use
facts derived from any session for that user. Zep also supports group graphs for
non-user-specific memory such as product or organization knowledge.

Useful patterns:

- session is an interaction container, not the memory ownership boundary;
- user graph supports cross-session recall;
- group graph is the pattern for shared non-user memory;
- combine long-term memory context with the last few raw messages because
  ingestion may lag.

Do not copy directly:

- making all repo facts part of a user graph;
- hiding memory derivation behind opaque context strings;
- cloud-only assumptions.

Sources: [Zep memory](https://help.getzep.com/v2/memory),
[Zep sessions](https://help.getzep.com/v2/sessions),
[Zep groups](https://help.getzep.com/v2/groups).

### Letta

Letta's memory blocks are typed context blocks with labels, descriptions,
values, and character limits. Common blocks include `human` for the user and
`persona` for the agent. Blocks can be read-only, shared between agents, or
attached/detached from an agent.

Useful patterns:

- memory needs a description telling the agent how to read/write it;
- user memory and agent persona memory are different blocks;
- read-only shared blocks are safer for organizational policy or repo facts;
- limits are part of the memory contract.

Do not copy directly:

- always-in-context large blocks for repo memory;
- agent self-concept as a repo memory concern.

Source: [Letta memory blocks](https://docs.letta.com/guides/core-concepts/memory/memory-blocks/).

### LangGraph and LangMem

LangGraph long-term memory stores JSON documents under custom namespaces and
keys. Namespaces commonly include user IDs, organization IDs, application
contexts, or other labels. Cross-namespace search is supported through filters.

Useful patterns:

- namespace is a first-class memory boundary;
- namespace tuples can encode owner, repo, agent, and context;
- structured metadata plus semantic search is more controllable than one flat
  memory pile.

Source: [LangGraph long-term memory](https://docs.langchain.com/oss/python/langchain/long-term-memory).

### Cline Memory Bank

Cline's Memory Bank is a repo-local markdown documentation pattern with
structured files such as `projectbrief.md`, `productContext.md`,
`activeContext.md`, `systemPatterns.md`, `techContext.md`, and `progress.md`.
The workflow is manual and documentation-first: read memory bank before work,
update it after significant milestones, and use it to resume after context
resets.

Useful patterns:

- repo memory can be ordinary markdown docs;
- active context and progress are separate from stable architecture;
- context reset is handled by read/update discipline, not hidden model memory.

Limits for agent-practice-docs:

- it can become an ungoverned parallel doc system if not reconciled with
  agent-practice-docs lifecycle and checks.

Source: [Cline Memory Bank](https://docs.cline.bot/best-practices/memory-bank).

### Devin/Cascade and Windsurf Rules/Memories

The current Devin/Cascade documentation separates autogenerated memories from
explicit rules. Memories are workspace-associated and local. Rules can be
global, workspace, `AGENTS.md`-derived, or system-level, with activation modes
such as always-on, model decision, glob, and manual.

Useful patterns:

- generated memories and explicit rules are different surfaces;
- activation mode controls context cost;
- global rules are short and always-on;
- workspace rules can be file-glob scoped.

Source: [Cascade memories and rules](https://docs.devin.ai/desktop/cascade/memories).

### MCP Knowledge Graph Memory Server

The reference MCP memory server is a basic local knowledge graph with entities,
relations, and observations. It is useful as a simple illustration of MCP
memory tools and resources, but the upstream repository frames reference
servers as examples rather than production-ready systems.

Useful patterns:

- observations should be atomic and independently add/removeable;
- memory should expose both query tools and readable resources;
- simple entity/relation tools can work for user facts.

Limits for agent-practice-docs:

- full-graph reads do not scale;
- no semantic core reuse;
- JSON graph memory is not a substitute for governed repo docs.

Sources: [MCP memory server](https://github.com/modelcontextprotocol/servers/tree/main/src/memory),
[MCP reference servers](https://github.com/modelcontextprotocol/servers).

## Cross-Repo User Memory vs Repo Memory

The strongest pattern across systems is scope-first design. Storage, retrieval,
and write permissions should all carry a scope label before ranking starts.

Recommended agent-practice-docs memory scopes:

| Scope | Owner | Default storage | Shared? | Examples | Authority |
|---|---|---|---|---|---|
| `user` | human user | `~/.agent-practice-docs/memory/users/<user-id>/` or configured external root | Across repos and containers only when mounted/synced | style preferences, preferred package managers, "ask in prose" | Preference hint only |
| `repo` | current repo | user-home repo memory keyed by repo ID, plus imported Claude/Codex project memory roots | Across worktrees; cross-container only when mounted/synced | recent session notes, repo pitfalls, unpromoted decisions | Recall hint only |
| `repo-local` | current repo + current machine/container | `.agent-practice-docs/memory-local/` or configured local root, gitignored | No | machine paths, local services, ports, GPU quirks | Local hint only |
| `team` | org/team | configured shared root or MCP backend | Across users if explicitly configured | team conventions, shared research | Depends on governance |
| `doc` | repo docs | `docs/**` governed by agent-practice-docs | Version-controlled | architecture, specs, runbooks, decisions | Governed repo truth |

For V1, `user`, `repo`, and `doc` are enough. `repo-local` can be modeled as a
metadata flag. `team` should wait until shared auth and governance exist.

### Namespace Key

Every memory row should include:

- `scope_kind`: `user`, `repo`, `repo-local`, `team`, or `doc-derived`;
- `scope_id`: stable ID within that scope;
- `owner_id`: human or automation identity when known;
- `repo_id`: stable repo fingerprint for repo-scoped memory;
- `source_kind`: Claude auto memory, Codex memory, agent-practice-docs memory, imported
  transcript, manual note, hook capture;
- `source_path` or `source_uri`;
- `content_hash`;
- `memory_type`: user, feedback, project, reference, decision, event,
  preference, pitfall, etc.;
- `trust_level`: raw, extracted, verified, promoted;
- `visibility`: private, local, shared, governed;
- `promoted_to`, `promoted_at`, `evidence_paths`;
- `created_at`, `updated_at`, `last_seen_at`, `last_verified_at`;
- `expires_at` or `stale_after` for operational facts.

### Storage Recommendation

Use one semantic component and one memory schema, but never one unscoped
memory pile.

Recommended physical layout:

- same agent-practice-docs package and embedding daemon;
- separate SQLite tables for memory, not the existing `docs` FTS table;
- same SQLite database is acceptable if table names are namespaced
  (`memory_entries`, `memory_fts`, `memory_chunk_meta`,
  `memory_chunks_vec`, `memory_vec_meta`);
- all searches must include scope filters before presenting results;
- generated indexes are rebuildable from markdown or captured source files.

This gives shared GPU/CPU embedding without creating a parallel semantic stack,
while preventing raw memory from becoming a doc node by accident.

### Repo ID

Use a stable repo key that survives worktrees and container path changes:

1. canonical git remote URL plus repo root-relative project marker when
   available;
2. fallback to git root path hash when no remote exists;
3. include an override in config for unusual monorepos or private forks.

Do not use only an absolute filesystem path. Container paths are unstable.

### Cross-Container User Memory

Cross-container user memory cannot depend on container-local home directories.
The practical options are:

- mount a user memory directory into every container, e.g.
  `AGENT_PRACTICE_DOCS_USER_MEMORY_ROOT=/workspace-user-memory/agent-practice-docs`;
- point agent-practice-docs at a host-synced markdown store such as Basic Memory local
  files;
- use a remote MCP memory backend only when explicitly configured;
- allow `AGENT_PRACTICE_DOCS_MEMORY_PROFILE` or equivalent to switch user profiles for
  automation.

Repo memory should not automatically follow the user into unrelated repos.
User memory can be searched broadly, but repo memory must require a current
repo key match or an explicit cross-repo query.

## Agent Use Model

Agents should use memory through a bounded, cited recall contract.

Startup:

1. Read `AGENT-PRACTICE-DOCS.md` and governed repo context first.
2. Load a small user preference packet from `user` memory.
3. Load a small repo wakeup packet from `repo` memory for the current repo.
4. Label both packets as memory hints, not authoritative truth.

During work:

1. Search memory only when relevant.
2. Filter by scope before ranking.
3. Show memory citations: `memory_id`, source, scope, type, age, and
   promoted status.
4. Open the full memory before relying on exact wording.
5. Verify repo facts against code, docs, tests, or user confirmation.

For subagents:

- do not inject the full memory corpus;
- pass a compact memory packet with citations;
- give read-only memory search/show access by default;
- let specialized memory-maintainer agents write memory only through explicit
  workflows;
- keep promotion authority with the main agent or a dedicated promoter.

Conflict rules:

1. Explicit user prompt for the current turn wins over memory.
2. System/developer instructions and tool policies are not memory and remain
   above memory.
3. Governed agent-practice-docs docs beat raw repo memory.
4. Repo instructions beat cross-repo user preferences when they conflict.
5. User preferences can shape style and workflow only when they do not conflict
   with repo rules or current prompts.
6. Raw memory never establishes architecture, policy, or durable decisions.

## Promotion to Governed Docs

Promotion is the trust boundary between memory and agent-practice-docs.

Recommended flow:

1. `memory_promote_plan` selects a memory by ID/path and proposes destination,
   kind, status, level, and metadata.
2. The plan names required evidence. Memory alone is not enough for `active`
   architecture or process truth.
3. If no evidence exists, promotion can create a `draft` research/spec/context
   note but not active architecture.
4. `memory_promote_apply` writes only repo-relative docs through path safety.
5. Run reindex and `agent-practice-docs check`; strict mode is required before treating
   the promoted doc as durable truth.
6. Store reverse metadata on the memory: `promoted_to`, `promoted_at`,
   `content_hash`, and evidence links.

Default mapping:

- `user` or `feedback` memory: usually stays in user memory; promote to repo
  docs only when it is a repo-specific preference or process decision.
- `project` memory: promote to `docs/context/**`, `docs/specs/**`,
  `docs/process/**`, or `docs/runbooks/**` depending on evidence and scope.
- `reference` memory: promote to `docs/research/**` unless it is already
  verified architecture or process.
- architecture claims: require code, tests, existing docs, or explicit owner
  decision evidence.

## Conclusions

The research concludes that agent-practice-docs should build memory as a scoped recall
layer over its existing semantic core, sharing the embedding daemon and chunking
but using separate, scope-filtered memory tables rather than a flat memory pile
or a second graph engine. It identifies promotion as the only path from raw
memory into governed docs. The full synthesis is stated in Recommendation.

## Proposed agent-practice-docs V1

V1 should be small and sharp:

- index existing Claude Code and Codex memory files as read-only sources;
- expose memory search/show/status/reindex;
- expose memory wakeup with small cited packets;
- expose promotion plan/apply;
- reuse `embed.py`, `embed_daemon.py`, `chunk.py`, FTS helper code, and server
  lazy-loading patterns;
- add memory-specific parser, schema, backend, search, and promotion modules;
- do not auto-capture conversations yet;
- do not build a second graph engine;
- do not write to user or repo memory automatically except through explicit
  commands.

Suggested CLI/MCP shape:

- `agent-practice-docs memory status`
- `agent-practice-docs memory reindex`
- `agent-practice-docs memory search <query> --scope user|repo|all`
- `agent-practice-docs memory show <id>`
- `agent-practice-docs memory wakeup --repo --user`
- `agent-practice-docs memory promote plan <id>`
- `agent-practice-docs memory promote apply <plan>`

MCP equivalents should be named explicitly, e.g. `agent_practice_docs_memory_search`,
`agent_practice_docs_memory_show`, `agent_practice_docs_memory_wakeup`,
`agent_practice_docs_memory_promote_plan`, and `agent_practice_docs_memory_promote_apply`.

## Next steps

The proposed V1 (see Proposed agent-practice-docs V1) is to index existing Claude Code and
Codex memory files as read-only sources, expose memory
status/reindex/search/show/wakeup plus promotion plan/apply, and reuse the
existing embedding, chunking, and FTS code. V1 explicitly excludes automatic
conversation capture, a second graph engine, and any automatic writes to memory
outside explicit commands. Open Questions below lists the design decisions still
to be resolved.

## Open Questions

- Should V1 import Codex generated memory files directly, or treat Codex memory
  as an external user memory source that agent-practice-docs can cite but not parse until
  the file format stabilizes?
- Should user memory be keyed by an explicit profile name rather than OS user,
  to support automation users and shared dev containers?
- Should repo memory default to user-home storage keyed by repo ID, or
  repo-local `.agent-practice-docs/memory-local/` storage with an explicit mount for
  cross-container persistence?
- How much evidence is enough to promote a memory to `active` process docs
  versus `draft` research/context?

## What this does NOT establish

This document is a design survey and recommendation; it does not deliver an
implementation, benchmarks, or a committed decision, and the choices flagged in
Open Questions remain unresolved. The indexed memory content it describes is
treated as recall hints rather than verified repo truth, and nothing here
establishes architecture or policy without the evidence-based promotion flow it
proposes.

## Recommendation

Build agent-practice-docs memory as a scoped recall layer over the existing semantic core:

- shared embedding daemon and chunking;
- separate memory tables and namespaces;
- user and repo scopes as first-class filters;
- memory wakeup plus targeted search;
- raw/verbatim storage where possible;
- promotion as the only path from memory into governed docs.

This borrows the best proven patterns: Claude/Codex scope separation,
memsearch's markdown-first rebuildable index, MemPalace's bounded wakeup stack,
Basic Memory's local-first optional sync, Mem0/Zep/Letta's explicit memory
categories, LangGraph's namespaces, and Cline's repo-local documentation
discipline. It avoids the main failure mode: a flat, hidden memory pile that
silently overrides repo truth.
