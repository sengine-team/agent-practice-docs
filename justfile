set positional-arguments

# List available recipes.
default:
    @just --list

# Install the standalone writing-docs plugin for claude, codex, grok, or agy.
install agent:
    @./install.sh writing-docs --host "$1"

# Install the Docgraph plugin for codex/claude, register MCP for grok, or print its ACP session entry.
install-docgraph agent:
    #!/bin/sh
    set -eu
    case "$1" in
        codex|claude) exec ./install.sh local --skip-cli --host "$1" ;;
        grok) command -v grok >/dev/null || { echo 'Install the Grok CLI first.' >&2; exit 1; } ;;
        acp) ;;
        *) echo 'Usage: just install-docgraph {codex|claude|grok|acp}' >&2; exit 2 ;;
    esac
    server=$(uv run --locked python -c 'from pathlib import Path; import sys; print(Path(sys.executable).with_name("docgraph"))')
    if [ "$1" = grok ]; then
        exec grok mcp add --scope user docgraph -- "$server" mcp
    fi
    python3 -c 'import json, sys; print(json.dumps({"name": "docgraph", "command": sys.argv[1], "args": ["mcp"], "env": []}))' "$server"
