#!/usr/bin/env bash
set -euo pipefail

WORKSPACE="/workspaces/docgraph-mcp"

configure_tmp_workspace_settings() {
    mkdir -p /tmp/.local-contributor
    cat > /tmp/.local-contributor/settings.json <<'JSON'
{
  "search.exclude": {
    "**": true
  },
  "files.watcherExclude": {
    "**": true
  },
  "files.exclude": {
    "**/.local-contributor": true
  }
}
JSON
}

configure_tmp_workspace_settings

# Ensure cache directories exist before running installs.
sudo mkdir -p /cache/shared-ai/uv /cache/shared-ai/pre-commit /cache/shared-ai/ms-playwright /cache/shared-ai/pip || true
sudo chown -R local-contributor:local-contributor /cache/shared-ai || true

# Per-profile auth/state volumes are root-owned on first creation. Fix ownership
# so the Claude/Codex/Grok installers (running as local-contributor) can populate them.
sudo chown -R local-contributor:local-contributor /home/local-contributor/.claude || true
sudo chown -R local-contributor:local-contributor /home/local-contributor/.codex || true
sudo chown -R local-contributor:local-contributor /home/local-contributor/.grok || true

# ~/.config/gh is the shared agentic-docs-maintainer-shared-gh volume (agentic-docs-maintainer gh auth, which has
# sengine-team org access). Self-heal ownership to local-contributor (= host 100999).
# NOTE: this is the NAMED/agentic-docs-maintainer identity used only as the git push credential
# for sengine-team/*. It is NOT the pseud (ConcaveTrillion) identity; docgraph
# binds NO pseud-shared. Commit AUTHORSHIP is set to `agentic-docs-maintainer` below to keep
# it isolated from the agentic-docs-maintainer name (matches the repo's existing history).
sudo chown local-contributor:local-contributor /home/local-contributor/.config 2>/dev/null || true
sudo chown -R local-contributor:local-contributor /home/local-contributor/.config/gh || true

# Docker volume mounts under ~/.local create root-owned parents, which block the
# Claude installer from creating ~/.local/share/claude.
sudo chown local-contributor:local-contributor /home/local-contributor/.local /home/local-contributor/.local/share 2>/dev/null || true

# The docgraph-secrets volume mounts /run/secrets root-owned on first creation;
# make it local-contributor-owned + 700 so secrets can be written as local-contributor.
sudo install -d -m 700 -o local-contributor -g local-contributor /run/secrets || true

# Auto-restore ~/.claude.json from the newest auth-bearing backup (see se-books
# setup.sh for the full rationale — the OAuth tokens live in the volume's
# .credentials.json, but the oauthAccount metadata in ~/.claude.json is in the
# container layer and lost on rebuild). Content-aware, so a no-op when healthy.
restore_claude_json() {
    local target="$HOME/.claude.json"
    local backup_dir="$HOME/.claude/backups"
    [ -d "$backup_dir" ] || return 0
    if [ -f "$target" ] && grep -q '"oauthAccount"' "$target" 2>/dev/null; then
        return 0
    fi
    local picked=""
    while IFS= read -r f; do
        if grep -q '"oauthAccount"' "$f" 2>/dev/null; then
            picked="$f"
            break
        fi
    done < <(ls -1 "$backup_dir"/.claude.json.backup.* 2>/dev/null | sort -r)
    if [ -n "$picked" ]; then
        cp "$picked" "$target"
        chmod 600 "$target"
        echo "Restored $target from $picked"
    fi
}

restore_claude_json

# Shared-devtools container wiring: install the Bash auto-venv startup block and
# disable VS Code Python terminal auto-activation. Guarded by -x checks so a
# missing shared-devtools mount cannot break container creation; non-fatal so a
# transient failure does not abort the rest of setup.
if [ -x /workspaces/shared-devtools/shell/install-bashrc.bash ]; then
    bash /workspaces/shared-devtools/shell/install-bashrc.bash \
        --scope container \
        --mode copy \
        --trust-marker required \
        --no-backup || echo "warn: install-bashrc failed; rerun it manually"
fi

if [ -x /workspaces/shared-devtools/local-contributor/disable-python-auto-activation.bash ]; then
    bash /workspaces/shared-devtools/local-contributor/disable-python-auto-activation.bash \
        --scope container \
        --no-backup || echo "warn: disable-python-auto-activation failed; rerun it manually"
fi

# Install Claude Code natively for the local-contributor user (~/.local/bin, self-updating).
# Non-fatal with a short retry: the network may not be up yet at postCreate, and a
# claude.ai DNS/reachability hiccup must not abort the rest of setup (git identity,
# the docgraph client-wheel publish below). Re-run this line later to install it.
claude_installed=0
for _try in 1 2 3; do
    if curl -fsSL https://claude.ai/install.sh | bash; then claude_installed=1; break; fi
    echo "warn: claude CLI install attempt $_try failed; retrying in 5s" >&2
    sleep 5
