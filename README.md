# docgraph

Queryable graph + lexical search over a repo's markdown, exposed as an MCP server and a CLI.

## Install

```bash
uvx docgraph-mcp@<tag>
```

## Entry points

| Command | Purpose |
|---|---|
| `docgraph` | CLI (search, neighbors, show, graph, check) |
| `docgraph-mcp` | FastMCP server (MCP protocol over stdio) |

## Agent Index convention

Each markdown document may include an `## Agent Index` section that declares metadata about that document. The section is a bullet list of `**Key:** value` items.

### Required keys

| Key | Values |
|---|---|
| `kind` | `architecture`, `spec`, `plan`, `process`, `research`, `runbook`, `archive` |
| `status` | `active`, `draft`, `partial`, `built`, `implemented`, `stale`, `retired`, `superseded`, `abandoned` |

### Optional keys

| Key | Notes |
|---|---|
| `level` | `I0`, `I1`, `I2`, `C1`, `C2` |
| `search_terms` | comma-separated additional terms |
| `last_verified` | ISO date (`YYYY-MM-DD`) |
| `owner` | free-form owner/team string |

### schema_version skew warning

The `docgraph.toml` at the repo root carries a `schema_version` integer that must match the tool's built-in `SCHEMA_VERSION`. If they differ, `docgraph check` emits a `schema_skew` error. Keep `schema_version = 1` unless a migration note instructs otherwise.

### Example

```markdown
## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** I2
- **Owner:** platform
- **Last verified:** 2026-06-23
- **Search terms:** docgraph, graph, index
```

## Usage

```bash
# Check the repo for issues (errors block exit 1 under --strict)
docgraph check --strict --repo .

# Search for documents
docgraph search "graph indexer"

# Show a document's metadata
docgraph show docs/specs/0001-self.md

# Export the full graph
docgraph graph --format json
```

## Hybrid Search (optional)

Install the `[semantic]` extra to enable BM25 + dense-vector fusion:

```bash
uv sync --extra semantic
# or for end users:
pip install "docgraph-mcp[semantic]"
```

When the extra is present, `docgraph` automatically uses `HybridBackend`:
- Documents are chunked at heading boundaries (max 1024 tokens per chunk).
- Chunks are embedded with `BAAI/bge-m3` (1024-dim, fp16, CUDA if available).
- Queries run BM25 (FTS5) AND vector KNN (sqlite-vec), fused with normalized-weighted scoring (α=0.5).
- On CUDA OOM, encoding falls back to CPU automatically.
- Incremental re-index: only changed chunks are re-embedded.

Without the extra, `docgraph` falls back to pure BM25 (no behaviour change).
