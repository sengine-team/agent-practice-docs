set positional-arguments

# List available recipes.
default:
    @just --list

# Install the standalone writing-docs plugin for claude, codex, grok, or agy.
install agent:
    @./install.sh writing-docs --host "$1"

# Install the Agent Practice Docs plugin for codex/claude, register MCP for grok/agy, or print its ACP session entry.

install-agent-practice-docs agent:
    #!/bin/sh
    set -eu
    case "$1" in
        codex|claude) exec ./install.sh local --skip-cli --host "$1" ;;
        grok|agy) command -v "$1" >/dev/null || { echo "Install the $1 CLI first." >&2; exit 1; } ;;
        acp) ;;
        *) echo 'Usage: just install-agent-practice-docs {codex|claude|grok|agy|acp}' >&2; exit 2 ;;
    esac
    server=$(uv run --locked python -c 'from pathlib import Path; import sys; print(Path(sys.executable).with_name("agent-practice-docs"))')
    case "$1" in
        grok) exec grok mcp add --scope user agent-practice-docs -- "$server" mcp ;;
        agy) exec agy mcp add agent-practice-docs "$server" mcp ;;
    esac
    python3 -c 'import json, sys; print(json.dumps({"name": "agent-practice-docs", "command": sys.argv[1], "args": ["mcp"], "env": []}))' "$server"
