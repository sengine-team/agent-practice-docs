#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Where staged marketplace artifacts are written. Overridable because the real
# (non-dry-run) install tests run this script from the checkout, and building into
# the default dist/ would overwrite the marketplace roots a live Claude or Codex
# session is loading its plugin from.
DIST_DIR="${DOCGRAPH_DIST_DIR:-$ROOT/dist}"

usage() {
  cat <<'EOF'
Usage: ./install.sh [local|repo|client|bridge] [options]

Install the docgraph CLI and, optionally, local Codex/Claude plugins.

Modes:
  local                 Install from this checkout.
  repo                  Install from the pinned Git repo ref (default).
  client                Install the base (torch-free) package from the owner-published
                        wheel in --wheel-dir; the MCP server connects to the shared
                        embedding daemon. Needs no repo access and no GPU.
  bridge                Install the host-bridge plugin for Claude/Codex. Its MCP server
                        launches the machine-configuration wrapper, which runs a
                        short-lived read-only client container against the shared
                        embedding daemon. Skips CLI install and model prewarm.

Options:
  --host auto|none|codex|claude|both
                        Host plugin to install after CLI install (default: auto).
                        auto reinstalls into whichever host CLIs are on PATH.
  --skip-cli            Only build/install host plugins. Required in a fleet container: the
                        manifest now launches the installed docgraph-mcp entry point
                        directly, and this script's client-mode --force --reinstall is
                        unversioned, so skipping it is what keeps it from silently replacing
                        shared-devtools' hash-verified pinned install of docgraph-mcp.
  --ref REF             Repo semver tag or full commit SHA (default: v<pyproject version>).
  --repo-url URL        Repo URL for repo-pinned installs.
  --wheel-dir DIR       Shared dir holding the published base wheel (client mode).
  --client-device cpu|gpu
                        Shared embedding daemon selected by client mode (default: cpu).
  --publish-wheel       Build the base wheel into --wheel-dir (owner runs this so
                        client containers can install from it). Composable with local mode.
  --dry-run             Print commands without running them.
  --skip-ref-check      Skip repo ref validation, useful for offline dry-runs.
  -h, --help            Show this help.

Environment:
  DOCGRAPH_INSTALL_MODE local|repo|client|bridge
  DOCGRAPH_INSTALL_HOST auto|none|codex|claude|both
  DOCGRAPH_REPO_REF     Git semver tag or full commit SHA for repo-pinned installs.
  DOCGRAPH_REPO_URL     GitHub HTTPS URL or git+ URL.
  DOCGRAPH_WHEEL_DIR    Shared dir for the published base wheel (client mode / --publish-wheel).
  DOCGRAPH_TOOL_BIN_DIR Override the client-mode bin dir holding the installed docgraph-mcp
                        entry point (default: resolved via `uv tool dir --bin`).
  DOCGRAPH_LOCAL_BIN_DIR
                        Override the local-mode bin dir holding the checkout's installed
                        docgraph-mcp entry point (default: <checkout>/.venv/bin).
  DOCGRAPH_PYTHON       Interpreter pin for the client-mode `uv tool install` (default:
                        3.13; must match scripts/build_plugin.py's UVX_PYTHON).
  DOCGRAPH_BIN_DIR      Where bridge mode places the forwarding docgraph shim
                        (default: ~/.local/bin).
  DOCGRAPH_DIST_DIR     Where staged marketplace artifacts are built (default:
                        <checkout>/dist). Point this elsewhere to build without
                        overwriting the marketplace roots a live session is reading.
EOF
}

project_version() {
  sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1
}

MODE="${DOCGRAPH_INSTALL_MODE:-repo}"
HOST="${DOCGRAPH_INSTALL_HOST:-auto}"
SKIP_CLI=0
DRY_RUN=0
SKIP_REF_CHECK=0
DOCGRAPH_REPO_URL="${DOCGRAPH_REPO_URL:-https://github.com/sengine-team/docgraph-mcp}"
DOCGRAPH_REPO_REF="${DOCGRAPH_REPO_REF:-v$(project_version)}"
DOCGRAPH_WHEEL_DIR="${DOCGRAPH_WHEEL_DIR:-/cache/shared-ai/docgraph-dist}"
# Mirrors scripts/build_plugin.py's UVX_PYTHON; a test asserts the two stay equal.
DOCGRAPH_PYTHON="${DOCGRAPH_PYTHON:-3.13}"
PUBLISH_WHEEL=0
CLIENT_DEVICE=cpu

if [ "${1:-}" = "local" ] || [ "${1:-}" = "repo" ] || [ "${1:-}" = "client" ] || [ "${1:-}" = "bridge" ]; then
  MODE="$1"
  shift
fi

while [ "$#" -gt 0 ]; do
  case "$1" in
    --host)
      HOST="${2:?missing value for --host}"
      shift 2
      ;;
    --skip-cli)
      SKIP_CLI=1
      shift
      ;;
    --ref)
      DOCGRAPH_REPO_REF="${2:?missing value for --ref}"
      shift 2
      ;;
    --repo-url)
      DOCGRAPH_REPO_URL="${2:?missing value for --repo-url}"
      shift 2
      ;;
    --wheel-dir)
      DOCGRAPH_WHEEL_DIR="${2:?missing value for --wheel-dir}"
      shift 2
      ;;
    --client-device)
      CLIENT_DEVICE="${2:?missing value for --client-device}"
      shift 2
      ;;
    --publish-wheel)
      PUBLISH_WHEEL=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --skip-ref-check)
      SKIP_REF_CHECK=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  local|repo|client|bridge) ;;
  *)
    echo "Invalid mode: $MODE" >&2
    exit 2
    ;;
