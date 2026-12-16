---
Kind: feature
Status: active
Last verified: 2026-12-15
Actors: [human, llm]
Surfaces: [cli]
---

# Install and remove host plugins

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-15
- **Read when:** You need to preview, install or remove the CLI and plugins across Claude Code, Codex, Grok and Antigravity.

## Sub-features

- `feat.install-dry-run` (human, llm / cli) previews CLI and plugin commands for any subset of the four hosts without touching host state.
- `feat.install-all-hosts` (human, llm / cli) stages and registers plugins for `claude`, `codex`, `grok` and `agy` through one installer contract.
- `feat.install-writing-docs` (human, llm / cli) installs or removes the standalone `writing-docs` plugin alone or alongside the core plugin.
- `feat.install-uninstall` (human, llm / cli) removes plugin registrations and the managed CLI cleanly.
- `feat.install-acp-entry` (human, llm / cli) prints the JSON MCP server entry for an Agent Client Protocol client.

## How to get to it

Run `./install.sh` or `just install` from the repository checkout root. Use `--dry-run` to preview actions or isolate `HOME`, `XDG_DATA_HOME`, `AGENT_PRACTICE_DOCS_DIST_DIR` and `PATH` in a scratch directory when exercising host CLIs.

## Driving it

1. Run `sh ./install.sh local --host all --dry-run`. Expect exit 0 and planned build and registration lines for `claude`, `codex`, `grok` and `agy` without creating files in the staging directory.
2. Run `sh ./install.sh local --skip-cli --host claude,grok --with-writing-docs --dry-run`. Expect exit 0 and planned steps for both `agent-practice-docs` and `writing-docs` on `claude` and `grok` only.
3. Run `sh ./install.sh local --host all --uninstall --dry-run`. Expect exit 0, uninstall commands for all four hosts, a step to remove the local CLI link and a legacy `uv tool uninstall agent-practice-docs` step.
4. Run `sh ./install.sh writing-docs --host agy --dry-run`. Expect exit 0 and `agy plugin validate` followed by `agy plugin install`.
5. Run `sh ./install.sh local --host invalid --dry-run`. Expect exit 2 and `Invalid host:` on stderr.
6. Run `just install-agent-practice-docs acp`. Expect exit 0 and a JSON object naming `agent-practice-docs`, with a command under `runtime-<hash>/bin/` and `"args": ["mcp"]`.

## Gotchas

The local plugin and installed CLI start a built runtime from
`${XDG_DATA_HOME:-$HOME/.local/share}/agent-practices/agent-practice-docs` by default.
Use `AGENT_PRACTICE_DOCS_RUNTIME_ROOT` to select another directory outside the checkout.
Reinstall to run code from a newer checkout revision.

`--host auto` registers only hosts found on `PATH`; passing `--host all` without `--dry-run` fails before registration if any of the four host CLIs is missing. Set `AGENT_PRACTICE_DOCS_DIST_DIR` to a scratch path when testing builds so live host marketplaces under `$XDG_DATA_HOME` stay untouched.
