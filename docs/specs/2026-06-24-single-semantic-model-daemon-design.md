# Single Semantic Model Daemon Design

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** C1
- **Owner:** docgraph
- **Last_Verified:** 2026-06-25
- **Search_Terms:** semantic daemon, embedding broker, CUDA memory, MCP startup, idle unload

## Problem

Each docgraph Python process can load its own BGE-M3 CUDA model copy. That includes CLI commands, Codex MCP servers, Claude MCP servers, and repo-pinned plugin versions. A module-level singleton only protects one process, so parallel tools can exhaust an 8 GiB GPU even when they share the same disk model cache.

Read-only commands have also been able to trigger semantic indexing accidentally. In particular, `docgraph show` should not need an embedding model at all.

## Goals

- Keep at most one BGE-M3 model copy resident per user/device/model/protocol key for new docgraph processes.
- Unload the model after a configurable idle period.
- Avoid semantic model loads for read-only or lifecycle-only commands.
- Preserve lexical fallback when semantic embeddings are disabled or unavailable.
- Keep MCP startup deterministic and avoid eager semantic loading before a semantic search is requested.

## Non-Goals

- Sharing CUDA memory with old docgraph versions that do not know about the daemon.
- Remote daemon networking. The broker is local-only over a Unix domain socket.
- Multi-GPU scheduling beyond a single configured device key.

## Adversarial Review

- **Old installed plugins can still load duplicate models.** The daemon only governs docgraph versions that route through the broker. Operators must stop or upgrade older `docgraph-mcp` processes after installing this change.
- **The broker can become a serialization point.** That is acceptable for the current local agent workload because one shared GPU model is the limiting resource. The daemon should serialize or tightly bound embedding calls instead of allowing unbounded parallel CUDA work.
- **Readiness probes must not kill the daemon.** Startup checks open and close the Unix socket before sending protocol data. Empty connections must be treated as no-ops so the daemon remains available for the real request.
- **Daemon unavailability must degrade honestly.** Model load failure, CUDA OOM, or socket startup failure should produce lexical fallback with `embeddings_available=false`; protocol/type errors should remain visible in tests and diagnostics.

## Architecture

Docgraph adds a local embedding broker process. CLI and MCP processes call the broker for semantic embedding operations instead of importing and loading SentenceTransformers in every process.

The broker is started on demand and guarded by a file lock. The socket path is derived from user id, device, model id, pinned model revision, and protocol version. That key lets all compatible clients share one broker while preventing incompatible model/protocol mixes.

The broker owns the only CUDA model instance. It serializes model access, handles `embed_query` and `embed_documents` requests, and exits after `DOCGRAPH_EMBED_IDLE_TTL_SEC` seconds without active requests. Process exit is the primary unload path because it reliably releases the CUDA context.

## Configuration

- `DOCGRAPH_DISABLE_SEMANTIC=1`: keep current behavior and never load semantic embeddings.
- `DOCGRAPH_SEMANTIC_MODE=daemon|inproc|disabled`: choose daemon mode, legacy in-process mode, or semantic disabled mode.
- `DOCGRAPH_EMBED_IDLE_TTL_SEC`: idle seconds before the broker exits. Default: `300`.
- `DOCGRAPH_EMBED_DEVICE`: daemon device key, defaulting to the current CUDA/CPU choice.
- `DOCGRAPH_EMBED_SOCKET_DIR`: parent directory for the Unix socket and lock file.

The default mode for new docgraph processes is `daemon`, unless semantic embeddings are disabled.

## Read-Only Paths

Commands and tools that do not require vector search must use lexical/no-semantic indexing or direct file reads:

- `docgraph show`
- `docgraph neighbors`
- `docgraph graph`
- `docgraph status`
- `docgraph check`
- MCP `get_doc`
- MCP `doc_neighbors`
- MCP `list_issues_tool`
- MCP `status`

MCP `find_docs` may use semantic search through the broker when semantic mode is available. `reindex` should build the same default index used for search, but must not be required for lifecycle-only checks.

## Error Handling

If the broker cannot start, cannot load the model, or returns an unavailable response, docgraph falls back to lexical search and reports `embeddings_available=false`. Import errors and protocol errors are not silently treated as semantic unavailability; they must surface as failures in tests and diagnostics.

## Testing

- CLI read-only commands prove they call `build_index(..., semantic=False)` or avoid index loading.
- MCP lifecycle/read-only tools prove they do not trigger semantic index creation before semantic search.
- Daemon path tests prove two client calls share the same socket key and do not call the in-process loader in the caller.
- Idle behavior tests prove the daemon exits after the configured idle timeout when no requests are active.
- Existing semantic tests continue to run in `DOCGRAPH_SEMANTIC_MODE=inproc` where they intentionally exercise the model loader.

<!-- docgraph-retired
plan_id: dd20bd82ad54adaa8819a2a86c318c10156cda068c0c4c0237d6e42f5664d128
path: docs/specs/2026-06-24-single-semantic-model-daemon-design.md
action: retire_with_decision
replacement: docs/architecture/docgraph-engine.md
evidence: docs/architecture/docgraph-engine.md
-->