esac

case "$CLIENT_DEVICE" in
  cpu|gpu) ;;
  *)
    echo "Invalid client device: $CLIENT_DEVICE (expected cpu or gpu)" >&2
    exit 2
    ;;
esac

if [ "$MODE" = "bridge" ]; then
  # The host wrapper owns the docgraph runtime: there is no host CLI to install and no
  # local model to prewarm. Force both off regardless of flags.
  SKIP_CLI=1
fi

case "$HOST" in
  auto|none|codex|claude|both) ;;
  *)
    echo "Invalid host: $HOST" >&2
    exit 2
    ;;
esac

print_cmd() {
  printf '+'
  for arg in "$@"; do
    printf ' %q' "$arg"
  done
  printf '\n'
}

print_cd_cmd() {
  directory="$1"
  shift
  printf '+ cd %q &&' "$directory"
  for arg in "$@"; do
    printf ' %q' "$arg"
  done
  printf '\n'
}

run_cmd() {
  print_cmd "$@"
  if [ "$DRY_RUN" -eq 0 ]; then
    "$@"
  fi
}

run_ignore() {
  print_cmd "$@"
  if [ "$DRY_RUN" -eq 0 ]; then
    "$@" || true
  fi
}

install_cli() {
  if [ "$DRY_RUN" -eq 0 ] && ! command -v uv >/dev/null 2>&1; then
    echo "uv is required. Install it from https://docs.astral.sh/uv/." >&2
    exit 1
  fi

  if [ "$MODE" = "local" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      print_cd_cmd "$ROOT" uv tool install --force --reinstall --editable ".[semantic]"
    else
      (cd "$ROOT" && uv tool install --force --reinstall --editable ".[semantic]")
    fi
    return
  fi

  if [ "$MODE" = "client" ]; then
    # Base (torch-free) CLI from the owner-published wheel. --find-links resolves
    # docgraph-mcp from the wheel; base deps come from the shared uv cache / PyPI. --python
    # pins the interpreter (DOCGRAPH_PYTHON default above) so the installed entry point
    # never lands on a stray uv-managed <3.13, mirroring build_plugin.py's UVX_PYTHON.
    #
    # D8: on the fleet this branch must not run. setup-plugins.sh installs docgraph-mcp via
    # shared-devtools' SHA-256-verified pinned install (shell/docgraph/install-docgraph.sh),
    # and the manifest this script builds now launches that installed entry point directly.
    # This --force --reinstall is unversioned, so running it here would silently replace the
    # hash-verified install with an unpinned one. --skip-cli is what prevents that; it is
    # required, not optional, whenever a fleet container's docgraph-mcp install must be
    # left alone.
    run_cmd uv tool install --force --reinstall --python "$DOCGRAPH_PYTHON" \
      --find-links "$DOCGRAPH_WHEEL_DIR" docgraph-mcp
    return
  fi

  repo_url="${DOCGRAPH_REPO_URL#git+}"
  package="docgraph-mcp[semantic] @ git+${repo_url}@${DOCGRAPH_REPO_REF}"
  run_cmd uv tool install --force --reinstall "$package"
}

publish_wheel() {
  # Owner action: build the base wheel into the shared dir so client containers can
  # install docgraph-mcp without repo access. The wheel is torch-free; clients simply
  # omit the [semantic] extra.
  #
  # Skip the build when a wheel for this exact version already exists. `uv build` is not
  # byte-reproducible, so rebuilding emits the same filename with a NEW hash every time.
  # Host clients (docgraph-host-bridge) pin the wheel by SHA-256, so silently overwriting
  # it breaks every client with "wheel hash mismatch, refusing to run" until its pin is
  # updated. Bump the version, or delete the published wheel, to force a rebuild.
  run_cmd mkdir -p "$DOCGRAPH_WHEEL_DIR"
  wheel_version="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
  if [ -n "$wheel_version" ]; then
    published="$DOCGRAPH_WHEEL_DIR/docgraph_mcp-${wheel_version}-py3-none-any.whl"
    if [ -e "$published" ]; then
      echo "docgraph: wheel $wheel_version already published; keeping it so the client hash pin stays valid" >&2
      echo "         (delete $published or bump the version in pyproject.toml to force a rebuild)" >&2
      return
    fi
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    print_cd_cmd "$ROOT" uv build --wheel --out-dir "$DOCGRAPH_WHEEL_DIR"
  else
    (cd "$ROOT" && uv build --wheel --out-dir "$DOCGRAPH_WHEEL_DIR")
  fi
}

build_plugin() {
  host="$1"
  target="$DIST_DIR/${host}-${MODE}"
  # scripts/build_plugin.py raises ValueError, uncaught, naming the exact missing
  # docgraph-mcp path and the install command that creates it when client/local mode's
  # entry point is not installed yet (e.g. `make install-claude-plugin-client` on a machine
  # that never ran `uv tool install docgraph-mcp`). That is the missing-entry-point
  # verification working as intended, not a bug; this function does not swallow it, so the
  # traceback's final line (the actual error) reaches this script's stderr unchanged.
  set -- --host "$host" \
    --mode "$MODE" \
    --target "$target" \
    --repo-url "$DOCGRAPH_REPO_URL" \
    --repo-ref "$DOCGRAPH_REPO_REF" \
    --wheel-dir "$DOCGRAPH_WHEEL_DIR"
  if [ "$MODE" = "client" ]; then
    set -- "$@" --client-device "$CLIENT_DEVICE"
  fi
  # --tool-bin-dir / --local-bin-dir are forwarded only when explicitly overridden; the
  # default path lets build_plugin.py auto-resolve the tool bin dir (`uv tool dir --bin`)
  # or the checkout venv bin dir itself. (D2)
  if [ -n "${DOCGRAPH_TOOL_BIN_DIR:-}" ]; then
    set -- "$@" --tool-bin-dir "$DOCGRAPH_TOOL_BIN_DIR"
  fi
  if [ -n "${DOCGRAPH_LOCAL_BIN_DIR:-}" ]; then
    set -- "$@" --local-bin-dir "$DOCGRAPH_LOCAL_BIN_DIR"
  fi
  run_cmd uv run python "$ROOT/scripts/build_plugin.py" "$@"
}

prewarm_plugin_env() {
  # Build the exact uvx tool-run environment the plugin's MCP server uses, so the
  # one-time heavy [semantic] (torch) install lands here at install time rather
  # than inside a session's MCP tool-enumeration window — the cold-install that
  # can leave docgraph "connected but no tools". Best-effort: never fail the
  # install. Local mode reuses the editable install that install_cli already
  # warmed, so there is nothing extra to pre-warm. Client mode installs no torch
  # and loads no model (it connects to the shared daemon), so there is nothing to warm.
  # Bridge mode installs no host runtime at all — the wrapper container does — so it
  # likewise has nothing to warm here.
  if [ "$MODE" = "local" ] || [ "$MODE" = "client" ] || [ "$MODE" = "bridge" ]; then
    return
  fi
  repo_url="${DOCGRAPH_REPO_URL#git+}"
  prewarm_spec="docgraph-mcp[semantic] @ git+${repo_url}@${DOCGRAPH_REPO_REF}"
  # `docgraph warm` builds the uvx env (Layer 1: torch/deps -> fast tool
  # registration) AND downloads the bge-m3 embedding model (Layer 2: instant
  # first semantic query). inproc mode loads the model in-process and exits,
  # so no daemon is left running after install.
  print_cmd env DOCGRAPH_SEMANTIC_MODE=inproc uvx --from "$prewarm_spec" docgraph warm
  if [ "$DRY_RUN" -eq 1 ]; then
    return
  fi
  echo "Pre-warming docgraph: installing [semantic] deps and downloading the bge-m3"
  echo "model (~5GB on a cold cache; one time). This BLOCKS until the download finishes"
  echo "(progress streamed below) so tool registration AND the first semantic query are"
  echo "instant ..."
  # Stream the download live (visible, blocking) AND capture it so we can report from
  # the actual `semantic_ready` result rather than the exit code (which is always 0).
  warm_log="$(mktemp)"
  DOCGRAPH_SEMANTIC_MODE=inproc uvx --from "$prewarm_spec" docgraph warm 2>&1 | tee "$warm_log"
  warm_rc="${PIPESTATUS[0]}"
  if grep -q '"semantic_ready": true' "$warm_log"; then
    echo "Pre-warm complete: [semantic] deps + bge-m3 model cached."
  elif [ "$warm_rc" -ne 0 ]; then
    echo "Pre-warm skipped (uvx unavailable or offline); the first session installs on demand." >&2
  else
    echo "WARNING: deps installed but the semantic model did NOT warm (see output above)." >&2
    echo "         docgraph still works lexically and its tools register; semantic stays" >&2
    echo "         disabled until the cause is resolved (e.g. a broken torch install)." >&2
  fi
  rm -f "$warm_log"
}

# Bridge mode installs no host CLI, but repo docs (DOCGRAPH.md and generated
# guidance) use bare `docgraph ...` commands. Install a forwarding shim so the
# bare command keeps working: `docgraph <args>` -> `docgraph-host-bridge cli <args>`.
# A foreign `docgraph` binary (e.g. a uv tool install from local/repo/client mode)
# is never overwritten; the shim is marked so only our own file is ever replaced.
install_bridge_shim() {
  bin_dir="${DOCGRAPH_BIN_DIR:-$HOME/.local/bin}"
  shim="$bin_dir/docgraph"
  if [ "$DRY_RUN" -eq 1 ]; then
    print_cmd install-bridge-shim "$shim"
    return
  fi
  if ! command -v docgraph-host-bridge >/dev/null 2>&1; then
    echo "docgraph-host-bridge is not on PATH; bridge mode needs it for both the MCP" >&2
    echo "server and the docgraph shim. Install it first (machine-configuration/" >&2
    echo "install-docgraph-host-bridge.sh) and re-run this installer." >&2
    exit 1
  fi
  if [ -e "$shim" ] && ! grep -q "docgraph bridge shim" "$shim" 2>/dev/null; then
    echo "WARNING: $shim exists and is not the bridge shim; keeping it." >&2
    echo "         Bare 'docgraph' runs that binary, not the host bridge. Remove it and" >&2
    echo "         re-run this installer if the bridge should own the command." >&2
    return
  fi
  mkdir -p "$bin_dir"
  tmp_shim="$(mktemp "$bin_dir/.docgraph.XXXXXX")"
  {
    echo '#!/usr/bin/env bash'
    echo '# docgraph bridge shim (managed by docgraph-mcp install.sh bridge mode).'
    echo '# Forwards the bare docgraph CLI to the read-only host bridge container.'
    echo 'exec docgraph-host-bridge cli "$@"'
  } >"$tmp_shim"
  chmod 0755 "$tmp_shim"
  mv -f "$tmp_shim" "$shim"
  echo "Installed docgraph shim -> $shim (forwards to docgraph-host-bridge cli)"
}

# `codex plugin add` can report success while the registration never lands (or a
# later config rewrite removes it) — a cached snapshot under ~/.codex/plugins/cache
# is NOT an installation. Read the layers back and fail actionably when one is missing.
verify_codex_plugin() {
  if [ "$DRY_RUN" -eq 1 ]; then
    return
  fi
  marketplace="docgraph-${MODE}"
  plugins_out="$(codex plugin list)" || {
    echo "ERROR: Codex registration verification failed: 'codex plugin list' exited with status $?." >&2
    exit 1
  }
  missing=""
  case "$plugins_out" in
    *"Marketplace \`${marketplace}\`"*) ;;
    *) missing="marketplace '${marketplace}' is not registered" ;;
  esac
  # A here-string, not a pipe: grep -q exits at the first match, and with
  # pipefail the writer's SIGPIPE (141) on a large listing would read as a miss.
  if ! grep -q "^docgraph@${marketplace}[[:space:]]\{1,\}installed, enabled" \
    <<<"$plugins_out"; then
    missing="${missing:+$missing; }plugin docgraph@${marketplace} is not installed and enabled"
  fi
  if [ -n "$missing" ]; then
    echo "ERROR: Codex registration verification failed: ${missing}." >&2
    echo "       'codex plugin add' completed but 'codex plugin list' does not reflect it;" >&2
    echo "       a cached snapshot under ~/.codex/plugins/cache is not an installation." >&2
    echo "       Re-run: ./install.sh ${MODE} --skip-cli --host codex" >&2
    exit 1
  fi
  echo "Verified Codex registration: marketplace '${marketplace}' present, docgraph@${marketplace} installed and enabled."
}

