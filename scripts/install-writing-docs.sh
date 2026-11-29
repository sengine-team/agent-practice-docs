#!/usr/bin/env bash
set -euo pipefail

marketplace="$(cd "$(dirname "${BASH_SOURCE[0]}")/../marketplace" && pwd -P)"
plugin="$marketplace/plugins/writing-docs"
selector=writing-docs@docgraph-writing

usage() {
  echo 'Usage: ./install.sh writing-docs --host claude|codex|grok'
}

if [[ $# == 1 && ($1 == --help || $1 == -h) ]]; then
  usage
  exit 0
fi
if [[ $# != 2 || $1 != --host ]]; then
  usage >&2
  exit 2
fi

case "$2" in
  claude)
    claude plugin marketplace add "$marketplace" --scope user
    claude plugin install "$selector" --scope user
    ;;
  codex)
    # Codex discovers custom agent profiles in its agents directory.
    editor="$plugin/agents/readability-editor.toml"
    agents_dir="${CODEX_HOME:-$HOME/.codex}/agents"
    dest="$agents_dir/readability-editor.toml"
    if [[ -e $dest || -L $dest ]] && ! cmp -s "$editor" "$dest"; then
      echo "Resolve the existing Codex editor profile before installing: $dest" >&2
      exit 1
    fi
    mkdir -p "$agents_dir"
    codex plugin marketplace add "$marketplace"
    codex plugin add "$selector"
    if [[ ! -e $dest ]]; then
      ln -sT "$editor" "$dest"
    fi
    ;;
  grok)
    grok plugin install "$plugin" --trust
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
