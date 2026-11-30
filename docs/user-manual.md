---
kind: process
status: active
last_verified: 2026-11-29
---

# Agentic Docs user manual

Use this manual to search a repository's Markdown, check links and lifecycle
metadata, or connect an MCP client. Start with the [README quick start](../README.md#quick-start)
to run the CLI from this checkout.

- [Install the CLI and host plugins](#install)
- [Search and inspect a document](#search-and-inspect-a-document)
- [Check a repository in CI](#check-a-repository-in-ci)
- [Configure Markdown indexing](#configure-markdown-indexing)
- [Connect an MCP client](#connect-an-mcp-client)
- [Upgrade an existing repository](#upgrade-an-existing-repository)
- [Use Agentic Docs with Superpowers](#use-agentic-docs-with-superpowers)
- [Enable hybrid search](#hybrid-search-optional)

## Search and inspect a document

Run these steps from the Agentic Docs checkout. The remaining sections assume
you have installed the CLI using one of the [installation options](#install).

1. Search the Agentic Docs repository. Look for `docs/user-manual.md` in the
   results for `document lifecycle`.

   ```bash
   AGENTIC_DOCS_DISABLE_SEMANTIC=1 uv run --locked --no-default-groups agentic-docs search "document lifecycle" --repo . --limit 3
   ```

2. Inspect the result's metadata and links.

   ```bash
   uv run --locked --no-default-groups agentic-docs show docs/user-manual.md --repo .
   uv run --locked --no-default-groups agentic-docs neighbors docs/user-manual.md --repo .
   ```

Each search result reports a path and status. A stale or retired result can
help you research a past decision. Check the date and lifecycle metadata
before using it as current guidance.

## Check a repository in CI

Run a strict check to fail CI on blocking issues. Use JSON when another program
reads the report.

```bash
agentic-docs check --strict --summary --repo .
agentic-docs check --strict --json --repo .
```

A strict check exits 1 when it finds a blocking issue. Warnings and advisories
do not block it. In JSON output, `summary` gives counts and `issues` gives details.
Each issue includes `id`, `rule`, `target`, `raw_target`,
`blocking_in_strict`, and `blocking_in_this_run`.

An existing repository can record its current findings in a baseline. Review and
commit the baseline, then use it in CI to fail on new blockers.

```bash
agentic-docs check --json --update-baseline agentic-docs-issues-baseline.json --repo .
agentic-docs check --strict --json --baseline agentic-docs-issues-baseline.json --repo .
```

The second report groups baseline matches as known, new, or resolved. An issue
recorded as a warning that later becomes an error can still block the run.
`--advisory` displays errors as `ADVISORY(error)`. Use
`agentic-docs check --help` for the other output and filtering options.

## Connect an MCP client

Use the [host plugin installer](#install) or configure your client's stdio
server with command `agentic-docs` and argument `mcp`.
Pass the repo path if the client starts outside your Git checkout.

```bash
agentic-docs mcp --repo /path/to/repo
```

After initialization, discover the available tools and their input schemas in
the client. Use `agentic_docs_search` to find documents and `agentic_docs_show` to
inspect a result. For example, call `agentic_docs_search` with
`{"query": "document lifecycle", "view": "compact", "limit": 3}`. Results
include document paths and lifecycle status. The retrieval information names
the search backend and explains whether it had to fall back.

Tools such as `agentic_docs_status` and `agentic_docs_check` accept
`repo="/path/to/repo"` to select a repository for a single request. See the
[CLI and MCP architecture](architecture/mcp-cli-parity.md) for how the two
interfaces share the index and checks.

## Upgrade an existing repository

For a single local checkout, follow the [repository migration runbook](runbooks/2026-11-30-migrate-local-repos-to-agentic-docs.md).

Finish open writing sessions with the version that created them. Stop the CLI,
MCP clients and embedding service before copying state. Use the
[0.13 manual](https://github.com/sengine-team/agentic-docs/blob/v0.13.0/docs/user-manual.md)
to identify the old locations in your installation.

1. Back up the repository configuration, instruction file and hidden index
   directory outside the checkout. In the repository root, rename the TOML
   configuration to `agentic-docs.toml`, the instructions to `AGENTIC-DOCS.md`
   and the index directory to `.agentic-docs`. Move only items that exist.
   If a destination already exists, compare its contents before merging it.
   Update the ignore rule for the index directory and links to the instructions.
2. If you use private memory with default paths, copy its configuration to
   `${XDG_CONFIG_HOME:-$HOME/.config}/agentic-docs/memory.toml` and its state
   to `${XDG_STATE_HOME:-$HOME/.local/state}/agentic-docs/memory/`. Preserve
   ownership and private file modes. A configured absolute `state_root` can
   continue to point to the existing private state.
3. Update the host registration to server `agentic-docs`, command
   `agentic-docs`, argument `mcp`. Change tool call prefixes to
   `agentic_docs_` and environment prefixes to `AGENTIC_DOCS_`. Update both
   sides of any shared daemon connection together. For a managed deployment,
   use its configured launcher and socket paths until its own upgrade.

Start the clients again, then rebuild and verify the moved index.

```bash
agentic-docs reindex --repo .
agentic-docs check --strict --repo .
agentic-docs status --repo .
```

## Use Agentic Docs with Superpowers

Opt in separately for each repository. Install Superpowers if your host does
not already have it. In Claude Code, run
`/plugin install superpowers@claude-plugins-official`. In the Codex app, open
Plugins and add Superpowers. In the Codex CLI, run `/plugins`, search for
Superpowers, and select **Install Plugin**.
[Superpowers installation](https://github.com/obra/superpowers#installation)

[Connect Agentic Docs through MCP](#connect-an-mcp-client) or put the `agentic-docs`
CLI on `PATH`. Then copy the block below into the project instructions that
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

- At the start of Superpowers brainstorming and writing-plans, use Agentic Docs to
  retrieve the task's project context before proposing a design or drafting a
  plan. Discover deferred MCP tools through the host, then call
  agentic_docs_search with the task topic, limit=3, view="compact", and the
  repository root as repo. Read relevant current results and follow their
  links. Use repo instructions and the working tree as the authority.
- If MCP search is unavailable or fails, check whether the CLI is available.
  If it is, run agentic-docs search --repo . --limit 3 -- "<task topic>" from the
  repository root. If neither search is usable or returns useful
  context, inspect the local files with the host's file search. Say which
  fallback you used. An empty search result can miss existing docs.
- Follow AGENTIC-DOCS.md if present. Read docs/context/current-state.md if it
  exists, and docs/context/intent-map.md when the task concerns project
  direction. Continue with the available project files when these are absent.
  During discovery, leave missing context files uncreated.
- Save approved designs and implementation plans in docs/specs/ and
  docs/plans/, respectively. Follow the repository's templates and metadata
  rules where present. Keep the stock Superpowers approval and review steps.
  If a project names an optional writing or review companion and the host
  cannot load it, report that gap and continue with the stock review steps.
- After writing a spec or plan in a Agentic Docs project, run agentic_docs_check
  with strict=true and the repository root as repo, or run
  agentic-docs check --strict --summary --repo . when MCP is unavailable.
  Report a failed or unavailable check explicitly. Honor any additional
  indexing and validation steps required by the repository.
```

Start a fresh session at the repository root. Make a normal Superpowers
request, such as “Use Superpowers to design a quiet mode for this CLI.” Then
check the tool trace for the search or fallback. Check the saved document
paths. Remove the instruction block to opt out.

Project instructions override Superpowers default skill instructions. The
agent interprets the block and decides when to call tools. This integration
supplies no guaranteed per-skill callbacks. Agentic Docs's separate host
completion hook runs at session events and has its own setup.
[Superpowers instruction precedence](https://github.com/obra/superpowers/blob/main/skills/using-superpowers/SKILL.md#user-instructions)

## Install

Use the local installer from the checkout to install the semantic CLI. It also
reinstalls plugins for the `claude` and `codex` commands it finds on `PATH`.
See the [README installation overview](../README.md#install).

```bash
make install
```

Repo-pinned installs use refs that already exist on the remote. The installer
validates the ref before installing. The default release pin is
`b5f77a07454323435d782d7e7d6edc8a88a92dd0`.

```bash
make install-repo AGENTIC_DOCS_REPO_REF=b5f77a07454323435d782d7e7d6edc8a88a92dd0
```

Verify a changed pin without installing anything.

```bash
make repo-ref-check AGENTIC_DOCS_REPO_REF=b5f77a07454323435d782d7e7d6edc8a88a92dd0
```

Both targets delegate to `./install.sh`. The shell installer defaults to
repo-pinned mode. `make install` selects local mode.

```bash
./install.sh repo
./install.sh local
```

Use `AGENTIC_DOCS_REPO_REF` to pin a different published semver tag or full
40-character commit SHA.

```bash
make install-repo AGENTIC_DOCS_REPO_REF=b5f77a07454323435d782d7e7d6edc8a88a92dd0
./install.sh repo --ref b5f77a07454323435d782d7e7d6edc8a88a92dd0
```

Use `./install.sh repo --dry-run --skip-ref-check` only for offline command
preview. Release checks should validate the remote ref.

The source checkout builds the private `agentic-docs` distribution. Install
it from an explicit Git ref or a verified wheel. The PyPI project with that
name belongs to a different maintainer. Restore a checkout environment with
`uv sync --locked --reinstall-package agentic-docs`.

For a client that uses the shared embedding daemon, select the wheel by
version. This example installs the v0.14.0 wheel from the specified directory
and leaves host plugins alone.

```bash
./install.sh client --host none --wheel-dir /path/to/wheels \
  --wheel-version 0.14.0
```

Use host-specific targets when you do not want auto-detection.

```bash
make install-codex-plugin-local
make install-claude-plugin-repo AGENTIC_DOCS_REPO_REF=b5f77a07454323435d782d7e7d6edc8a88a92dd0
```

Run the CLI once with `uvx` without installing a tool.

```bash
uvx --from "agentic-docs[semantic] @ git+https://github.com/sengine-team/agentic-docs@b5f77a07454323435d782d7e7d6edc8a88a92dd0" agentic-docs --help
```

Run the MCP server the same way.

```bash
uvx --from "agentic-docs[semantic] @ git+https://github.com/sengine-team/agentic-docs@b5f77a07454323435d782d7e7d6edc8a88a92dd0" agentic-docs mcp
```

Use `make install-cli-local` when you only need the local semantic CLI.

The MCP server initializes lazily after the host handshake. Generated plugin
manifests include extended startup and tool timeouts for first semantic indexing
work. Local and client plugin MCP entries name an installed console script by
absolute path. Local entries use `<checkout>/.venv/bin/agentic-docs`. Client
entries use the uv tool bin directory. Both pass `mcp` for the current distribution.

The local `.venv` holds an editable install of the checkout. The default
development dependency group includes the semantic stack, which plain `uv sync`
and `uv run` install. Starting the script directly lets you run `uv cache prune`
while the server runs. A running uv process would hold a shared lock on the uv
cache until the editor session ends. Repo-pinned entries specify the version pin
in the `uvx` command.

Use this target to verify generated local MCP startup without a host reload.

```bash
make mcp-startup-smoke
```

That target uses a temporary fixture repo and disables semantic embeddings so
startup checks stay deterministic. To dogfood the generated local MCP manifests
against this checkout with semantic indexing enabled, run the following command.

```bash
make mcp-dogfood
```

### Install writing-docs

From a checkout you intend to keep, run the command for your host. Both `just` and the
host CLI must be on your `PATH`.

```bash
just install claude
just install codex
just install grok
just install agy
```

Without Just, run `./install.sh writing-docs --host` followed by the same host name.
Antigravity (`agy`) validates and copies the two skills and the readability editor.
The editor inherits the session model on that host.

Claude and Codex register `writing-docs@agentic-docs-writing`. Grok takes the plugin directory
directly.

Codex also needs the `readability-editor` profile in its agents directory. The installer links
the shipped profile there, accepts an identical copy and stops if yours differs.
The Grok installer uses `python3` to read the plugin list. Running it again updates the registration
from this checkout. If another source already provides writing-docs, the installer stops.
Start a fresh agent session after installing.

Use `write-readably` to draft a document, get a substantive review, revise and hand the draft to
`readability-editor`. Use `edit-for-readability` to edit existing prose. Both skills preserve the
project's required headings and any Superpowers plan structure.

With Agentic Docs 0.12.0 or later on `PATH`, the engine can verify and apply a reviewed
candidate. For a standalone install, run these commands from the checkout. The first command
creates an isolated Python 3.13 environment. The second installs the fallback parser there.

```bash
uv venv --python 3.13 .venv-writing
uv pip install --python .venv-writing/bin/python 'markdown-it-py>=4,<5'
wrapper=marketplace/plugins/writing-docs/skills/write-readably/scripts/writing_engine.py
.venv-writing/bin/python "$wrapper" mode --json
.venv-writing/bin/python "$wrapper" check README.md --format json
```

Without Agentic Docs, the mode is `fallback` and the scan is advisory. Fallback verification
reports `unverified` and keeps the edit in the candidate.

If you already get writing-docs through agent-plugins, choose a single provider for the two skills
and editor when migrating. Agent-plugins manages personal output styles, prompt reminders, and
host-wide instructions. This standalone package registers zero prompt hooks. Check the active
provider in your host's plugin list before retiring the old registration.

## Configure Markdown indexing

Set indexing rules in `agentic-docs.toml` at the repository root. The default Git
mode indexes top-level Markdown and Markdown under `docs/`. The configuration
file can change the roots, include patterns, and exclusions.

### Agent Index convention

Each Markdown document may include an `## Agent Index` section that declares
its metadata. The section is a bullet list of `**Key:** value` items.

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

The `agentic-docs.toml` at the repo root carries a `schema_version` integer that must match the tool's built-in `SCHEMA_VERSION`. If they differ, `agentic-docs check` emits a `schema_skew` error. Keep `schema_version = 1` unless a migration note instructs otherwise.

### Example

```markdown
## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** I2
- **Owner:** platform
- **Last verified:** 2026-06-23
- **Search terms:** agentic-docs, graph, index
```

### Check configuration

`[checks]` controls checker noise and lifecycle severity.

```toml
[checks]
required_section_exclude = ["docs/_archive/**"]
required_section_dead_status_severity = "advisory"
orphan_exclude = ["README.md", "docs/context/**", "docs/runbooks/**", "docs/process/**"]
```

`orphan_exclude` suppresses expected standalone-doc orphan advisories. Specs and
other docs still report as orphans unless you explicitly add matching patterns.

## Export the graph or preview a migration

```bash
agentic-docs graph --format json
agentic-docs migrate-docs plan --ledger docs/specs/audit-ledger.md --repo .
agentic-docs migrate-docs plan --ledger docs/specs/audit-ledger.md --repo . --json
```

The migration planner reads a ledger and reports proposed changes. Before
migrating downstream repositories, test the planner's JSON, MCP repository
selection, and strict check in Agentic Docs's own repository. Start an existing
downstream repository with `check --json --summary`, then review its baseline
before planning retirements.

## Hybrid Search (optional)

Install the `[semantic]` extra to run keyword and vector search together.

```bash
uv sync --extra semantic
# or for end users:
uvx --from "agentic-docs[semantic] @ git+https://github.com/sengine-team/agentic-docs@b5f77a07454323435d782d7e7d6edc8a88a92dd0" agentic-docs search "graph indexer"
```

A semantic encoder adds vector matches to Agentic Docs's keyword search.

- Documents are chunked at heading boundaries (max 1024 tokens per chunk).
- The default encoder, `BAAI/bge-m3`, produces 1024-dimensional vectors.
  It uses half precision on CUDA and full precision on CPU.
- SQLite FTS5 ranks keyword matches with BM25. sqlite-vec finds nearest
  vectors. Agentic Docs normalizes the two scores and gives them equal weight
  by default (α=0.5).
- The default `auto` device policy retries a failed CUDA model load on CPU.
  Set `AGENTIC_DOCS_EMBED_DEVICE=cuda` to require CUDA for model loading. If a single
  text still runs out of GPU memory during encoding, Agentic Docs retries it on CPU.
- Incremental indexing embeds only changed chunks.

The base installation includes `sqlite-vec` for vector storage. It can use a
shared embedding daemon without installing torch. If no encoder is available,
Agentic Docs uses BM25 keyword search. Install the `[semantic]` extra to host the
model in the CLI process or in the daemon.

### Shared model cache

In the agentic-docs-maintainer devcontainer, `BAAI/bge-m3` is cached under the shared
Docker volume mounted at `/cache/shared-ai`.

```bash
HF_HOME=/cache/shared-ai/huggingface
HF_HUB_CACHE=/cache/shared-ai/huggingface/hub
SENTENCE_TRANSFORMERS_HOME=/cache/shared-ai/huggingface/hub
TRANSFORMERS_CACHE=/cache/shared-ai/huggingface/hub
```

The plugin does not hardcode this path. Outside that devcontainer, `agentic-docs`
uses the normal Hugging Face/SentenceTransformer cache defaults unless an
environment variable overrides them. Set `AGENTIC_DOCS_MODEL_CACHE=/path/to/cache`
to override the model cache. Set `AGENTIC_DOCS_SHARED_AI_CACHE=/path/to/shared-ai`
to use the same shared-cache layout at a different mount point.

### Shared daemon across containers

Several containers on one host can share one `BAAI/bge-m3` copy in GPU RAM. The
owner container holds the model and serves embeddings over a bind-mounted Unix
socket. Client containers connect without model copies, GPU access, or torch.
Read how the daemon manages the process and loaded model in
[Retrieval & Semantic Stack](architecture/retrieval-semantic.md).

| Setting | Owner container | Client container |
|---|---|---|
| Install | Verified Agentic Docs build with the `semantic` extra, run with `--gpus` | Base Agentic Docs wheel (no GPU, no torch) |
| `AGENTIC_DOCS_EMBED_SOCKET_DIR` | bind-mounted host dir (e.g. `/run/agentic-docs`) | same bind-mounted dir |
| `AGENTIC_DOCS_EMBED_SOCKET_ID` | shared token (e.g. `team-gpu`) | same token |
| `AGENTIC_DOCS_SEMANTIC_MODE` | (default) | `daemon` |
| `AGENTIC_DOCS_EMBED_IDLE_TTL_SEC` | `-1` (process never exits) | — |
| `AGENTIC_DOCS_EMBED_MODEL_IDLE_SEC` | `900` (default; free VRAM after 15 min idle) | — |
| `AGENTIC_DOCS_EMBED_DEVICE` | `auto` | `auto` (match the owner when the socket ID is unset) |
| `AGENTIC_DOCS_EMBED_CONNECT_ONLY` | — | `1` (never spawn a daemon) |
| `AGENTIC_DOCS_EMBED_CONNECT_WAIT_SEC` | — | `30` (wait for the owner to boot) |
| Bring-up | `agentic-docs embed-daemon warm` | — |

`AGENTIC_DOCS_EMBED_MODEL_IDLE_SEC` defaults to `900` for every daemon. An idle
owner frees VRAM without exiting. Set it to `0` to keep the model resident.

Use these settings to connect the containers to the same socket.

- **Pin the rendezvous, or match install paths.** By default, the socket filename
  hashes the resolved `embed_daemon.py` path and `sys.executable`
  (`_install_identity`). Mismatched install paths therefore never rendezvous.
  Set the same `AGENTIC_DOCS_EMBED_SOCKET_ID` token on every container to pin the
  rendezvous name explicitly and bypass that requirement. This is the
  recommended approach when images differ.
- **Same uid, default no-userns-remap.** `SO_PEERCRED` compares the peer uid, so
  all sharers must run as the same uid and see host uids (no user-namespace
  remapping). Connections otherwise report the daemon as unavailable.
- **Device policy.** Without a pinned `SOCKET_ID`, the socket digest keys on the
  requested device policy. All sharers must therefore set the same
  `AGENTIC_DOCS_EMBED_DEVICE`, normally `auto`, or they land on different sockets.
  With a pinned `SOCKET_ID`, the token overrides device policy in the socket
  name. A client with a different policy connects to the shared daemon and
  receives a warning.

Start the owner with `agentic-docs embed-daemon warm`. Connect-only clients wait for
it, up to `AGENTIC_DOCS_EMBED_CONNECT_WAIT_SEC`, without ever spawning their own
model. `warm` blocks until the model is `ready` or the wait budget expires. The
default budget is 300 seconds. When the first run has to download the model, it
can time out and return a non-ready status with a nonzero exit code. Run it
again after the download finishes.

**Daemon control is owner-only.** `agentic-docs embed-daemon stop`/`kill` manage the
local daemon via its recorded PID, which is meaningful only in the owner's
process namespace. A connect-only client refuses these commands because that
PID could name a different process in its namespace. Stop or restart the shared
daemon from the owner container.

When the model is unloaded after `AGENTIC_DOCS_EMBED_MODEL_IDLE_SEC` of idle time,
the daemon logs an INFO line. The next query then has a one-time cold-load
stall.

**Status file for external observers.** Each daemon publishes
`embed-<digest>.sock.status.json` next to its socket in
`AGENTIC_DOCS_EMBED_SOCKET_DIR`. It atomically replaces the JSON snapshot, which
includes the loader state, `pid`, `written_at`, and `schema_version`. A host
supervisor can poll it to track readiness and VRAM without torch or
`nvidia-smi`. Polling the daemon's `status` operation or reading the file leaves
model loading alone. Use `agentic-docs embed-daemon warm` or
`agentic-docs embed-daemon up` to load the model. See
[Retrieval & Semantic Stack](architecture/retrieval-semantic.md) for the full
field schema.

**Reading loader state from a supervisor.** `agentic-docs embed-daemon loader-status`
prints the existing daemon's loader snapshot as JSON. A host supervisor can use
it to decide whether to warm, restart, or leave the daemon alone. Its five live
states are `idle`, `loading`, `ready`, `unloaded`, and `error`. It exits
`0` for every one of them. Only `state=unavailable`, meaning no reachable daemon
answered, exits `1`. Read the state field to check daemon health. The `error`
state means the command successfully read a failed load.

Poll the command at any rate without torch. It leaves the daemon, the model,
and stale sockets and metadata alone. Resolving the default socket path can
create the runtime directory and change its permissions. Probing a non-private
socket can set its permissions to `0o600`. If any step fails, including access
to the runtime directory, the command reports `state=unavailable`.

## Agent Index

- **Read when:** Running Agentic Docs as a user or configuring an MCP client.
- **Search terms:** user manual, quick start, CLI help, MCP setup, baseline, shared daemon
