#!/usr/bin/env bash
# Accept "sh install.sh" from dash and ash. macOS ships a compatible Bash.
if [ -z "${BASH_VERSION:-}" ]; then
  exec bash "$0" "$@"
fi
set -euo pipefail

marketplace="$(cd "$(dirname "${BASH_SOURCE[0]}")/../marketplace" && pwd -P)"
plugin="$marketplace/plugins/writing-docs"
selector=writing-docs@agent-practice-docs-writing

usage() {
  echo 'Usage: ./install.sh writing-docs --host claude|codex|grok|agy'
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
      ln -s "$editor" "$agents_dir/"
    fi
    ;;
  agy)
    # Antigravity copies the payload on install. Adapt only the editor's host metadata.
    stage="$(mktemp -d "${TMPDIR:-/tmp}/writing-docs.XXXXXX")"
    trap 'rm -rf -- "$stage"' EXIT
    mkdir -p "$stage/.antigravity-plugin" "$stage/agents"
    cp -R "$plugin/skills" "$plugin/LICENSE" "$plugin/NOTICE" "$plugin/review-policy.json" "$stage/"
    cp "$plugin/.claude-plugin/plugin.json" "$stage/.antigravity-plugin/plugin.json"
    sed '1,/^---$/{
      s/^tools: \(.*\)$/tools: [\1]/
      s/^model: sonnet$/model: inherit/
    }' "$plugin/agents/readability-editor.md" >"$stage/agents/readability-editor.md"
    agy plugin validate "$stage" --strict
    agy plugin install "$stage"
    ;;
  grok)
    # Grok keys local installs by source. Only update our own registration.
    action=$(grok plugin list --json | python3 -c '
import json, sys
entries = [p for p in json.load(sys.stdin) if p["name"] == "writing-docs"]
if not entries:
    print("install")
elif len(entries) == 1 and entries[0].get("source") == sys.argv[1]:
    print("update")
else:
    sys.exit("Grok already has writing-docs from another source. Resolve the registration before installing.")
' "$plugin")
    if [[ $action == update ]]; then
      grok plugin update writing-docs
    else
      grok plugin install "$plugin" --trust
    fi
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
