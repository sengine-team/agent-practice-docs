---
kind: process
status: active
last_verified: 2026-12-01
---

# Agent Practice Docs user manual

Use this manual to search a repository's Markdown, check links and lifecycle
metadata, or connect an MCP client. Start with the [README quick start](../README.md#quick-start)
to run the CLI from this checkout.

- [Install the CLI and host plugins](#install)
- [Search and inspect a document](#search-and-inspect-a-document)
- [Check a repository in CI](#check-a-repository-in-ci)
- [Configure Markdown indexing](#configure-markdown-indexing)
- [Connect an MCP client](#connect-an-mcp-client)
- [Start a documentation set](#start-a-documentation-set)
- [Upgrade an existing repository](#upgrade-an-existing-repository)
- [Use Agent Practice Docs with Superpowers](#use-agent-practice-docs-with-superpowers)
- [Enable hybrid search](#hybrid-search-optional)

## Search and inspect a document

Run these steps from the Agent Practice Docs checkout. The remaining sections assume
you have installed the CLI using one of the [installation options](#install).

1. Search the Agent Practice Docs repository. Look for `docs/user-manual.md` in the
   results for `document lifecycle`.

   ```bash
   AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1 uv run --locked --no-default-groups agent-practice-docs search "document lifecycle" --repo . --limit 3
   ```

2. Inspect the result's metadata and links.

   ```bash
   uv run --locked --no-default-groups agent-practice-docs show docs/user-manual.md --repo .
   uv run --locked --no-default-groups agent-practice-docs neighbors docs/user-manual.md --repo .
   ```

Each search result reports a path and status. A stale or retired result can
help you research a past decision. Check the date and lifecycle metadata
before using it as current guidance.

## Check a repository in CI

Run a strict check to fail CI on blocking issues. Use JSON when another program
reads the report.

```bash
agent-practice-docs check --strict --summary --repo .
agent-practice-docs check --strict --json --repo .
```

A strict check exits 1 when it finds a blocking issue. Warnings and advisories
do not block it. In JSON output, `summary` gives counts and `issues` gives details.
Each issue includes `id`, `rule`, `target`, `raw_target`,
`blocking_in_strict`, and `blocking_in_this_run`.

An existing repository can record its current findings in a baseline. Review and
commit the baseline, then use it in CI to fail on new blockers.

```bash
agent-practice-docs check --json --update-baseline agent-practice-docs-issues-baseline.json --repo .
agent-practice-docs check --strict --json --baseline agent-practice-docs-issues-baseline.json --repo .
```

The second report groups baseline matches as known, new, or resolved. An issue
recorded as a warning that later becomes an error can still block the run.
`--advisory` displays errors as `ADVISORY(error)`. Use
`agent-practice-docs check --help` for the other output and filtering options.

## Connect an MCP client

Use the [host plugin installer](#install) or configure your client's stdio
server with command `agent-practice-docs` and argument `mcp`.
Pass the repo path if the client starts outside your Git checkout.

```bash
agent-practice-docs mcp --repo /path/to/repo
```

After initialization, discover the available tools and their input schemas in
the client. Use `agent_practice_docs_search` to find documents and `agent_practice_docs_show` to
inspect a result. For example, call `agent_practice_docs_search` with
`{"query": "document lifecycle", "view": "compact", "limit": 3}`. Results
include document paths and lifecycle status. The retrieval information names
the search backend and explains whether it had to fall back.

Tools such as `agent_practice_docs_status` and `agent_practice_docs_check` accept
`repo="/path/to/repo"` to select a repository for a single request. See the
[CLI and MCP architecture](architecture/mcp-cli-parity.md) for how the two
interfaces share the index and checks.

## Start a documentation set

Run these commands from the root of a new Git repository:

```bash
agent-practice-docs context-init --repo .
agent-practice-docs new runbook restore --repo .
```

The six built-in templates support `research`, `spec`, `plan`, `runbook`,
`decision`, and `issue`. A repository `docs/<kind-directory>/TEMPLATE.md`
overrides its built-in template. Fill the generated placeholders, link the new
document from its governing document, then verify it:

```bash
agent-practice-docs check --strict --repo .
```

## Upgrade an existing repository

Move an Agentic Docs checkout and its clients to Agent Practice Docs together.
Switch each active client to the canonical names and paths. Finish open writing sessions and pending cleanup, retirement, and promotion
operations with the version that created them. Stop the clients and daemon
before moving state.

1. Move `agentic-docs.toml` to `agent-practice-docs.toml`, `AGENTIC-DOCS.md` to
   `AGENT-PRACTICE-DOCS.md`, and `.agentic-docs/` to `.agent-practice-docs/`.
   Move only existing paths. If a target exists, compare its contents before
   proceeding. Update the ignore rule, links, and Markdown markers. Use
   `<!-- agent-practice-docs: ignore -->` for build-only Markdown.
2. For default private memory paths, move the `agentic-docs/` directory under
   each of `${XDG_CONFIG_HOME:-$HOME/.config}` and
   `${XDG_STATE_HOME:-$HOME/.local/state}` to `agent-practice-docs/`.
   Preserve ownership and private file modes. Update explicit memory config or
   state paths if you move them. If a repository's origin or Git common directory
   changes, record its previous memory `repo_id` under `[memory]` in its project
   config to retain access to its existing repository-scoped entries.
3. Replace existing MCP registrations with server `agent-practice-docs`,
   command `agent-practice-docs`, and argument `mcp`. Update tool references to
   `agent_practice_docs_*` and settings to `AGENT_PRACTICE_DOCS_*`. Move both
   ends of a managed bridge or shared daemon together, including configured
   wheel, launcher, and socket paths. Remove the previous registrations and
   check the client lists a single server. For the standalone writing plugin,
   replace the old marketplace entry with `writing-docs@agent-practice-docs-writing`.
   Keep older Docgraph state archived.

Rebuild the repository index and verify the new checkout and client.

```bash
agent-practice-docs reindex --repo .
agent-practice-docs check --strict --repo .
agent-practice-docs status --repo .
```

### Upgrading to the layered package layout

The Python modules moved into layered subpackages. The `agent-practice-docs` command, its
options and the MCP tools are unchanged, but three things that name modules changed:

- The console script now points at `agent_practice_docs.interfaces.cli:app`. Reinstall the
  package so the installed script is regenerated.
- The embedding daemon now runs as `python -m agent_practice_docs.semantic.daemon serve`.
  `embed-daemon stop` and `kill` check that module name, so this version refuses a daemon
  started by an earlier version. Stop that daemon with the earlier version, or let it exit
  after its idle timeout.
- Code that imports from the package must use the new module paths. An owner container
  entrypoint that starts the shared daemon, such as the omarchy owner container's, must
  import `ensure_daemon` from `agent_practice_docs.semantic.control`.

## Use Agent Practice Docs with Superpowers

Opt in separately for each repository. Install Superpowers if your host does
not already have it. In Claude Code, run
`/plugin install superpowers@claude-plugins-official`. In the Codex app, open
Plugins and add Superpowers. In the Codex CLI, run `/plugins`, search for
Superpowers, and select **Install Plugin**.
[Superpowers installation](https://github.com/obra/superpowers#installation)

[Connect Agent Practice Docs through MCP](#connect-an-mcp-client) or put the `agent-practice-docs`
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

- At the start of Superpowers brainstorming and writing-plans, use Agent Practice Docs to
  retrieve the task's project context before proposing a design or drafting a
  plan. Discover deferred MCP tools through the host, then call
  agent_practice_docs_search with the task topic, limit=3, view="compact", and the
  repository root as repo. Read relevant current results and follow their
  links. Use repo instructions and the working tree as the authority.
- If MCP search is unavailable or fails, check whether the CLI is available.
  If it is, run agent-practice-docs search --repo . --limit 3 -- "<task topic>" from the
  repository root. If neither search is usable or returns useful
  context, inspect the local files with the host's file search. Say which
  fallback you used. An empty search result can miss existing docs.
- Follow AGENT-PRACTICE-DOCS.md if present. Read docs/context/current-state.md if it
  exists, and docs/context/intent-map.md when the task concerns project
  direction. Continue with the available project files when these are absent.
  During discovery, leave missing context files uncreated.
- Save approved designs and implementation plans in docs/specs/ and
  docs/plans/, respectively. Follow the repository's templates and metadata
  rules where present. Keep the stock Superpowers approval and review steps.
  If a project names an optional writing or review companion and the host
  cannot load it, report that gap and continue with the stock review steps.
- After writing a spec or plan in a Agent Practice Docs project, run agent_practice_docs_check
  with strict=true and the repository root as repo, or run
  agent-practice-docs check --strict --summary --repo . when MCP is unavailable.
  Report a failed or unavailable check explicitly. Honor any additional
  indexing and validation steps required by the repository.
```

Start a fresh session at the repository root. Make a normal Superpowers
request, such as “Use Superpowers to design a quiet mode for this CLI.” Then
check the tool trace for the search or fallback. Check the saved document
paths. Remove the instruction block to opt out.

Project instructions override Superpowers default skill instructions. The
agent interprets the block and decides when to call tools. This integration
supplies no guaranteed per-skill callbacks. The Agent Practice Docs host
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
`813bfe5f07d8fc295b3898071bf5686fdc73c1d9`.

```bash
make install-repo AGENT_PRACTICE_DOCS_REPO_REF=813bfe5f07d8fc295b3898071bf5686fdc73c1d9
```

Verify a changed pin without installing anything.

```bash
make repo-ref-check AGENT_PRACTICE_DOCS_REPO_REF=813bfe5f07d8fc295b3898071bf5686fdc73c1d9
```

Both targets delegate to `./install.sh`. The shell installer defaults to
repo-pinned mode. `make install` selects local mode.

```bash
./install.sh repo
./install.sh local
```

Use `AGENT_PRACTICE_DOCS_REPO_REF` to pin a different published semver tag or full
40-character commit SHA.

```bash
make install-repo AGENT_PRACTICE_DOCS_REPO_REF=813bfe5f07d8fc295b3898071bf5686fdc73c1d9
./install.sh repo --ref 813bfe5f07d8fc295b3898071bf5686fdc73c1d9
```

Use `./install.sh repo --dry-run --skip-ref-check` only for offline command
preview. Release checks should validate the remote ref.

The source checkout builds the private `agent-practice-docs` distribution. Install
it from an explicit Git ref or a verified wheel. Restore a checkout environment with
`uv sync --locked --reinstall-package agent-practice-docs`.

For a client that uses the shared embedding daemon, select the wheel by
version. This example installs the v0.14.1 wheel from the specified directory
and leaves host plugins alone.

```bash
./install.sh client --host none --wheel-dir /path/to/wheels \
  --wheel-version 0.14.1
```

Use host-specific targets when you do not want auto-detection.

```bash
make install-codex-plugin-local
make install-claude-plugin-repo AGENT_PRACTICE_DOCS_REPO_REF=813bfe5f07d8fc295b3898071bf5686fdc73c1d9
```

Run the CLI once with `uvx` without installing a tool.

```bash
uvx --from "agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@813bfe5f07d8fc295b3898071bf5686fdc73c1d9" agent-practice-docs --help
```

Run the MCP server the same way.

```bash
uvx --from "agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@813bfe5f07d8fc295b3898071bf5686fdc73c1d9" agent-practice-docs mcp
```

Use `make install-cli-local` when you only need the local semantic CLI.

The MCP server initializes lazily after the host handshake. Generated plugin
manifests include extended startup and tool timeouts for first semantic indexing
work. Local and client plugin MCP entries name an installed console script by
absolute path. Local entries use `<checkout>/.venv/bin/agent-practice-docs`. Client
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

Claude and Codex register `writing-docs@agent-practice-docs-writing`. Grok takes the plugin directory
directly.

Codex also needs the `readability-editor` profile in its agents directory. The installer links
the shipped profile there, accepts an identical copy and stops if yours differs.
The Grok installer uses `python3` to read the plugin list. Running it again updates the registration
from this checkout. If another source already provides writing-docs, the installer stops.
Start a fresh agent session after installing.

Use `write-readably` to draft a document, get a substantive review, revise and hand the draft to
`readability-editor`. Use `edit-for-readability` to edit existing prose. Both skills preserve the
project's required headings and any Superpowers plan structure.

With Agent Practice Docs 0.12.0 or later on `PATH`, the engine can verify and apply a reviewed
candidate. For a standalone install, run these commands from the checkout. The first command
creates an isolated Python 3.13 environment. The second installs the fallback parser there.

```bash
uv venv --python 3.13 .venv-writing
uv pip install --python .venv-writing/bin/python 'markdown-it-py>=4,<5'
wrapper=marketplace/plugins/writing-docs/skills/write-readably/scripts/writing_engine.py
.venv-writing/bin/python "$wrapper" mode --json
.venv-writing/bin/python "$wrapper" check README.md --format json
```

Without Agent Practice Docs, the mode is `fallback` and the scan is advisory. Fallback verification
reports `unverified` and keeps the edit in the candidate.

If you already get writing-docs through agent-plugins, choose a single provider for the two skills
and editor when migrating. Agent-plugins manages personal output styles, prompt reminders, and
host-wide instructions. This standalone package registers zero prompt hooks. Check the active
provider in your host's plugin list before retiring the old registration.

## Configure Markdown indexing

Set indexing rules in `agent-practice-docs.toml` at the repository root. The default Git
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

The `agent-practice-docs.toml` at the repo root carries a `schema_version` integer that must match the tool's built-in `SCHEMA_VERSION`. If they differ, `agent-practice-docs check` emits a `schema_skew` error. Keep `schema_version = 1` unless a migration note instructs otherwise.

### Example

```markdown
## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** I2
- **Owner:** platform
- **Last verified:** 2026-06-23
- **Search terms:** agent-practice-docs, graph, index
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
agent-practice-docs graph --format json
agent-practice-docs migrate-docs plan --ledger docs/specs/audit-ledger.md --repo .
agent-practice-docs migrate-docs plan --ledger docs/specs/audit-ledger.md --repo . --json
```

The migration planner reads a ledger and reports proposed changes. Before
migrating downstream repositories, test the planner's JSON, MCP repository
selection, and strict check in the Agent Practice Docs project’s own repository. Start an existing
downstream repository with `check --json --summary`, then review its baseline
before planning retirements.

If two ledger rows describe the same document, check both before accepting a
proposed status. The installed `doc-migrator` skill walks through this decision
in “Worked case: two ledger rows name the same spec.”

## Hybrid Search (optional)

Install the `[semantic]` extra to run keyword and vector search together.

```bash
uv sync --extra semantic
# or for end users:
uvx --from "agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@813bfe5f07d8fc295b3898071bf5686fdc73c1d9" agent-practice-docs search "graph indexer"
```

A semantic encoder adds vector matches to the Agent Practice Docs project’s keyword search.

- Documents are chunked at heading boundaries (max 1024 tokens per chunk).
- The default encoder, `BAAI/bge-m3`, produces 1024-dimensional vectors.
  It uses half precision on CUDA and full precision on CPU.
- SQLite FTS5 ranks keyword matches with BM25. sqlite-vec finds nearest
  vectors. Agent Practice Docs normalizes the two scores and gives them equal weight
  by default (α=0.5).
- The default `auto` device policy retries a failed CUDA model load on CPU.
  Set `AGENT_PRACTICE_DOCS_EMBED_DEVICE=cuda` to require CUDA for model loading. If a single
  text still runs out of GPU memory during encoding, Agent Practice Docs retries it on CPU.
- Incremental indexing embeds only changed chunks.

The base installation includes `sqlite-vec` for vector storage. It can use a
shared embedding daemon without installing torch. If no encoder is available,
Agent Practice Docs uses BM25 keyword search. Install the `[semantic]` extra to host the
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

The plugin does not hardcode this path. Outside that devcontainer, `agent-practice-docs`
uses the normal Hugging Face/SentenceTransformer cache defaults unless an
environment variable overrides them. Set `AGENT_PRACTICE_DOCS_MODEL_CACHE=/path/to/cache`
to override the model cache. Set `AGENT_PRACTICE_DOCS_SHARED_AI_CACHE=/path/to/shared-ai`
to use the same shared-cache layout at a different mount point.

### Machine semantic settings

One settings file per machine decides how semantic search runs. Every client on the machine
then shares one loaded copy of the model, or none of them loads it.

The client reads the first of these files that exists. It reads only that one and does not
merge values across files. With no file, built-in defaults apply.

1. The path in `AGENT_PRACTICE_DOCS_CONFIG`.
2. `${XDG_CONFIG_HOME:-~/.config}/agent-practice-docs/config.toml`.
3. `/etc/agent-practice-docs/config.toml`.

A relative `AGENT_PRACTICE_DOCS_CONFIG` is resolved against the working directory. Use an
absolute path when MCP servers start in different repos, so they all read the same file. A
file whose directory cannot be searched is an error that names the path. When no home
directory can be found, the user file is skipped.

```toml
[semantic]
mode = "shared"       # shared | inproc | lexical
device = "auto"       # auto | cpu | cuda
endpoint = "auto"     # auto | unix:///absolute/path.sock
start = "auto"        # auto | never
unload_after = "15m"  # a duration, or "never"
```

The defaults are `shared`, `auto`, `auto`, `auto` and `15m`.

**The three modes**

- `shared` uses one daemon for the machine. If the daemon is unreachable, search falls back
  to lexical and says why. It never loads the model in the client process.
- `inproc` loads the model inside each client process. Each client that runs it holds its
  own copy, and `config show` warns about that.
- `lexical` never imports Torch and never contacts a daemon. It is the one-line way to turn
  semantic search off for every client: change `mode` and each client picks it up on its
  next start.

**The other keys**

- `device` sets the device policy.
- `endpoint = "auto"` uses the machine socket. An explicit `unix://` path makes every
  client connect to exactly that socket. It is always connect-only: the client never starts
  a daemon or removes files there, and `embed-daemon stop` and `kill` refuse it.
- `start = "never"` makes the client connect only. It never starts a daemon, not even
  through `embed-daemon up`, `warm` or `start`. With `start = "auto"`, a client whose
  install has the `[semantic]` extra starts the daemon when none runs. An install without
  the extra cannot start one and treats `auto` as connect-only.
- `unload_after` sets how long an idle daemon keeps the model loaded. `never` keeps it.
  The daemon reads this once at startup and reports it in `status` as `model_idle_sec`. It
  also reports its device policy as `device_policy`.

Unknown keys, unknown tables and invalid values are errors that name the file and the key.
CLI commands print the error to stderr and exit `1`. MCP tools return a tool error.

**What overrides the file**

A variable overrides the file only when it is set to a non-empty value that the code acts
on. For example, `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=0` does not override `start`.
Order of precedence: variable, then file, then default.

| File key | Variables that override it, in order | Notes |
|---|---|---|
| `mode` | `AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1`, then `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` | `SEMANTIC_MODE=daemon` makes failures raise `SemanticDaemonError`. File `shared` degrades instead. `SEMANTIC_MODE=auto` maps to `shared`, `SEMANTIC_MODE=inproc` to `inproc`, and `SEMANTIC_MODE=disabled` to `lexical`. |
| `device` | `AGENT_PRACTICE_DOCS_EMBED_DEVICE` | |
| `endpoint` | `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`, `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` | Either variable makes the client compute its socket name and ignore an explicit file endpoint. |
| `start` | `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1` | Maps to `never`. |
| `unload_after` | `AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC` | |

`AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK=inproc` counts only as a variable. With no file and
no variables, a client never falls back to loading the model in-process.

**One socket per machine**

Under `endpoint = "auto"`, the socket name hashes the user ID, device policy, model,
revision, dimensions and protocol version. It does not include the install path or
interpreter, so a native install, a `uvx` plugin and a repo `.venv` all reach the same
daemon. When `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` is set, its token is added and the
device component of the hash is the fixed word `pinned` instead of the device policy.

Upgrading changes the default socket name once. A daemon started under the old name is not
found. A client with the `[semantic]` extra starts a new one, and the old daemon unloads
its model on its own timer.

**Check the effective settings**

`agent-practice-docs config show` prints each setting, its effective value and where the
value came from: `environment`, `file` or `default`. It also prints the socket the client
would use, whether a daemon answers there, and any daemon on another socket in the same
directory. It only reads. It starts no daemon and does not change socket permissions. Add
`--json` for a machine-readable report. The `status` command also reports the file in
effect as `semantic_settings_source`, and lists settings that a variable overrides under `semantic_overrides`.

```text
$ AGENT_PRACTICE_DOCS_EMBED_DEVICE=cuda agent-practice-docs config show
file = /home/me/.config/agent-practice-docs/config.toml
mode = shared  (file)
device = cuda  (environment: AGENT_PRACTICE_DOCS_EMBED_DEVICE)
endpoint = /run/agent-practice-docs/embed.sock  (file)
start = never  (file)
unload_after = 15m  (default)
socket = /run/agent-practice-docs/embed.sock  (not reachable)
other daemon: /run/user/1000/agent-practice-docs/embed-a6d27432d78f50d612a6d8bb.sock
warning: device is set by AGENT_PRACTICE_DOCS_EMBED_DEVICE, which overrides /home/me/.config/agent-practice-docs/config.toml
```

`unload_after` is shown as a duration: `15m`, `90s` or `never`.

When no daemon answers and the client may not start one, search stays lexical. The reason
names the cause and its fix:

| Cause | Message |
|---|---|
| The install has no `[semantic]` extra | `no shared embedding daemon at <socket>; start one with agent-practice-docs embed-daemon up from an install with the semantic extra, or set mode = "lexical" in <file>` |
| `start = "never"` in the file | `no shared embedding daemon at <socket>; this client only connects (start = "never"). Start the daemon's owner, or set start = "auto" or mode = "lexical" in <file>` |
| `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1` | `no shared embedding daemon at <socket>; this client only connects (AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1). Start the daemon's owner, or unset AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY, or set mode = "lexical" in <file>` |
| An explicit `unix://` endpoint | `no shared embedding daemon at <socket>; this endpoint is set in <file>, so only its owner can start it. Start that daemon, or set mode = "lexical" in <file>` |

With no file in effect, `<file>` is the user path from the lookup order, or "the user
settings file (home directory unknown)".

**Stopping a daemon**

Any install on the machine may run `embed-daemon stop` or `kill`, including one without
the `[semantic]` extra. The commands check the socket, the nonce and, on Linux, that the
recorded PID is an `agent_practice_docs.semantic.daemon serve --socket <socket>` process. They
refuse only when the settings make the client connect-only: `start = "never"` or an
explicit endpoint. Add `--socket PATH` to stop or kill another daemon that `config show`
lists.

**Platform support: semantic search is Linux only**

Semantic search is supported on Linux only. That includes WSL2, which runs a Linux
kernel, though it has not been tested there. Lexical search works on every platform.

- **macOS:** the shared daemon cannot run, because macOS has no Unix socket peer
  credentials (`SO_PEERCRED`). Under `mode = "shared"`, search stays lexical with a
  reason that names the platform, and `config show` warns. `mode = "inproc"` loads the
  model in each client process, but that is untested and unsupported.
- **Windows outside WSL:** the same as macOS. Run the tool inside WSL2 for semantic
  search.
- **WSL2:** WSL often leaves `XDG_RUNTIME_DIR` unset, so the socket goes to
  `/tmp/agent-practice-docs-<uid>`, which a WSL restart clears. A client running as
  Windows-native Python cannot reach a socket inside WSL.

**No container is needed**

On Linux, the first client that has the `[semantic]` extra starts the daemon, and every
other client on the machine shares it (`start = "auto"`, the default). A container or
service that keeps the daemon running is optional. Use one when you want the model
loaded before the first search or kept across logins, and set `start = "never"` in the
clients so only that owner starts it.

### Shared daemon across containers

Several containers on one host can share one `BAAI/bge-m3` copy in GPU RAM. The
owner container holds the model and serves embeddings over a bind-mounted Unix
socket. Client containers connect without model copies, GPU access, or torch.
Read how the daemon manages the process and loaded model in
[Retrieval & Semantic Stack](architecture/retrieval-semantic.md).

| Setting | Owner container | Client container |
|---|---|---|
| Install | Verified Agent Practice Docs build with the `semantic` extra, run with `--gpus` | Base Agent Practice Docs wheel (no GPU, no torch) |
| `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR` | bind-mounted host dir (e.g. `/run/agent-practice-docs`) | same bind-mounted dir |
| `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` | shared token (e.g. `team-gpu`) | same token |
| `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` | (default) | `daemon` |
| `AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC` | `-1` (process never exits; the default when a settings file is in effect, `300` seconds without one) | — |
| `AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC` | `900` (default; free VRAM after 15 min idle) | — |
| `AGENT_PRACTICE_DOCS_EMBED_DEVICE` | `auto` | `auto` (match the owner when the socket ID is unset) |
| `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY` | — | `1` (never spawn a daemon) |
| `AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC` | — | `30` (wait for the owner to boot) |
| Bring-up | `agent-practice-docs embed-daemon warm` | — |

`AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC` defaults to `900` for every daemon. An idle
owner frees VRAM without exiting. Set it to `0` to keep the model resident.

Use these settings to connect the containers to the same socket.

- **One socket per machine.** By default, the socket filename hashes the user ID, device
  component, model, revision, dimensions and protocol version, so compatible installs
  rendezvous whatever their install paths. Set the same
  `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` token on every container to partition the
  rendezvous name explicitly (it also subsumes the device policy).
- **Same uid, default no-userns-remap.** `SO_PEERCRED` compares the peer uid, so
  all sharers must run as the same uid and see host uids (no user-namespace
  remapping). Connections otherwise report the daemon as unavailable.
- **Device policy.** Without a pinned `SOCKET_ID`, the socket digest keys on the
  requested device policy. All sharers must therefore set the same
  `AGENT_PRACTICE_DOCS_EMBED_DEVICE`, normally `auto`, or they land on different sockets.
  With a pinned `SOCKET_ID`, the token overrides device policy in the socket
  name. A client with a different policy connects to the shared daemon and
  receives a warning.

Start the owner with `agent-practice-docs embed-daemon warm`. Connect-only clients wait for
it, up to `AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC`, without ever spawning their own
model. `warm` blocks until the model is `ready` or the wait budget expires. The
default budget is 300 seconds. When the first run has to download the model, it
can time out and return a non-ready status with a nonzero exit code. Run it
again after the download finishes.

**Daemon control is owner-only across containers.** `agent-practice-docs embed-daemon
stop`/`kill` manage the daemon via its recorded PID, which is meaningful only in the
owner's process namespace. A client whose settings make it connect-only refuses these
commands because that PID could name a different process in its namespace. Stop or
restart the shared daemon from the owner container.

When the model is unloaded after `AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC` of idle time,
the daemon logs an INFO line. The next query then has a one-time cold-load
stall.

**Status file for external observers.** Each daemon publishes
`embed-<digest>.sock.status.json` next to its socket in
`AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`. It atomically replaces the JSON snapshot, which
includes the loader state, `pid`, `written_at`, and `schema_version`. A host
supervisor can poll it to track readiness and VRAM without torch or
`nvidia-smi`. Polling the daemon's `status` operation or reading the file leaves
model loading alone. Use `agent-practice-docs embed-daemon warm` or
`agent-practice-docs embed-daemon up` to load the model. See
[Retrieval & Semantic Stack](architecture/retrieval-semantic.md) for the full
field schema.

**Reading loader state from a supervisor.** `agent-practice-docs embed-daemon loader-status`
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

- **Read when:** Running Agent Practice Docs as a user or configuring an MCP client.
- **Search terms:** user manual, quick start, CLI help, MCP setup, baseline, shared daemon