verify_claude_plugin() {
  if [ "$DRY_RUN" -eq 1 ]; then
    return
  fi
  marketplace="docgraph-${MODE}"
  plugins_out="$(claude plugin list 2>/dev/null || true)"
  if ! printf '%s\n' "$plugins_out" \
    | grep -A4 "docgraph@${marketplace}" | grep -q "✔ enabled"; then
    echo "ERROR: Claude registration verification failed: docgraph@${marketplace} is not" >&2
    echo "       installed and enabled according to 'claude plugin list'." >&2
    echo "       Re-run: ./install.sh ${MODE} --skip-cli --host claude" >&2
    exit 1
  fi
  echo "Verified Claude registration: docgraph@${marketplace} installed and enabled."
}

install_codex_plugin() {
  marketplace="docgraph-${MODE}"
  target="$DIST_DIR/codex-${MODE}"
  build_plugin codex
  run_ignore codex plugin remove "docgraph@docgraph-local"
  run_ignore codex plugin remove "docgraph@docgraph-repo"
  run_ignore codex plugin remove "docgraph@docgraph-client"
  run_ignore codex plugin remove "docgraph@docgraph-bridge"
  run_ignore codex plugin marketplace remove docgraph-local
  run_ignore codex plugin marketplace remove docgraph-repo
  run_ignore codex plugin marketplace remove docgraph-client
  run_ignore codex plugin marketplace remove docgraph-bridge
  run_cmd codex plugin marketplace add "$target"
  run_cmd codex plugin add "docgraph@${marketplace}"
  verify_codex_plugin
  prewarm_plugin_env
}

