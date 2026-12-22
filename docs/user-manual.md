---
kind: process
status: active
last_verified: 2026-12-15
---

# Agent Practice Docs user manual

Agent Practice Docs indexes the Markdown in a Git repository so you and your coding agents can
search it, follow its links and check its health. This manual takes you from a fresh machine to
a checked repository, then covers MCP setup, semantic search, upgrades, removal and common
problems.

- [Check the prerequisites](#before-you-install)
- [Install the CLI and host plugins](#install)
- [Run it in a repository for the first time](#start-a-documentation-set)
- [Keep documentation outside an upstream checkout](#keep-documentation-in-a-sidecar)
- [Search and inspect a document](#search-and-inspect-a-document)
- [Check a repository in CI](#check-a-repository-in-ci)
- [Connect an MCP client](#connect-an-mcp-client)
- [Configure Markdown indexing](#configure-markdown-indexing)
- [Enable hybrid search](#hybrid-search-optional) and
  [run the shared embedding daemon](#run-the-shared-embedding-daemon)
- [Upgrade an existing repository](#upgrade-an-existing-repository), including
  [upgrading from 0.14.1](#upgrading-to-the-layered-package-layout)
- [Use Agent Practice Docs with Superpowers](#use-agent-practice-docs-with-superpowers)
- [Uninstall](#uninstall)
- [Troubleshooting](#troubleshooting)

To see how the parts fit together, read the
[engine architecture](architecture/agent-practice-docs-engine.md#how-the-parts-fit-together)
and its [diagrams](diagrams/README.md).

## Before you install

You need these on every platform:

- **Python 3.13 or later.** uv installs it for you if it is missing.
- **uv 0.11.16 or later**, from [docs.astral.sh/uv](https://docs.astral.sh/uv/). The installer
  stops with `uv is required` when uv is not on `PATH`.
- **Git**, and a clone of the
  [Agent Practice Docs repository](https://github.com/sengine-team/agent-practice-docs).
- **Bash and just.** `install.sh` re-runs itself under Bash when you start it with `sh`.
  The repository's commands live in its justfile. Without
  [just](https://just.systems), run `./install.sh local` in place of `just install-local`.
- **A host CLI**, if you want the plugin. The installer looks for `claude`, `codex`,
  `grok` and `agy` on `PATH`.

The installer runs on Linux, macOS and WSL. Semantic search runs on Linux only; WSL2 runs a
Linux kernel and should work, but has not been tested. On macOS, search stays lexical
(keyword only). The first semantic run downloads the
`BAAI/bge-m3` model, about 5 GB on a cold cache. To skip semantic search entirely, see
[Machine semantic settings](#machine-semantic-settings).

## Install

For most people, one command from the checkout installs everything: the CLI, and the plugin
for each agent host it finds.

```bash
git clone https://github.com/sengine-team/agent-practice-docs
cd agent-practice-docs
just install-local
```

`just install-local` runs `./install.sh local`, which does three things:

1. **Installs the CLI.** It links `agent-practice-docs` in uv's tool bin directory, normally
   `~/.local/bin`, to the local runtime. The runtime includes the `[semantic]` extra with
   Torch and sentence-transformers.
2. **Installs the agent plugin for each host on `PATH`.** It stages the host files under
   `${XDG_DATA_HOME:-~/.local/share}/agent-practices/agent-practice-docs/`.
   On Claude Code and Codex, it registers the local marketplace and checks that
   `agent-practice-docs@agent-practice-docs-local` is installed and enabled.
   For Codex it then runs `agent-ops trust-codex-hooks --plugin <plugin>@<marketplace>` so new
   sessions do not stop at "Hooks need review", and only warns if `agent-ops` is missing or too old.
   A host whose command is missing is skipped with a message.
3. **Prints `Done.`**

The CLI and the plugin's MCP server use the same installed runtime. The build makes a wheel and
installs it with the locked dependencies into
`${XDG_DATA_HOME:-~/.local/share}/agent-practices/agent-practice-docs/runtime-<hash>/`.
Dependency files are copied, even when your uv configuration sets another link mode, so clearing
the uv cache cannot break an installed runtime. The hash covers the wheel, the lock and the install
options, so editing the checkout or switching branches never changes an installed CLI or a running
server. Run `just install-local` again to pick up changes,
then start a new agent session so the host loads the plugin.

Check the install:

```bash
agent-practice-docs --help
agent-practice-docs config show
```

If the shell cannot find `agent-practice-docs`, run `uv tool update-shell` and open a new shell.

### Choose an install mode

`install.sh` takes a mode and options. `./install.sh --help` lists them all.

| Mode | What it installs | When to use it |
|---|---|---|
| `local` | A CLI link to a built runtime with `[semantic]` | You work from a checkout. `just install-local` uses this mode. |
| `repo` | The CLI from a pinned Git ref, with `[semantic]` | You want a fixed release. This is the default when you run `./install.sh` with no mode. |
| `client` | The base CLI, without Torch, from a published wheel | The machine uses a shared embedding daemon that another install owns. |
| `bridge` | Only the host plugin and an `agent-practice-docs` shim in `~/.local/bin` | Your executable handles `mcp` for the plugin and `cli ARGS` for the shim. |

Set `AGENT_PRACTICE_DOCS_BRIDGE_COMMAND` to the absolute path of your bridge executable.
By default, the installer looks for `agent-practice-docs-host-bridge` on `PATH`, then in `~/.local/bin`.
Client installs use `--wheel-dir` or the wheels in `${XDG_CACHE_HOME:-$HOME/.cache}/agent-practice-docs/wheels`.
For a custom daemon, set `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR` and
`AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` to the directory and token used by its owner.
The client plugin defaults to `shared-cpu` or `shared-gpu` according to `--client-device`.

By default, the installer registers the plugin with each host it finds on `PATH`.
Use `--host all` to require Claude, Codex, Grok and Antigravity. To select a subset,
pass a comma-separated list or repeat `--host`. The older `both` value selects Claude and Codex.

```bash
./install.sh local --cli-only                        # Same as --host none
./install.sh local --skip-cli --host grok,agy        # Install host plugins only
just install local --host codex --with-writing-docs  # Include the writing plugin
./install.sh local --host all --dry-run              # Preview the commands
```

`just install` accepts the same options as `./install.sh`. Run `just --list` for
shortcuts such as `just install-cli-local` and `just install-codex-plugin-repo`.

### Install a pinned release

Repo mode installs from a Git ref that already exists on the remote: a semver tag or a full
40-character commit SHA. The installer checks the ref before installing. Without `--ref`, it
uses the pin in `release-pin.txt`, which was `13aa7947c1f8e1e6fe271a14d9360d2b9adcd440` when
this manual was written.

```bash
AGENT_PRACTICE_DOCS_REPO_REF="$(cat release-pin.txt)" just install-repo
./install.sh repo --ref "$(cat release-pin.txt)"
```

Check a changed pin without installing anything:

```bash
AGENT_PRACTICE_DOCS_REPO_REF="$(cat release-pin.txt)" just repo-ref-check
```

Use `./install.sh repo --dry-run --skip-ref-check` only for an offline preview of the
commands. Release checks should validate the remote ref.

After a repo-mode plugin install, the installer warms the plugin's environment. It runs
`agent-practice-docs warm` through `uvx` with `AGENT_PRACTICE_DOCS_SEMANTIC_MODE=inproc`. That
installs the `[semantic]` dependencies and downloads the model before the first session, and
blocks until the download finishes. If the warm-up fails, the tools still register and search
stays lexical until the cause is fixed. Local, client and bridge modes skip this step.

### Install a client that uses a shared daemon

Client mode installs the base package, without Torch, from a wheel the daemon's owner
published. Select the wheel by version. This example installs the 0.15.1 wheel and leaves host
plugins alone:

```bash
./install.sh client --host none --wheel-dir /path/to/wheels \
  --wheel-version 0.15.1
```

To publish the wheel without installing it, run
`./install.sh client --skip-cli --host none --publish-wheel --wheel-dir DIR`.
The installer never
replaces a wheel that is already published under the same version, so bump the version in
`pyproject.toml`, or use a new `--wheel-dir`, before publishing changed code.

### Run without installing

Run the CLI or the MCP server once with `uvx`:

```bash
uvx --from "agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@13aa7947c1f8e1e6fe271a14d9360d2b9adcd440" agent-practice-docs --help
uvx --from "agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@13aa7947c1f8e1e6fe271a14d9360d2b9adcd440" agent-practice-docs mcp
```

Inside the checkout, `uv run agent-practice-docs ...` uses the checkout's `.venv`. Restore that
environment with `uv sync --locked --reinstall-package agent-practice-docs`.

### How the plugins start the MCP server

The MCP server initializes lazily after the host handshake. Generated plugin manifests include
extended startup and tool timeouts for the first semantic indexing. Local and client entries
start an installed console script by absolute path: local entries use
`runtime-<hash>/bin/agent-practice-docs` under the runtime root, and client entries use the uv
tool bin directory. Both pass `mcp`. Repo-pinned entries put the version pin in a `uvx` command.

A local runtime venv holds a wheel built from the checkout plus the semantic stack at the
versions in `uv.lock`. It is never changed after it is built; a rebuild with different content
makes a new one. Old runtimes stay until you delete them, because a running server may still use
one. The default runtime root is `${XDG_DATA_HOME:-$HOME/.local/share}/agent-practices/agent-practice-docs`.
Set `AGENT_PRACTICE_DOCS_RUNTIME_ROOT` to relocate it. The CLI link, local plugins and ACP entry
can reuse the same runtime. Reinstall after checkout edits to select a new runtime.
The build refuses `AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR` or
`AGENT_PRACTICE_DOCS_RUNTIME_ROOT` values inside the checkout.
Starting the script directly lets you run `uv cache prune` while the server runs; a running uv
process would hold a shared lock on the uv cache until the session ends.

Check the generated local MCP startup without reloading a host:

```bash
just mcp-startup-smoke
```

That recipe uses a temporary fixture repository and disables semantic embeddings, so the check
stays deterministic. To try the generated local manifests against this checkout with semantic
indexing on, run `just mcp-dogfood`.

### Install the plugin in other hosts

`just install-agent-practice-docs <host>` uses a runtime built from the current checkout.

- `codex`, `claude`, `grok` and `agy` run `./install.sh local --skip-cli --host <host>`.
  Each plugin includes the documentation skills and MCP tools.
- `acp` builds or reuses the local runtime and prints the server entry for an Agent Client
  Protocol session's `mcpServers` list.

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
Grok replaces existing registrations named `writing-docs` when you reinstall.
Start a fresh agent session after installing.

Use `write-readably` to draft a document, get a substantive review, revise and hand long-form
human prose to `readability-editor`. Use `edit-for-readability` to edit existing prose. Both
skills preserve the project's required headings and any Superpowers plan structure. Short
structured operational docs (`docs/features/*.md` walkthroughs, runbooks, checklists, templates)
and code/table-heavy files skip the LLM `readability-editor` rewrite loop by default while keeping
fast deterministic `writing check` lints active.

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

If you already get writing-docs through another plugin, choose a single provider for the two skills
and editor when migrating. The other plugin may manage personal output styles, prompt reminders, and
host-wide instructions. This standalone package registers zero prompt hooks. Check the active
provider in your host's plugin list before retiring the old registration.

## Start a documentation set

This walkthrough sets up a Git repository, writes its first runbook, and ends with a passing
strict check. It needs an existing Git repository; in a new directory, run `git init` first.
Run every command from the repository root. Each step shows what a fresh
repository printed when this manual was tested.

1. **Turn semantic search off for now (optional).** Indexing works without the model, and the
   first semantic run downloads about 5 GB. To keep this first run keyword-only, set the
   variable in your shell. Leave it unset to use semantic search as the
   [machine settings](#machine-semantic-settings) decide.

   ```bash
   export AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1
   ```

   Run `unset AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC` when you want semantic search back.

2. **Write the starting files.** `context-init` writes only files that are missing.

   ```bash
   agent-practice-docs context-init --repo .
   ```

   Run it on the root of a git repository. It refuses a directory that is not in a git
   repository, and it refuses a subdirectory of one and names the root to use instead.
   Pass `--allow-non-git` to write into a directory that is not a git repository. When a
   launcher sets `AGENT_PRACTICE_DOCS_HOST_CWD` to the caller's directory, a relative
   `--repo`, including the default `.`, is read from there.

   It creates `docs/context/`, `docs/plans/`, `docs/specs/`, `AGENTS.md`,
   `AGENT-PRACTICE-DOCS.md`, `agent-practice-docs.toml` and a `CLAUDE.md` that links to
   `AGENTS.md`. The index is kept in `.agent-practice-docs/`, so keep it out of Git:

   ```bash
   echo '.agent-practice-docs/' >> .gitignore
   ```

3. **Create a document from a template.**

   ```bash
   agent-practice-docs new runbook restore --repo .
   ```

   It prints the new path, which starts with today's date, such as
   `docs/runbooks/2026-12-01-restore.md`, and the commands to run next. The steps below use
   that example path; use the one your command printed. The six built-in templates are `research`, `spec`, `plan`, `runbook`, `decision`
   and `issue`. A repository's own `docs/<kind-directory>/TEMPLATE.md` replaces the built-in
   one.

4. **Fill the placeholders and link the document.** Replace each `<...>` placeholder. The
   **Relates to** line holds the link `<relative/path.md>`, which the check reports as a
   dangling error until you point it at a real document. Then link the new document from a
   document that governs it, such as `README.md`, so it is not reported as an orphan.

5. **Build the index.** The command prints a JSON summary with `nodes`, `edges` and
   `reindexed_at`.

   ```bash
   agent-practice-docs reindex --repo .
   ```

6. **Search and inspect.**

   ```bash
   agent-practice-docs search restore --repo . --limit 3
   agent-practice-docs show docs/runbooks/2026-12-01-restore.md --repo .
   agent-practice-docs neighbors docs/runbooks/2026-12-01-restore.md --repo .
   agent-practice-docs status --repo .
   ```

   `search` prints one line per result with its path and status, such as
   `docs/runbooks/2026-12-01-restore.md  (active)`. `status` reports the node, edge and issue
   counts and the search backend, `lexical` while semantic search is off.

7. **Check the repository.**

   ```bash
   agent-practice-docs check --summary --repo .
   ```

   `check` exits 1 when it finds an unbaselined error, even without `--strict` (`--strict` has the
   same behavior and is kept for compatibility). Warnings and advisories alone exit 0. A new
   repository still reports advisories: `orphan` for `AGENTS.md`, `CLAUDE.md` and
   `AGENT-PRACTICE-DOCS.md`, and `workflow_config` because `frontmatter_base = "master"` does not
   resolve before the first commit on `master`. A first commit on `master` clears it. If your
   default branch has another name, set `frontmatter_base` under `[workflow]` in
   `agent-practice-docs.toml`. Run `agent-practice-docs check --repo .` to list each finding.

From here, [connect your agent](#connect-an-mcp-client) so it can use the same index.

## Keep documentation in a sidecar

For an upstream repository whose working tree should stay clean, choose a companion
directory outside that checkout.

```sh
agent-practice-docs sidecar init "$UPSTREAM" "$SIDECAR"
agent-practice-docs reindex --repo "$UPSTREAM"
agent-practice-docs check --repo "$SIDECAR" --strict --summary
```

Initialization writes the link in the upstream Git common directory. It scaffolds
documentation and settings in the sidecar. Reindexing stores the index there too.
Use either root for CLI and MCP document reads. The
[sidecar walkthrough](features/sidecar-docs.md) covers path resolution and overrides.

## Search and inspect a document

This example searches the Agent Practice Docs checkout itself, through `uv run`. In your own
repository, drop the `uv run --locked --no-default-groups` prefix.

1. Search the Agent Practice Docs repository for `document lifecycle`. Each line shows a
   path, its status and, for a document past its freshness window, `stale_since`.

   ```bash
   AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1 uv run --locked --no-default-groups agent-practice-docs search "document lifecycle" --repo . --limit 3
   ```

2. Inspect a document's metadata and links. This example uses the user manual.

   ```bash
   uv run --locked --no-default-groups agent-practice-docs show docs/user-manual.md --repo .
   uv run --locked --no-default-groups agent-practice-docs neighbors docs/user-manual.md --repo .
   ```

Each search result reports a path and status. A stale or retired result can
help you research a past decision. Check the date and lifecycle metadata
before using it as current guidance.

## Check a repository in CI

Run `check` in CI to fail on blocking issues. Use JSON when another program
reads the report.

```bash
agent-practice-docs check --summary --repo .
agent-practice-docs check --json --repo .
```

`check` exits 1 whenever it reports an unbaselined error, even without `--strict`.
`--strict` keeps the same behavior for compatibility with existing scripts and CI gates.
Warnings and advisories alone exit 0. In JSON output, `summary` gives counts and `issues`
gives details. Each issue includes `id`, `rule`, `target`, `raw_target`,
`blocking_in_strict`, and `blocking_in_this_run`.

An existing repository can record its current findings in a baseline. Review and
commit the baseline, then use it in CI to fail on new blockers.

```bash
agent-practice-docs check --advisory --json --update-baseline agent-practice-docs-issues-baseline.json --repo .
agent-practice-docs check --json --baseline agent-practice-docs-issues-baseline.json --repo .
```

The second report groups baseline matches as known, new, or resolved. An issue
recorded as a warning that later becomes an error can still block the run.
`--advisory` displays errors as `ADVISORY(error)` and exits 0 even when errors exist.
Use `agent-practice-docs check --help` for the other output and filtering options.

## Connect an MCP client

The MCP server is the same program as the CLI: `agent-practice-docs mcp` serves every tool over
stdio. The [installer](#install) registers it for Claude Code and Codex through their plugins.
Without the plugin, register the server yourself:

```bash
claude mcp add --scope user agent-practice-docs -- agent-practice-docs mcp
codex mcp add agent-practice-docs -- agent-practice-docs mcp
```

Use one route per host, not both, so the host lists a single `agent-practice-docs` server. A
manual registration lacks the plugin's longer startup and tool timeouts, and the first semantic
index can download the model. Run `agent-practice-docs warm` first, or set
`mode = "lexical"` in the [machine settings](#machine-semantic-settings). Then start a new
session and check that the server connected: `claude mcp list` or `codex mcp list` names it,
and calling `agent_practice_docs_status` returns the index counts.

The server indexes the repository it starts in, or the one `--repo` names. Pass the path when the
client starts outside your Git checkout:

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
- **Last verified:** 2026-12-15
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

Graph output defaults to 100 nodes and 100 edges in JSON, or 100 edges in DOT and
Mermaid. Neighbors defaults to 50 edges. Use `--limit N` to set either bound.
For complete output, use `--all` or `--limit 0`. MCP `agent_practice_docs_graph`
and `agent_practice_docs_neighbors` accept `limit=0` for complete results.
Check the JSON graph's `truncated` flag and total counts before using it as a complete export.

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
uvx --from "agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@13aa7947c1f8e1e6fe271a14d9360d2b9adcd440" agent-practice-docs search "graph indexer"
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

In a devcontainer with a shared cache, `BAAI/bge-m3` is cached under the shared
Docker volume mounted at `/srv/cache`.

```bash
HF_HOME=/srv/cache/huggingface
HF_HUB_CACHE=/srv/cache/huggingface/hub
SENTENCE_TRANSFORMERS_HOME=/srv/cache/huggingface/hub
TRANSFORMERS_CACHE=/srv/cache/huggingface/hub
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
An invalid file does not stop search. `search`, `reindex` and `status`, in the CLI and over
MCP, run lexical-only until you fix the file. `status` shows the error as
`semantic_settings_error` and reports `semantic_mode` as `disabled`. The log gets one warning
per distinct error. With a valid file, `semantic_settings_error` is `null`.
While the file is invalid, a mode variable such as `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` does
not change this: search stays lexical. `semantic_connect_only` and the other values come from
the environment and the defaults, not from the broken file. An MCP server that started with an
invalid file keeps lexical search until its next reindex after you fix the file.

`config show` and the `embed-daemon` commands, such as `status`, `up`, `stop` and `kill`,
still stop with the error. The CLI prints one `error:` line to stderr and exits `1`. The MCP
daemon tools, such as `agent_practice_docs_semantic_daemon_ensure`, return a tool error.

**What overrides the file**

A variable overrides the file only when it is set to a non-empty value that the code acts
on. For example, `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=0` does not override `start`.
Order of precedence: variable, then file, then default.

| File key | Variables that override it, in order | Notes |
|---|---|---|
| `mode` | `AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1`, then `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` | `SEMANTIC_MODE=daemon` makes failures raise `SemanticDaemonError`. File `shared` degrades instead. `SEMANTIC_MODE=auto` maps to `shared`, `SEMANTIC_MODE=inproc` to `inproc`, and `SEMANTIC_MODE=disabled` to `lexical`. |
| `device` | `AGENT_PRACTICE_DOCS_EMBED_DEVICE` | |
| `endpoint` | `AGENT_PRACTICE_DOCS_EMBED_ENDPOINT`, `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`, `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` | Accepts `auto`, `unix:///abs/path.sock`, `tcp://host:port` or `http://host:port`. Socket dir/ID variables ignore a file endpoint and compute a local Unix socket. |
| `fallback` | `AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK` | `local` (default) falls back to the local Unix daemon when a remote endpoint is unreachable; `lexical` degrades directly to lexical search. |
| `token_file` | `AGENT_PRACTICE_DOCS_EMBED_TOKEN_FILE`, `AGENT_PRACTICE_DOCS_EMBED_TOKEN` | Shared authentication token for `tcp://` and `http://` remote daemons. |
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

### Run the shared embedding daemon

On Linux, one embedding daemon serves every client on the machine. It holds the `BAAI/bge-m3`
model and answers on a Unix socket under `$XDG_RUNTIME_DIR/agent-practice-docs/`. With the
default settings you never start it by hand: the first client with the `[semantic]` extra
starts it, and an idle daemon unloads the model after 15 minutes.

Manage it with `agent-practice-docs embed-daemon`:

| Command | What it does |
|---|---|
| `status` | Reports the socket, metadata, PID and whether the daemon is running. Starts nothing. |
| `loader-status` | Prints the model loader's state as JSON: `idle`, `loading`, `ready`, `unloaded` or `error`. Exits 1 only for `unavailable`. |
| `start` | Starts the daemon process and socket without loading the model. |
| `up` | Starts the daemon if needed, waits up to `--wait` seconds (default 300) for the model to be ready, then tries one short embedding and reports it under `probe`. `--no-spawn` waits for an existing daemon but never starts one. Exits 1 when the state is `error` or `unavailable`. |
| `warm` | The same as `up`. |
| `stop` | Asks the daemon to shut down. `--socket PATH` targets another daemon that `config show` lists. |
| `kill` | Signals the recorded daemon process after checking its metadata. Takes `--force` and `--socket PATH`. |

A first `up` downloads the model and can outlast its wait. It then prints a state other than
`ready`. Run it again once the download finishes.

To check which settings and socket a client uses, run `agent-practice-docs config show`. It only
reads: it starts no daemon.

**If you do not want a daemon.** Choose one of these in the
[machine settings file](#machine-semantic-settings):

- `mode = "lexical"` turns semantic search off for every client. Nothing loads the model and no
  daemon starts. This is the right choice on macOS and Windows.
- `mode = "inproc"` loads the model inside each client process. Each MCP server then holds its
  own copy of the model, and `config show` warns about that.
- `start = "never"` keeps the shared mode but never starts a daemon. Clients use one that
  another owner, such as a container or service, keeps running, and stay lexical when none
  answers.

For a single command, `AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1` turns semantic search off without
changing the file.

### Remote embedding daemon with automatic local fallback

To offload embeddings to a remote GPU host over a private network while falling back automatically to a local Unix-socket daemon whenever that
host is asleep or unreachable:

1. **Run the daemon on the GPU host** with `--listen <private-ip>:<port>` and `--token-file`
   (never bind `0.0.0.0`). Remote TCP/HTTP mode accepts both Protocol 4 line-delimited JSON
   (`tcp://host:port`) and HTTP POST JSON (`http://host:port`), requires token authentication,
   and rejects remote `shutdown` requests so systemd owns the service lifecycle. Templates live
   in `deploy/systemd/agent-practice-docs-embed.service` and `deploy/systemd/embed-server.env`.
2. **Point clients at the remote endpoint** in `~/.config/agent-practice-docs/config.toml`
   (see `deploy/systemd/client-config.toml`). Replace the example address with your server's private address.

```toml
[semantic]
mode = "shared"
endpoint = "tcp://192.0.2.10:8742"
token_file = "~/.config/agent-practice-docs/embed-remote.token"
fallback = "local"
start = "auto"
unload_after = "15m"
```

Clients try the remote daemon first with a fast TCP connect timeout (default `1s`, configurable
via `AGENT_PRACTICE_DOCS_EMBED_REMOTE_CONNECT_TIMEOUT_SEC`). On connect or transport failure,
clients record a short retry cooldown (`AGENT_PRACTICE_DOCS_EMBED_REMOTE_COOLDOWN_SEC`, default
`30s`) and fall back to the local Unix-socket daemon automatically (`fallback = "local"`), or
degrade directly to lexical search (`fallback = "lexical"`). A busy remote daemon
(`DaemonBusyError`) keeps the request on the remote path, preventing double model loads.
The cooldown is per process and endpoint. It applies when a local Unix fallback is supported.
`start = "never"` prevents spawning a local daemon. `http://` and `tcp://` are both
unencrypted transports, so use a trusted private network. Use `embed-daemon status` to see the
remote endpoint, reachability and fallback setting.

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
can time out. It then prints a non-ready state such as `loading` and still
exits 0; only an `error` or `unavailable` state exits 1. Run it again after the
download finishes.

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

Release 0.14.1, Git tag `v0.14.1`, is the last release with the flat module layout. Release
0.15.0, Git tag `v0.15.0`, is the first with layered subpackages, and its semantic search reads a
[machine settings file](#machine-semantic-settings). To tell the two apart, run
`agent-practice-docs config show`: only the layered layout has that command. The `agent-practice-docs` command, its
options and the MCP tools are unchanged. Four things that name modules or sockets changed:

| What | In 0.14.1 | Now |
|---|---|---|
| Console script | `agent_practice_docs.cli:app` | `agent_practice_docs.interfaces.cli:app` |
| Daemon command | `python -m agent_practice_docs.embed_daemon serve` | `python -m agent_practice_docs.semantic.daemon serve` |
| `ensure_daemon` import | `agent_practice_docs.embed_daemon` | `agent_practice_docs.semantic.control` |
| Default socket name | included the install path | the same for every install on the machine |
| Socket name with `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` set | set by the pin | unchanged: the same name as in 0.14.1 |

Two exit codes changed. Without a terminal and without `--yes`, `cleanup --apply` now exits 2
instead of 1. `doc-retirer apply` with a `--plan-id` that does not match the plan, or with a
declined confirmation, also exits 2 instead of 1. Each now prints one `error:` line; before, a
second, empty `error: ` line followed it. Scripts that test for exit code 1 need updating.

Upgrade in this order:

1. **Stop the old daemon with the old CLI**, before you reinstall:

   ```bash
   agent-practice-docs embed-daemon stop
   ```

   If you already upgraded, stop it with the new CLI; from 0.15.1, `stop` and `kill` accept a
   daemon that runs the 0.14.1 module, and `stop` still needs the daemon's nonce. Where the old
   daemon is depends on the socket name:

   - With `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` set, as in the owner-container setup, the
     socket keeps its name. New clients reuse the old daemon on it until it stops, so run
     `agent-practice-docs embed-daemon stop`, before or after the upgrade.
   - Without the pin, the old daemon is on another socket. `config show` lists it under
     `other daemon`; stop it with `agent-practice-docs embed-daemon stop --socket <path>`.

   A 0.14.1 daemon exits on its own after its idle timeout, 300 seconds by default, unless it
   was started with `AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC=-1`, which keeps it running until
   it is stopped. A 0.15.x daemon started under a settings file also keeps running until it is
   stopped.

2. **Reinstall the CLI and plugins** with the same mode you used before. From a checkout on
   the new code, run `just install-local`. For a pinned install, run `./install.sh repo --ref` with
   the tag or commit SHA of the release you are moving to. The reinstall writes a new console
   script. In 0.15.0 an old script failed with `ModuleNotFoundError: No module named
   'agent_practice_docs.cli'`; from 0.15.1, a compatibility module keeps it working until you
   reinstall. That module will be removed in 0.16.0. In a checkout, also run `uv sync`.

3. **Update code that imports the package.** An owner container entrypoint that starts the
   shared daemon must import `ensure_daemon` from `agent_practice_docs.semantic.control`. Other
   modules moved too; the [package layers](architecture/agent-practice-docs-engine.md#package-layers)
   list where each one lives now.

4. **Check the result.** Start a new agent session, then run:

   ```bash
   agent-practice-docs config show
   agent-practice-docs embed-daemon status
   ```

   The first client with the `[semantic]` extra starts a daemon on the new socket.

#### Stop the daemon before every reinstall

Stop the daemon before every reinstall, not only for this upgrade. One daemon serves every
install on the machine, and a 0.15.x daemon under a settings file never idles out. A reinstall that keeps the
same daemon protocol would leave it running the previous release's code while the install
replaces the files under it.

From 0.15.1, `./install.sh` and `just install-local` print a notice and run the installed
`agent-practice-docs embed-daemon stop` before replacing the CLI. A
stop that fails, for example on a connect-only client or with no daemon running, does not fail
the install. For any other reinstall, run `agent-practice-docs embed-daemon stop` yourself.

From 0.15.1 the daemon records its release in its metadata and status files. When the running
daemon is from another release, `config show` prints a warning and clients log one, then keep
using it. A daemon from 0.15.0 or older records no release and is reported as "0.15.0 or older".
A connect-only client cannot stop the owner's daemon, so it advises asking the daemon's owner to
restart it, and logs the mismatch at info level instead of printing a warning on every command.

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


## Uninstall

Remove the parts in this order: the daemon, the agent plugins, then the CLI.

1. **Stop the daemon**, if one runs:

   ```bash
   agent-practice-docs embed-daemon stop
   ```

2. **Remove the registrations and CLI.** Run `./install.sh --uninstall --host auto`.
   Add `--with-writing-docs` if you installed the companion plugin. To keep the
   CLI and remove only selected host plugins, use a command such as
   `./install.sh --uninstall --skip-cli --host claude,codex`. For a standalone
   writing-docs installation, run `./install.sh writing-docs --uninstall --host auto`.

3. **Remove the data you no longer want.** Each indexed repository has its index in
   `.agent-practice-docs/`. The machine settings file is
   `${XDG_CONFIG_HOME:-~/.config}/agent-practice-docs/config.toml`. Private memory lives in
   `agent-practice-docs/` under `${XDG_CONFIG_HOME:-~/.config}` and
   `${XDG_STATE_HOME:-~/.local/state}`. The model stays in the Hugging Face cache, normally
   `~/.cache/huggingface`, where other tools may share it.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `agent-practice-docs: command not found` | uv's tool directory is not on `PATH` | Run `uv tool update-shell` and open a new shell. `uv tool dir --bin` prints the directory. |
| `uv is required` from `install.sh` | uv is not on `PATH` | Install uv from [docs.astral.sh/uv](https://docs.astral.sh/uv/). |
| `ModuleNotFoundError: No module named 'agent_practice_docs.cli'` | The console script is from 0.14.1 | Reinstall. See [upgrading from 0.14.1](#upgrading-to-the-layered-package-layout). |
| The installer stops with `registration verification failed` | The host CLI did not record the plugin | Run the command it prints, such as `./install.sh local --skip-cli --host codex`. |
| The agent lists no `agent_practice_docs_*` tools | The session started before the install, or the plugin is disabled | Start a new session. Check `claude plugin list` or `codex plugin list`. Run `just mcp-startup-smoke` from the checkout. |
| Search reports backend `lexical` with a reason | No daemon answered, or semantic search is off | Run `agent-practice-docs config show`. The reason names the fix; see [Machine semantic settings](#machine-semantic-settings). |
| `AGENT_PRACTICE_DOCS_CONFIG points at <path>, which does not exist` | The variable names a missing file | Create the file, or unset the variable. |
| `embed-daemon stop` refuses | The settings make this client connect-only, or the daemon is from 0.14.1 | Stop the daemon from its owner, or see [upgrading from 0.14.1](#upgrading-to-the-layered-package-layout). |
| A new document fails `check --strict` with `dangling ... -> relative/path.md` | The template's **Relates to** placeholder is still there | Point the link at a real document. |
| `workflow_config ... frontmatter_base 'master' does not resolve` | The repository has no `master` branch yet | Commit to `master`, or set `frontmatter_base` under `[workflow]` to your default branch. |
| Semantic search never turns on, on macOS or Windows | The shared daemon needs Linux | Use WSL2, or set `mode = "lexical"`. |

## Agent Index

- **Read when:** Installing, running, upgrading or removing Agent Practice Docs as a user, or
  configuring an MCP client.
- **Search terms:** user manual, install, prerequisites, first run, quick start, CLI help, MCP
  setup, baseline, shared daemon, embed-daemon, upgrade from 0.14.1, uninstall, troubleshooting
