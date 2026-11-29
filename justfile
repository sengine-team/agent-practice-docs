set positional-arguments

# List available recipes.
default:
    @just --list

# Install the standalone writing-docs plugin for claude, codex, grok, or agy.
install agent:
    @./install.sh writing-docs --host "$1"
