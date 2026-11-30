---
kind: process
status: active
last_verified: 2026-11-29
---

# Docgraph

Docgraph indexes a Git repository's Markdown so you can search documents, follow links, and check document health from the CLI or an MCP client.

If you have a source archive and repository access, clone the
[Docgraph repository](https://github.com/sengine-team/docgraph-mcp) for the
manual, contributor guidance, and checkout commands. If you already installed
Docgraph, run `docgraph --help` or `docgraph mcp --help`.

## Quick start

Run this from a Docgraph checkout with Git and uv 0.11.16 or later. uv uses
Python 3.13 or later and installs the locked dependencies into the checkout's
virtual environment.

```bash
uv run --locked --no-default-groups docgraph check --strict --summary --repo .
```

The report starts with `total=<count>` and groups findings by type and
severity. A successful strict check exits 0. It can still report warnings
such as stale documents.

## Where to go next

- [User manual](docs/user-manual.md) for search, check baselines, configuration, and MCP setup.
- [Agent and contributor entry point](AGENTS.md) for project checks and documentation rules.
- [Release notes and tags](https://github.com/sengine-team/docgraph-mcp/releases) for published versions.
- Run `uv run --locked --no-default-groups docgraph --help` to see the available commands.

## Install

Run `just install-docgraph codex` or `just install-docgraph claude` for the
Docgraph plugin. Use `just install-docgraph agy` to register the MCP tools in
Antigravity or `just install-docgraph grok` to register them in Grok.
For an Agent Client Protocol client, `just install-docgraph acp` prints the server
entry to include in the session’s `mcpServers` list. These commands use the
current checkout. Keep it available while the agent uses it.

The root Codex and Claude manifests both declare the semantic MCP server. Local
host installs should still use `make install`, host-specific `make install-*`
targets, or `./install.sh`. These commands generate minimal `dist/claude-*` and
`dist/codex-*` marketplace artifacts with local checkout MCP bindings. The
development installs work without a published tag and do not copy the whole repo.

See [installation options](docs/user-manual.md#install) for CLI-only,
repo-pinned, and host-specific installs. For the separate writing-docs plugin, run
`just install codex` from the checkout, or substitute `claude`, `grok` or `agy`.
See [writing-docs installation](docs/user-manual.md#install-writing-docs).

## Entry points

| Entry point | Use |
| --- | --- |
| `docgraph` | CLI, Python import, and distribution for this checkout |
| `docgraph mcp` | Run the MCP server over stdio. Published releases through v0.12.x use `docgraph-mcp`. |

The [refactor and rename plan](docs/plans/2026-11-29-docgraph-refactor.md)
tracks the release transition.
