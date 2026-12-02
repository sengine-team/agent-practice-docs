# Run just to list the recipes. Run just ci for the full gate; the Makefile holds the gate's steps.
set shell := ["sh", "-eu", "-c"]
set dotenv-filename := ".env.just"
set positional-arguments

# List available recipes.
default:
    @just --list --unsorted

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

# Run pytest, as make test does. Pass pytest arguments, such as a node id or -k 'a or b'.
# agent-practice-builds: pytest
test *args:
    #!/bin/sh
    set -eu
    exec scripts/with-build-scratch uv run pytest -q "$@"

# Check indexed documentation, as the CI workflow does.
docs:
    uv run agent-practice-docs check --strict --repo .

# Compare the current code against the Agent Practice Sprawl baseline.
agent-practice-sprawl *ARGS:
    @agent-practice-sprawl check --no-update "$@"

# Run tests and both repository checks.
check: test docs agent-practice-sprawl

# Full local and CI gate: the Makefile's format check and ci target, then both repository checks.
ci:
    make format-check
    scripts/with-build-scratch make ci
    just docs agent-practice-sprawl

# Remove build and cache artifacts, then reclaim completed test runs on the scratch disk.
clean:
    make clean
    @scripts/clean-build-scratch agent-practice-docs
