<!-- docgraph: ignore -->

# docgraph

Queryable graph + lexical search over a repo's markdown, exposed as an MCP server and a CLI.

## Install

Install the local semantic CLI and auto-reinstall plugins into whichever host
CLIs are present on `PATH` (`claude`, `codex`, or both):

```bash
make install
```

Repo-pinned installs are for refs that already exist on the remote. The
installer validates the ref before installing so it cannot install a plugin
that points at an unpublished tag. The `v0.5.4` examples below are release
examples; run the ref check before using them:

```bash
make install-repo DOCGRAPH_REPO_REF=v0.5.4
```

Before publishing docs or manifests for a new pinned ref, publish the tag and
verify it without installing anything:

```bash
make repo-ref-check DOCGRAPH_REPO_REF=v0.5.4
```

Both targets delegate to `./install.sh`. The shell installer defaults to the
repo-pinned mode, and `make install` selects local mode:

```bash
./install.sh repo
./install.sh local
```

Use `DOCGRAPH_REPO_REF` to pin a different published semver tag or full
40-character commit SHA:

```bash
make install-repo DOCGRAPH_REPO_REF=v0.5.4
./install.sh repo --ref v0.5.4
```

Use `./install.sh repo --dry-run --skip-ref-check` only for offline command
preview. Release checks should validate the remote ref.

Use host-specific targets when you do not want auto-detection:

```bash
make install-codex-plugin-local
make install-claude-plugin-repo DOCGRAPH_REPO_REF=v0.5.4
```

For one-off execution without installing a tool:

```bash
uvx --from "docgraph-mcp[semantic] @ git+https://github.com/sengine-team/docgraph-mcp@v0.5.4" docgraph --help
```

The MCP server entry point is installed the same way:

```bash
uvx --from "docgraph-mcp[semantic] @ git+https://github.com/sengine-team/docgraph-mcp@v0.5.4" docgraph-mcp
```

The root Codex and Claude manifests both declare the semantic MCP server. Local
host installs should still use `make install`, host-specific `make install-*`
targets, or `./install.sh`; those commands generate minimal `dist/claude-*` and
`dist/codex-*` marketplace artifacts with local checkout MCP bindings so
development installs do not depend on a published tag or copy the whole repo.
The MCP server initializes lazily after the host handshake, and generated plugin
manifests include extended startup/tool timeouts for first semantic indexing work.
Local and client plugin MCP entries name an installed console script by absolute
path — `<checkout>/.venv/bin/docgraph-mcp` for local, the uv tool bin directory
for client — and pass no arguments. The checkout is still what executes, because
`.venv` holds an editable install of it; the semantic stack comes from the
`semantic` dependency group, which `dev` includes, so any `uv sync` or `uv run`
already installs it. Naming the script rather than `uv run` keeps uv out of the
running server: every live uv process holds a shared lock on the uv cache, which
blocks `uv cache prune` for as long as the editor session stays open. Repo-pinned
entries still launch through `uvx`, because that is where a consumer's version
pin lives.

To verify generated local MCP startup without a host reload:

```bash
make mcp-startup-smoke
```

That target uses a temporary fixture repo and disables semantic embeddings so
startup checks stay deterministic. To dogfood the generated local MCP manifests
against this checkout with semantic indexing enabled:

```bash
make mcp-dogfood
```

## Entry points

| Command | Purpose |
|---|---|
| `docgraph` | CLI (search, neighbors, show, graph, check) |
| `docgraph-mcp` | FastMCP server (MCP protocol over stdio) |

## Use DocGraph with Superpowers