install_claude_plugin() {
  marketplace="docgraph-${MODE}"
  target="$DIST_DIR/claude-${MODE}"
  build_plugin claude
  run_ignore claude plugin uninstall --scope user "docgraph@docgraph-local"
  run_ignore claude plugin uninstall --scope user "docgraph@docgraph-repo"
  run_ignore claude plugin uninstall --scope user "docgraph@docgraph-client"
  run_ignore claude plugin uninstall --scope user "docgraph@docgraph-bridge"
  run_ignore claude plugin uninstall --scope user docgraph
  run_ignore claude plugin marketplace remove docgraph-local
  run_ignore claude plugin marketplace remove docgraph-repo
  run_ignore claude plugin marketplace remove docgraph-client
  run_ignore claude plugin marketplace remove docgraph-bridge
  run_cmd claude plugin marketplace add "$target" --scope user
  run_cmd claude plugin install --scope user "docgraph@${marketplace}"
  verify_claude_plugin
  prewarm_plugin_env
}

host_available() {
  command -v "$1" >/dev/null 2>&1
}

require_host() {
  host="$1"
  if ! host_available "$host"; then
    echo "$host CLI not found on PATH; install it first or use --host auto/none." >&2
    exit 1
  fi
}

preflight_explicit_hosts() {
  if [ "$DRY_RUN" -eq 1 ]; then
    return
  fi
  case "$HOST" in
    codex)
      require_host codex
      ;;
    claude)
      require_host claude
      ;;
    both)
      require_host claude
      require_host codex
      ;;
  esac
}

