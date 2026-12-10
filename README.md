---
kind: process
status: active
last_verified: 2026-12-01
---

# Agent Practice Docs

Agent Practice Docs indexes a Git repository's Markdown so you can search documents, follow links, and check document health from the CLI or an MCP client.

If you have a source archive and repository access, clone the
[Agent Practice Docs repository](https://github.com/sengine-team/agent-practice-docs) for the
manual, contributor guidance, and checkout commands. If you already installed
Agent Practice Docs, run `agent-practice-docs --help` or `agent-practice-docs mcp --help`.

## Quick start

You need Git, Bash, [just](https://just.systems) and [uv](https://docs.astral.sh/uv/) 0.11.16 or later on Linux,
macOS or WSL. uv supplies Python 3.13. Semantic search runs on Linux only; WSL2 should work but
has not been tested. Elsewhere search is keyword-only.

Install the CLI, and the plugin for each of Claude Code and Codex that is on your `PATH`:

```sh
git clone https://github.com/sengine-team/agent-practice-docs
cd agent-practice-docs
just install-local
```

Then set up your own Git repository. Run these at its root:

```sh
agent-practice-docs context-init --repo .
agent-practice-docs reindex --repo .
agent-practice-docs search retrieval --repo . --limit 3
agent-practice-docs check --strict --summary --repo .
```

`context-init` writes the starting files, `reindex` builds the index in
`.agent-practice-docs/`, and `search` finds the `AGENT-PRACTICE-DOCS.md` that `context-init`
wrote. `check` exits 1 on unbaselined errors even without `--strict` (`--strict` is kept for
compatibility) and exits 0 when only warnings or advisories are reported. The
[first-run walkthrough](docs/user-manual.md#start-a-documentation-set) explains each step and
the advisories a new repository reports.

From the `agent-practice-docs` checkout, you can check the checkout itself without installing
anything:

```bash
uv run --locked --no-default-groups agent-practice-docs check --strict --summary --repo .
```

With the CLI installed, run these commands at the root of the Git repository
whose documents you want to read. For example, to trace recovery instructions:

```sh
agent-practice-docs search recovery --limit 3
# Use a path from the search results in both commands.
agent-practice-docs show docs/runbooks/restore.md --body-mode full
agent-practice-docs neighbors docs/runbooks/restore.md
agent-practice-docs check --types dangling --strict --summary
```

Search locates candidates. Read the selected document and its lifecycle caution
before relying on it. Neighbors shows which documents link to it and which
paths it cites. The last command checks the repository for broken references
and exits nonzero on a blocking finding.

## Where to go next

- [Start a documentation set](docs/user-manual.md#start-a-documentation-set) to initialize an existing Git repository and write its first runbook.
- [User manual](docs/user-manual.md) for search, check baselines, configuration, and MCP setup.
- [Uninstall](docs/user-manual.md#uninstall) and [troubleshooting](docs/user-manual.md#troubleshooting) when something goes wrong.
- [Engine architecture](docs/architecture/agent-practice-docs-engine.md) and its [diagrams](docs/diagrams/README.md) for how the CLI, MCP server and embedding daemon fit together.
- One settings file per machine decides how semantic search runs: see [Machine semantic settings](docs/user-manual.md#machine-semantic-settings) to choose shared, in-process or lexical search and check it with `config show`.
- [Agent and contributor entry point](AGENTS.md) for project checks and documentation rules.
- [Agent Practice Builds](https://github.com/sengine-team/agent-practice-builds/blob/master/docs/manual.md) explains how to include the documentation check in a project’s existing build recipes.
- [Release notes and tags](https://github.com/sengine-team/agent-practice-docs/releases) for published versions.
- Run `uv run --locked --no-default-groups agent-practice-docs --help` to see the available commands.

## Install

Install from this checkout, an explicit Git ref, or a verified Agent Practice Docs
wheel. Use the explicit source or wheel path when installing the private distribution.

From an authenticated checkout on macOS, Linux, or inside WSL, run the
installer with Bash and uv available on your PATH. Semantic search is Linux only;
WSL2 should work but is untested. Other platforms use lexical search. See
[platform support](docs/user-manual.md#machine-semantic-settings). For a CLI-only install:

```sh
sh ./install.sh local --host none
```

For the standalone writing plugin, run `sh ./install.sh writing-docs --host codex`.
Replace `codex` with `claude`, `grok`, or `agy` to select another installed host.
In WSL, run the command inside the distribution that contains the host CLI.

Run `just install-agent-practice-docs codex` or `just install-agent-practice-docs claude` for the
Agent Practice Docs plugin. Use `just install-agent-practice-docs agy` to register the MCP tools in
Antigravity or `just install-agent-practice-docs grok` to register them in Grok.
For an Agent Client Protocol client, `just install-agent-practice-docs acp` prints the server
entry to include in the session’s `mcpServers` list. These commands use the
current checkout. Keep it available while the agent uses it.

The root Codex and Claude manifests both declare the semantic MCP server. Local
host installs should still use `just install-local`, host-specific `just install-*`
recipes, or `./install.sh`. These commands generate minimal `dist/claude-*` and
`dist/codex-*` marketplace artifacts with local checkout MCP bindings. The
development installs work without a published tag and do not copy the whole repo.

See [installation options](docs/user-manual.md#install) for CLI-only,
repo-pinned, and host-specific installs. For the separate writing-docs plugin, run
`just install codex` from the checkout, or substitute `claude`, `grok` or `agy`.
See [writing-docs installation](docs/user-manual.md#install-writing-docs).

## Entry points

| Entry point | Use |
| --- | --- |
| `agent-practice-docs` | CLI and private Python distribution |
| `agent-practice-docs mcp` | Run the MCP server over stdio. |

The [refactor and rename plan](docs/plans/2026-11-29-agent-practice-docs-refactor.md)
tracks the release transition.