done
[ "$claude_installed" = 1 ] || echo "warn: claude CLI install skipped (claude.ai unreachable?)" >&2

# Install Codex CLI natively for the local-contributor user (user-owned npm prefix). Non-fatal:
# a registry hiccup must not abort setup either.
mkdir -p "$HOME/.local"
/usr/bin/npm config set prefix "$HOME/.local" || true
/usr/bin/npm install -g @openai/codex \
    || echo "warn: codex CLI install skipped (npm registry unreachable?)" >&2

# Install Grok Build natively for the local-contributor user (~/.grok/bin + ~/.local/bin).
curl -fsSL https://x.ai/cli/install.sh | bash

restore_claude_json

# Seed the claude-config volume on first use (no settings.json = fresh volume).
SEED_DIR="$(dirname "$0")/.claude-seed"
if [ -f "$SEED_DIR/settings.json" ] && [ ! -f /home/local-contributor/.claude/settings.json ]; then
    cp -r "$SEED_DIR"/. /home/local-contributor/.claude/
    echo "Seeded ~/.claude from .claude-seed"
fi

# Forward container Claude/Codex lifecycle events to the host peon runtime.
PEON_BRIDGE_INSTALL=/workspaces/shared-devtools/agent-notifications/peon/install_container.py
if [ -x "$PEON_BRIDGE_INSTALL" ]; then
    python3 "$PEON_BRIDGE_INSTALL" --profile docgraph || echo "warn: peon bridge hook install failed"
fi

# === ISOLATED sengine-team git identity ===
# docgraph is fully isolated: NO pseud-shared, NO named agent memory. It uses the
# agentic-docs-maintainer gh token (agentic-docs-maintainer-shared-gh) ONLY as the https push credential for
# sengine-team/*, but commits are authored `agentic-docs-maintainer` to match the repo's
# existing history and keep authorship off the agentic-docs-maintainer name. Written to git's XDG
# global config (~/.config/git/config); this is a fresh per-profile config, NOT a
# shared bind, so it stays isolated.
mkdir -p /home/local-contributor/.config/git
git config --file /home/local-contributor/.config/git/config user.name  "agentic-docs-maintainer"
git config --file /home/local-contributor/.config/git/config user.email "agentic-docs-maintainer"
git config --file /home/local-contributor/.config/git/config --replace-all safe.directory "*"
# Route github https auth through the agentic-docs-maintainer gh token (agentic-docs-maintainer-shared-gh bind).
git config --file /home/local-contributor/.config/git/config --replace-all \
    credential.https://github.com.helper "!gh auth git-credential"

# NOTE: no pseud plugin/codex bootstrap here (that is pseud-shared-specific and
# docgraph is not a pseud profile). shared-devtools (sengine-team) is bound at
# /workspaces/shared-devtools if you later want to wire its Claude/Codex plugins.

# === docgraph workspace ===
# Self-hosted profile: the docgraph-mcp product repo IS this workspace. Deps are
# uv-managed; the default/primary path is the [semantic] extra (torch +
# sentence-transformers + bge-m3). Run `uv sync --extra semantic` (or the repo's
# install.sh / `make`) to materialize the venv + download the model on first use.

# Publish the base (torch-free) client wheel so CLIENT containers install docgraph
# from it and share THIS owner's embedding daemon instead of each loading their own
# bge-m3. Clients resolve it from DOCGRAPH_WHEEL_DIR via --find-links. Non-fatal.
if command -v uv >/dev/null 2>&1; then
    (cd "$WORKSPACE" && ./install.sh local --skip-cli --host none --publish-wheel) \
        || echo "docgraph: client wheel publish skipped (build failed)" >&2
fi

# Fleet plugin policy: install superpowers, writing-python, writing-docs, and the
# pinned docgraph client plugin in both Claude and Codex. This runs after publishing
# the client wheel so the plugin's MCP command resolves without a private model.
PLUGIN_SETUP="/workspaces/shared-devtools/shell/setup-plugins.sh"
if [ -x "$PLUGIN_SETUP" ]; then
    "$PLUGIN_SETUP" || echo "warning: shared plugin bootstrap incomplete" >&2
else
    echo "warning: $PLUGIN_SETUP missing" >&2
fi

# Statusline action: point the yellow/red replay-cost suggestion at /clear.
ensure_line_in_rc() {
    local line="$1" rc="$2"
    [ -f "$rc" ] || return 0
    grep -qxF "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
}
ensure_line_in_rc 'export CLAUDE_CODE_STATUSLINE_ACTION=/clear' /home/local-contributor/.bashrc
ensure_line_in_rc 'export CLAUDE_CODE_STATUSLINE_ACTION=/clear' /home/local-contributor/.zshrc