reject_repo_url_userinfo() {
  repo_url="${DOCGRAPH_REPO_URL#git+}"
  case "$repo_url" in
    *://*@*|*://*\?*|*://*\#*)
      echo "Repo URL must not include credentials, query strings, or fragments; use SSH git@host:path syntax or a credential helper." >&2
      exit 2
      ;;
    *@*:*)
      user_part="${repo_url%@*}"
      if [ "$user_part" != "git" ]; then
        echo "Repo URL scp-style user must be 'git'; use a credential helper for private HTTPS access." >&2
        exit 2
      fi
      ;;
  esac
}

validate_repo_ref_shape() {
  case "$DOCGRAPH_REPO_REF" in
    refs/heads/*)
      echo "Repo-pinned ref must be a semver tag or full commit SHA, not a branch: $DOCGRAPH_REPO_REF" >&2
      exit 2
      ;;
  esac
  if printf '%s' "$DOCGRAPH_REPO_REF" | grep -Eq '^v?[0-9]+\.[0-9]+\.[0-9]+([-.+][A-Za-z0-9.-]+)?$'; then
    return
  fi
  if printf '%s' "$DOCGRAPH_REPO_REF" | grep -Eq '^[0-9a-fA-F]{40}$'; then
    return
  fi
  echo "Repo-pinned ref must be a semver tag (for example v0.2.2) or full commit SHA: $DOCGRAPH_REPO_REF" >&2
  exit 2
}

validate_repo_ref() {
  if [ "$MODE" != "repo" ] || [ "$SKIP_REF_CHECK" -eq 1 ]; then
    return
  fi
  validate_repo_ref_shape
  if ! command -v git >/dev/null 2>&1; then
    echo "git is required to validate repo-pinned ref '$DOCGRAPH_REPO_REF'." >&2
    exit 1
  fi
  repo_url="${DOCGRAPH_REPO_URL#git+}"
  if git ls-remote --exit-code "$repo_url" \
    "refs/tags/$DOCGRAPH_REPO_REF" >/dev/null 2>&1; then
    return
  fi
  if printf '%s' "$DOCGRAPH_REPO_REF" | grep -Eq '^[0-9a-fA-F]{40}$' \
    && git ls-remote "$repo_url" | grep -Eiq "^${DOCGRAPH_REPO_REF}[0-9a-fA-F]*[[:space:]]"; then
    return
  fi
  echo "Repo-pinned ref '$DOCGRAPH_REPO_REF' was not found in $repo_url." >&2
  echo "Publish that tag/ref first, or pass --ref/DOCGRAPH_REPO_REF for an existing ref." >&2
  exit 1
}

reject_repo_url_userinfo
preflight_explicit_hosts
validate_repo_ref

if [ "$PUBLISH_WHEEL" -eq 1 ]; then
  publish_wheel
fi

if [ "$SKIP_CLI" -eq 0 ]; then
  install_cli
fi

if [ "$MODE" = "bridge" ]; then
  install_bridge_shim
fi

case "$HOST" in
  auto)
    found=0
    if host_available claude; then
      found=1
      install_claude_plugin
    else
      echo "Claude Code CLI not found on PATH; skipping Claude plugin reinstall."
    fi
    if host_available codex; then
      found=1
      install_codex_plugin
    else
      echo "Codex CLI not found on PATH; skipping Codex plugin reinstall."
    fi
    if [ "$found" -eq 0 ]; then
      echo "No Claude/Codex host CLIs found on PATH; CLI install only."
    fi
    ;;
  none)
    ;;
  codex)
    install_codex_plugin
    ;;
  claude)
    install_claude_plugin
    ;;
  both)
    install_claude_plugin
    install_codex_plugin
    ;;
esac

echo "Done."
