---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [human, llm]
Surfaces: [cli, mcp]
---

# Index, search and wake up from private memory

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** You need to index explicit private memory sources, search them by scope or build a cited wake-up packet.

## Sub-features

- `feat.memory-reindex` (human, llm / cli, mcp) syncs declared read-only Markdown memory sources into an isolated profile state database.
- `feat.memory-search-show` (human, llm / cli, mcp) searches memory entries by scope and fetches a cited entry by ID.
- `feat.memory-wakeup` (human, llm / cli, mcp) builds a bounded, cited wake-up packet for a fresh session.
- `feat.memory-promote` (human, llm / cli, mcp) creates a read-only promotion plan and applies it only with its matching confirmation digest.

## How to get to it

Create an explicit private memory config file under `$mem_proof/memory.toml` inside a user-private directory (mode `0700` with non-world-writable ancestors such as `${XDG_RUNTIME_DIR:-$HOME/.cache}`), `chmod 600 "$mem_proof/memory.toml"`, then run `agent-practice-docs memory ... --memory-config "$mem_proof/memory.toml" --memory-profile demo` or pass the same arguments to the `agent_practice_docs_memory_*` MCP tools.

## Driving it

1. Write `$mem_proof/src/note.md` containing a unique keyword such as `cobalt-checklist` and write `$mem_proof/memory.toml` with `schema_version = 1`, `state_root = "$mem_proof/state"` and one `demo` profile source with `scope = "user"` and `root = "$mem_proof/src"`.
2. Run `agent-practice-docs memory reindex --memory-config "$mem_proof/memory.toml" --memory-profile demo`. Expect exit 0 with `"ok": true` and `"indexed_entries": 1`.
3. Run `agent-practice-docs memory status --memory-config "$mem_proof/memory.toml" --memory-profile demo`. Expect exit 0 with `"entry_count": 1`.
4. Run `agent-practice-docs memory search cobalt-checklist --scope user --memory-config "$mem_proof/memory.toml" --memory-profile demo`. Expect exit 0 and `results.hits[0].citation.entry_id` pointing at `note.md`.
5. Run `agent-practice-docs memory show <entry_id> --scope user --memory-config "$mem_proof/memory.toml" --memory-profile demo` and `agent-practice-docs memory wakeup --scope user --memory-config "$mem_proof/memory.toml" --memory-profile demo`. Expect exit 0 with the note text and cited wake-up packet.

## Gotchas

Memory configuration requires mode `0600` and rejects any ancestor writable by another user, so do not place `memory.toml` under `/tmp` or `/var/tmp`. Memory commands never discover ambient user directories and never modify source files. Pass `--scope user` to `memory show` when fetching a user-scoped entry.
