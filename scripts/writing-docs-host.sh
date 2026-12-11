#!/usr/bin/env bash

writing_docs_host() (
	local host=$1 marketplace="$ROOT/marketplace" name=writing-docs
	local plugin="$marketplace/plugins/$name" target=$marketplace
	local agents_dir="${CODEX_HOME:-$HOME/.codex}/agents" editor dest stage
	editor="$plugin/agents/readability-editor.toml"
	dest="$agents_dir/readability-editor.toml"
	case "$host" in
	codex)
		if ((! UNINSTALL)) && [[ -e $dest || -L $dest ]] && ! cmp -s "$editor" "$dest"; then
			echo "Resolve the existing Codex editor profile before installing: $dest" >&2
			exit 1
		fi
		;;
	grok) target=$plugin ;;
	agy)
		target="<staged writing-docs plugin>"
		if ((! UNINSTALL && ! DRY_RUN)); then
			stage="$(mktemp -d "${TMPDIR:-/tmp}/writing-docs.XXXXXX")"
			trap 'rm -rf -- "$stage"' EXIT
			mkdir -p "$stage/.antigravity-plugin" "$stage/agents"
			cp -R "$plugin/skills" "$plugin/LICENSE" "$plugin/NOTICE" "$plugin/review-policy.json" "$stage/"
			cp "$plugin/.claude-plugin/plugin.json" "$stage/.antigravity-plugin/plugin.json"
			sed '1,/^---$/{
      s/^tools: \(.*\)$/tools: [\1]/
      s/^model: sonnet$/model: inherit/
    }' "$plugin/agents/readability-editor.md" >"$stage/agents/readability-editor.md"
			target=$stage
		fi
		;;
	esac
	register_plugin "$host" "$name" "$target" agent-practice-docs-writing
	if [[ $host == codex ]]; then
		if ((UNINSTALL)); then
			if [[ -L $dest && $dest -ef $editor ]]; then run_cmd rm -- "$dest"; fi
		elif [[ ! -e $dest ]]; then
			run_cmd mkdir -p "$agents_dir"
			run_cmd ln -s "$editor" "$dest"
		fi
	fi
)