Opt in separately for each repository. Install Superpowers if your host does
not already have it. In Claude Code, run
`/plugin install superpowers@claude-plugins-official`. In the Codex app, open
Plugins and add Superpowers. In the Codex CLI, run `/plugins`, search for
Superpowers, and select **Install Plugin**.
[Superpowers installation](https://github.com/obra/superpowers#installation)

Use the [installation instructions](#install) to connect DocGraph through MCP
or put the `docgraph` CLI on `PATH`. Then copy the block below into the project instructions that
your host loads. Keep the existing instructions. Set the spec and plan
directories in the block to match your repository.

- **Codex.** Add the block to the root `AGENTS.md`. If `AGENTS.override.md` is
  active at the root, add it there. Instructions closer to the working
  directory can override root guidance. [Codex project instructions](https://learn.chatgpt.com/docs/agent-configuration/agents-md)

- **Claude Code.** Add the block to the root `CLAUDE.md` or import the shared
  instructions with `@AGENTS.md`. If `CLAUDE.md` already links to `AGENTS.md`,
  edit the shared file once. Claude's default automatic `AGENTS.md` discovery
  depends on whether Claude-specific instructions are present. [Claude Code project instructions](https://code.claude.com/docs/en/memory)

```markdown
## Superpowers in this repository

- At the start of Superpowers brainstorming and writing-plans, use DocGraph to
  retrieve the task's project context before proposing a design or drafting a
  plan. Discover deferred MCP tools through the host, then call
  docgraph_search with the task topic, limit=3, view="compact", and the
  repository root as repo. Read relevant current results and follow their
  links. Use repo instructions and the working tree as the authority.
- If MCP search is unavailable or fails, check whether the CLI is available.
  If it is, run docgraph search --repo . --limit 3 -- "<task topic>" from the
  repository root. If neither search is usable or returns useful
  context, inspect the local files with the host's file search. Say which
  fallback you used. An empty search result can miss existing docs.
- Follow DOCGRAPH.md if present. Read docs/context/current-state.md if it
  exists, and docs/context/intent-map.md when the task concerns project
  direction. Continue with the available project files when these are absent.
  During discovery, leave missing context files uncreated.
- Save approved designs and implementation plans in docs/specs/ and
  docs/plans/, respectively. Follow the repository's templates and metadata
  rules where present. Keep the stock Superpowers approval and review steps.
  If a project names an optional writing or review companion and the host
  cannot load it, report that gap and continue with the stock review steps.
- After writing a spec or plan in a DocGraph project, run docgraph_check
  with strict=true and the repository root as repo, or run
  docgraph check --strict --summary --repo . when MCP is unavailable.
  Report a failed or unavailable check explicitly. Honor any additional
  indexing and validation steps required by the repository.
```

Start a fresh session at the repository root. Make a normal Superpowers
request, such as “Use Superpowers to design a quiet mode for this CLI.” Then
check the tool trace for the search or fallback. Check the saved document
paths. Remove the instruction block to opt out.

Project instructions override Superpowers default skill instructions. The
agent interprets the block and decides when to call tools. This integration
supplies no guaranteed per-skill callbacks. DocGraph's separate host
completion hook runs at session events and has its own setup.
[Superpowers instruction precedence](https://github.com/obra/superpowers/blob/main/skills/using-superpowers/SKILL.md#user-instructions)

## Agent Index convention

Each markdown document may include an `## Agent Index` section that declares metadata about that document. The section is a bullet list of `**Key:** value` items.

### Required keys

| Key | Values |
|---|---|
| `kind` | `architecture`, `spec`, `plan`, `process`, `research`, `runbook`, `issue`, `decision`, `archive` |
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

# JSON mode for machine-readable structured output
docgraph check --json --repo .

# Baseline snapshot + re-check
docgraph check --json --update-baseline .docgraph/issues-baseline.json --repo .
docgraph check --json --baseline .docgraph/issues-baseline.json --repo .

# Search for documents
docgraph search "graph indexer"

# Show a document's metadata
docgraph show docs/specs/0001-self.md

# Plan migration from a ledger (read-only planner)
docgraph migrate-docs plan --ledger docs/specs/audit-ledger.md --repo .
# JSON output with full plan
docgraph migrate-docs plan --ledger docs/specs/audit-ledger.md --repo . --json

# Run MCP against a repo when the current working directory is not a git repo
docgraph-mcp --repo /path/to/repo

# Export the full graph
docgraph graph --format json

# In MCP hosts, you can also pass `repo="/path/to/repo"` to
# status/list_issues_tool/other tools when needed.
```

`docgraph check --json` emits issue objects with `id`, `rule`, `target`,
`raw_target`, `blocking_in_strict`, and `blocking_in_this_run`.
Text mode stays the default; `--summary` prints only counts, while
`--advisory` displays strict blockers as `ADVISORY(error)`.

`--baseline` adds known/new/resolved tracking so strict checks only fail on new
blocking issues.

### Migration dogfood gate

Run migration hardening on `docgraph-mcp` first. Do not migrate downstream repos
until CLI JSON output, MCP repo selection, and strict dogfood pass locally.
Noisy downstream repos should start with `check --json --summary` and an
optional baseline, not destructive retirements.

### Check configuration

`[checks]` controls checker noise and lifecycle severity:

```toml
[checks]
required_section_exclude = ["docs/_archive/**"]
required_section_dead_status_severity = "advisory"
orphan_exclude = ["README.md", "docs/context/**", "docs/runbooks/**", "docs/process/**"]
```

`orphan_exclude` suppresses expected standalone-doc orphan advisories. Specs and
other docs still report as orphans unless you explicitly add matching patterns.

## Hybrid Search (optional)

Install the `[semantic]` extra to enable BM25 + dense-vector fusion:

```bash
uv sync --extra semantic
# or for end users:
uvx --from "docgraph-mcp[semantic] @ git+https://github.com/sengine-team/docgraph-mcp@v0.5.4" docgraph search "graph indexer"
```

When the extra is present, `docgraph` automatically uses `HybridBackend`:
- Documents are chunked at heading boundaries (max 1024 tokens per chunk).
- Chunks are embedded with `BAAI/bge-m3` (1024-dim, fp16, CUDA if available).
- Queries run BM25 (FTS5) AND vector KNN (sqlite-vec), fused with normalized-weighted scoring (α=0.5).
- On CUDA OOM, encoding falls back to CPU automatically.
- Incremental re-index: only changed chunks are re-embedded.

Without the extra, `docgraph` falls back to pure BM25 (no behaviour change) — with
one exception below.

As of 0.8.0, `sqlite-vec` is a **base dependency** (no longer inside `[semantic]`),
so the storage layer can read and write chunk vectors without torch. A torch-free
client therefore gets **hybrid** search whenever a shared embedding daemon is
reachable — it borrows the daemon's model for embedding and only degrades to pure
BM25 when no daemon is up. The `[semantic]` extra (torch + `sentence-transformers`)
is still required to *host* the model: to embed in-process, or to run the owner
daemon.

### Shared model cache

In the agentic-docs-maintainer devcontainer, `BAAI/bge-m3` is cached under the shared
Docker volume mounted at `/cache/shared-ai`:

```bash
HF_HOME=/cache/shared-ai/huggingface
HF_HUB_CACHE=/cache/shared-ai/huggingface/hub
SENTENCE_TRANSFORMERS_HOME=/cache/shared-ai/huggingface/hub
TRANSFORMERS_CACHE=/cache/shared-ai/huggingface/hub
```

The plugin does not hardcode this path. Outside that devcontainer, `docgraph`
uses the normal Hugging Face/SentenceTransformer cache defaults unless an
environment variable overrides them. Set `DOCGRAPH_MODEL_CACHE=/path/to/cache`
to override the model cache explicitly, or
`DOCGRAPH_SHARED_AI_CACHE=/path/to/shared-ai` to use the same shared-cache layout
at a different mount point.

### Shared daemon across containers

Several containers on one host can share a single `BAAI/bge-m3` copy in GPU RAM:
one **owner** container holds the model and serves embeddings over a bind-mounted
Unix socket, and every **client** container connects to it holding zero model
copies (no GPU, no torch). How the daemon splits process lifetime from model
residency is described in
[retrieval & semantic stack](docs/architecture/retrieval-semantic.md); the knobs
below are the configuration reference.

| Setting | Owner container | Client container |
|---|---|---|
| Install | `docgraph[semantic]` + torch, run with `--gpus` | base `docgraph` (no GPU, no torch) |
| `DOCGRAPH_EMBED_SOCKET_DIR` | bind-mounted host dir (e.g. `/run/docgraph`) | same bind-mounted dir |
| `DOCGRAPH_EMBED_SOCKET_ID` | shared token (e.g. `team-gpu`) | same token |
| `DOCGRAPH_SEMANTIC_MODE` | (default) | `daemon` |
| `DOCGRAPH_EMBED_IDLE_TTL_SEC` | `-1` (process never exits) | — |
| `DOCGRAPH_EMBED_MODEL_IDLE_SEC` | `900` (default; free VRAM after 15 min idle) | — |
| `DOCGRAPH_EMBED_DEVICE` | `auto` | `auto` (must match the owner) |
| `DOCGRAPH_EMBED_CONNECT_ONLY` | — | `1` (never spawn a daemon) |
| `DOCGRAPH_EMBED_CONNECT_WAIT_SEC` | — | `30` (wait for the owner to boot) |
| Bring-up | `docgraph embed-daemon warm` | — |

`DOCGRAPH_EMBED_MODEL_IDLE_SEC` defaults to `900` for every daemon, so an idle
owner frees VRAM without exiting; set it to `0` to keep the model resident.

For the containers to actually meet on one socket:

- **Pin the rendezvous, or match install paths.** By default the socket filename
  hashes the resolved `embed_daemon.py` path and `sys.executable`
  (`_install_identity`), so mismatched install paths never rendezvous. Set the
  same `DOCGRAPH_EMBED_SOCKET_ID` token on every container to pin the rendezvous
  name explicitly and bypass that requirement — the recommended approach when
  images differ.
- **Same uid, default no-userns-remap.** `SO_PEERCRED` compares the peer uid, so
  all sharers must run as the same uid and see host uids (no user-namespace
  remapping); otherwise every connect fails closed as unavailable.
- **Device policy.** Without a pinned `SOCKET_ID`, the socket digest keys on the
  requested device policy, so all sharers must set the same `DOCGRAPH_EMBED_DEVICE`
  (normally `auto`) or they land on different sockets. With a pinned `SOCKET_ID`,
  the token subsumes device: all sharers rendezvous regardless, and a client whose
  policy differs from the owner's is warned (and uses the shared daemon as-is)
  rather than split off.

Bring the owner up eagerly with `docgraph embed-daemon warm`; connect-only clients
wait for it (up to `DOCGRAPH_EMBED_CONNECT_WAIT_SEC`) without ever spawning their
own model. `warm` blocks until the model is `ready` or the wait budget elapses (default
300s, so a cold first run that must download the model may return a non-ready status and
exit non-zero — re-run once the download completes).

**Daemon control is owner-only.** `docgraph embed-daemon stop`/`kill` manage the local
daemon via its recorded pid, which is meaningful only in the owner's process/namespace. A
connect-only client refuses these commands (it must not signal a pid that names an unrelated
process in its own namespace) — stop or restart the shared daemon from the owner container.

When the model is unloaded after `DOCGRAPH_EMBED_MODEL_IDLE_SEC` of idle, the daemon logs
an INFO line, so the one-time cold-load stall on the next query is explainable rather than
mysterious.

**Status file for external observers.** Each daemon publishes
`embed-<digest>.sock.status.json` next to its socket in `DOCGRAPH_EMBED_SOCKET_DIR` — an
atomically-rewritten, torch-free JSON snapshot of the loader state (plus `pid`,
`written_at`, and a `schema_version`) that a host-side tool can poll to show
readiness/VRAM without importing torch or scraping `nvidia-smi`. Polling the daemon's
`status` op (or reading this file) never loads the model; use `docgraph embed-daemon
warm`/`up` to trigger a load. See
[Retrieval & Semantic Stack](docs/architecture/retrieval-semantic.md) for the full field
schema.

**Reading loader state from a supervisor.** `docgraph embed-daemon loader-status` prints
the existing daemon's loader snapshot as JSON, for a host supervisor deciding whether to
warm, restart, or leave the daemon alone. It reports one of five live states — `idle`,
`loading`, `ready`, `unloaded`, `error` — and exits `0` for every one of them. Only
`state=unavailable`, meaning no reachable daemon answered, exits `1`. Read the state
field rather than the exit code to tell a healthy daemon from a broken one: `error` is a
successful read of a failed load, not a failed read.

The command is torch-free and safe to poll at any rate. It never spawns a daemon, never
loads the model, never cleans stale sockets or metadata, and never kills anything — so
polling it cannot defeat idle model unload or start a second model. It is not a
zero-write operation, though: resolving the default socket path can create and `chmod`
the runtime directory, and probing the connection can `chmod` a non-private socket to
`0o600`. Every failure along the way, including an unusable runtime directory, degrades
to `state=unavailable` instead of raising.
