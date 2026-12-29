#!/usr/bin/env bash
# Accept "sh install.sh" from dash and ash. macOS ships a compatible Bash.
if [ -z "${BASH_VERSION:-}" ]; then
	exec bash "$0" "$@"
fi
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIST_DIR="${AGENT_PRACTICE_DOCS_DIST_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/agent-practices/agent-practice-docs}"
if [[ $DIST_DIR != /* ]]; then
	DIST_DIR="$PWD/$DIST_DIR"
fi

usage() {
	cat <<'EOF'
Usage: ./install.sh [local|repo|client|bridge] [options]
       ./install.sh writing-docs [options]

Install Agent Practice Docs and, optionally, its host plugins.

Modes:
  local                 Install from this checkout.
  repo                  Install from the pinned Git repo ref (default).
  client                Install the base (torch-free) package from the owner-published
                        wheel in --wheel-dir; the MCP server connects to the shared
                        embedding daemon. Needs no repo access and no GPU.
  bridge                Install the host-bridge plugin. Its MCP server
                        runs your bridge executable with the mcp subcommand.
                        Skips CLI install and model prewarm.

Options:
  --host auto|all|claude|codex|grok|agy|none|<csv>
                        Host plugin to install after CLI install (default: auto).
                        Repeat --host or use a comma-separated list. auto detects installed hosts.
                        both selects Claude and Codex.
  --cli-only            Alias for --host none.
  --uninstall           Remove selected registrations and the managed CLI (unless --skip-cli).
  --with-writing-docs   Include the standalone writing-docs plugin.
  --skip-cli            Build and install host plugins using the existing CLI installation.
  --ref REF             Repo semver tag or full commit SHA (default: release-pin.txt).
  --repo-url URL        Repo URL for repo-pinned installs.
  --distribution NAME   Package for repo or client mode. Must be agent-practice-docs.
  --wheel-dir DIR       Shared dir holding the published base wheel (client mode).
  --wheel-version VER   Version in the client wheel filename (default: checkout version).
  --client-device cpu|gpu
                        Shared embedding daemon selected by client mode (default: cpu).
  --publish-wheel       Build the base wheel into --wheel-dir (owner runs this so
                        client containers can install from it). Composable with local mode.
  --dry-run             Print commands without running them.
  --skip-ref-check      Skip repo ref validation, useful for offline dry-runs.
  -h, --help            Show this help.

Environment:
  AGENT_PRACTICE_DOCS_INSTALL_MODE local|repo|client|bridge
  AGENT_PRACTICE_DOCS_INSTALL_HOST   Default value for --host.
  AGENT_PRACTICE_DOCS_REPO_REF     Git semver tag or full commit SHA for repo-pinned installs.
  AGENT_PRACTICE_DOCS_REPO_URL     GitHub HTTPS URL or git+ URL.
  AGENT_PRACTICE_DOCS_DISTRIBUTION
                        Package name override for repo and client installs.
  AGENT_PRACTICE_DOCS_WHEEL_VERSION
                        Version in the client wheel filename.
  AGENT_PRACTICE_DOCS_WHEEL_DIR    Wheel directory (default: agent-practice-docs/wheels under
                        $XDG_CACHE_HOME, or ~/.cache when unset).
  AGENT_PRACTICE_DOCS_TOOL_BIN_DIR Override the client-mode bin dir holding the installed Agent Practice Docs
                        entry point (default: resolved via `uv tool dir --bin`).
  AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR
                        Local mode: use the agent-practice-docs entry point already installed
                        in this bin dir, which must be outside the checkout, instead of
                        building a runtime venv.
  AGENT_PRACTICE_DOCS_RUNTIME_ROOT
                        Local mode: where the checkout's wheel is installed into a venv named
                        by its content hash (default: $XDG_DATA_HOME/agent-practices/agent-practice-docs).
  AGENT_PRACTICE_DOCS_PYTHON       Interpreter pin for the client-mode `uv tool install` (default:
                        3.13; must match scripts/build_plugin.py's UVX_PYTHON).
  AGENT_PRACTICE_DOCS_BRIDGE_COMMAND
                        Absolute path to a bridge executable supporting mcp and cli ARGS.
                        Defaults to agent-practice-docs-host-bridge on PATH or in ~/.local/bin.
  AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR
                        Client socket directory. Set it to the daemon owner's socket directory.
  AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID
                        Client socket token (default: shared-cpu or shared-gpu).
  AGENT_PRACTICE_DOCS_BIN_DIR      Where bridge mode places the forwarding agent-practice-docs shim
                        (default: ~/.local/bin).
  AGENT_PRACTICE_DOCS_DIST_DIR     Override the staging root under XDG_DATA_HOME/agent-practices. Point this elsewhere to build without
                        overwriting the marketplace roots a live session is reading.
EOF
}

PROJECT_VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
PROJECT_DISTRIBUTION="$(sed -n 's/^name = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
DEFAULT_REPO_REF="$(tr -d '\r\n' <"$ROOT/release-pin.txt")"
MODE="${AGENT_PRACTICE_DOCS_INSTALL_MODE:-repo}"
HOST="${AGENT_PRACTICE_DOCS_INSTALL_HOST:-auto}"
SKIP_CLI=0
DRY_RUN=0
UNINSTALL=0
WRITING_ONLY=0
WITH_WRITING=0
HOST_ARGS=()
case "${1:-}" in
writing-docs)
	WRITING_ONLY=1
	shift
	;;
claude | codex | grok | agy)
	# Preserve the historical "just install HOST" writing-docs shortcut.
	WRITING_ONLY=1
	HOST_ARGS+=("$1")
	shift
	;;
esac
SKIP_REF_CHECK=0
AGENT_PRACTICE_DOCS_REPO_URL="${AGENT_PRACTICE_DOCS_REPO_URL:-https://github.com/sengine-team/agent-practice-docs}"
AGENT_PRACTICE_DOCS_REPO_REF="${AGENT_PRACTICE_DOCS_REPO_REF:-$DEFAULT_REPO_REF}"
DISTRIBUTION="${AGENT_PRACTICE_DOCS_DISTRIBUTION:-}"
WHEEL_VERSION="${AGENT_PRACTICE_DOCS_WHEEL_VERSION:-$PROJECT_VERSION}"
AGENT_PRACTICE_DOCS_WHEEL_DIR="${AGENT_PRACTICE_DOCS_WHEEL_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/agent-practice-docs/wheels}"
# Mirrors scripts/build_plugin.py's UVX_PYTHON; a test asserts the two stay equal.
AGENT_PRACTICE_DOCS_PYTHON="${AGENT_PRACTICE_DOCS_PYTHON:-3.13}"
PUBLISH_WHEEL=0
CLIENT_DEVICE=cpu

if [ "${1:-}" = "local" ] || [ "${1:-}" = "repo" ] || [ "${1:-}" = "client" ] || [ "${1:-}" = "bridge" ]; then
	MODE="$1"
	shift
fi

while [ "$#" -gt 0 ]; do
	case "$1" in
	--ref | --repo-url | --distribution | --wheel-version | --wheel-dir | --client-device)
		if [[ -z ${2:-} || $2 == --* ]]; then
			echo "Missing value for $1" >&2
			exit 2
		fi
		;;
	esac
	case "$1" in
	--host)
		if [[ -z ${2:-} ]]; then
			echo 'Invalid host: --host requires a nonempty value' >&2
			exit 2
		fi
		HOST_ARGS+=("$2")
		shift 2
		;;
	--cli-only)
		HOST_ARGS+=(none)
		shift
		;;
	--with-writing-docs)
		WITH_WRITING=1
		shift
		;;
	--uninstall)
		UNINSTALL=1
		shift
		;;
	--skip-cli)
		SKIP_CLI=1
		shift
		;;
	--ref)
		AGENT_PRACTICE_DOCS_REPO_REF="${2:?missing value for --ref}"
		shift 2
		;;
	--repo-url)
		AGENT_PRACTICE_DOCS_REPO_URL="${2:?missing value for --repo-url}"
		shift 2
		;;
	--distribution)
		DISTRIBUTION="${2:?missing value for --distribution}"
		shift 2
		;;
	--wheel-version)
		WHEEL_VERSION="${2:?missing value for --wheel-version}"
		shift 2
		;;
	--wheel-dir)
		AGENT_PRACTICE_DOCS_WHEEL_DIR="${2:?missing value for --wheel-dir}"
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
	-h | --help)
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
local | repo | client | bridge) ;;
*)
	echo "Invalid mode: $MODE" >&2
	exit 2
	;;
esac

if [ -z "$DISTRIBUTION" ]; then
	DISTRIBUTION="$PROJECT_DISTRIBUTION"
fi

case "$DISTRIBUTION" in
agent-practice-docs) ;;
*)
	echo "Invalid distribution: $DISTRIBUTION (expected agent-practice-docs)" >&2
	exit 2
	;;
esac

case "$CLIENT_DEVICE" in
cpu | gpu) ;;
*)
	echo "Invalid client device: $CLIENT_DEVICE (expected cpu or gpu)" >&2
	exit 2
	;;
esac

if [[ $MODE == bridge ]] && ((! UNINSTALL)); then
	# The host wrapper owns the agent-practice-docs runtime: there is no host CLI to install and no
	# local model to prewarm. Force both off regardless of flags.
	SKIP_CLI=1
fi

if ((${#HOST_ARGS[@]})); then
	HOST=$(
		IFS=,
		echo "${HOST_ARGS[*]}"
	)
fi
selected_hosts=()
case "$HOST" in
auto)
	for host in claude codex grok agy; do
		if command -v "$host" >/dev/null 2>&1; then
			selected_hosts+=("$host")
		else
			echo "$host CLI not found on PATH; skipping."
		fi
	done
	if ((${#selected_hosts[@]} == 0)); then
		if ((WRITING_ONLY)); then
			echo 'Install a host CLI or select --host none.' >&2
			exit 1
		fi
		echo 'No host CLIs found on PATH; CLI install only.'
	fi
	;;
all) selected_hosts=(claude codex grok agy) ;;
both) selected_hosts=(claude codex) ;;
none) ;;
*)
	if [[ ! $HOST =~ ^(claude|codex|grok|agy)(,(claude|codex|grok|agy))*$ ]]; then
		echo "Invalid host: $HOST" >&2
		exit 2
	fi
	IFS=, read -ra requested <<<"$HOST"
	for host in "${requested[@]}"; do
		if [[ " ${selected_hosts[*]-} " != *" $host "* ]]; then
			selected_hosts+=("$host")
		fi
	done
	;;
esac
if ((! DRY_RUN)); then
	for host in ${selected_hosts[@]+"${selected_hosts[@]}"}; do
		if ! command -v "$host" >/dev/null 2>&1; then
			echo "$host CLI not found on PATH; install it first or use --host auto/none." >&2
			exit 1
		fi
	done
fi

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

# One embedding daemon serves every install on the machine and may never idle out, so a
# reinstall would leave it running the previous release while uv replaces its files. Stop it
# with the installed CLI first. Best effort: a connect-only client, whose daemon is owner-only,
# or a machine with no daemon fails the stop, and that must not fail the install.
stop_running_daemon() {
	if ! command -v agent-practice-docs >/dev/null 2>&1; then
		return
	fi
	print_cmd agent-practice-docs embed-daemon stop
	if [ "$DRY_RUN" -eq 0 ]; then
		echo "agent-practice-docs: stopping the embedding daemon before reinstalling; a failed stop is ignored" >&2
		if ! agent-practice-docs embed-daemon stop >/dev/null 2>&1; then
			echo "agent-practice-docs: the embedding daemon stop failed; continuing" >&2
		fi
	fi
}

install_cli() {
	if [ "$DRY_RUN" -eq 0 ] && ! command -v uv >/dev/null 2>&1; then
		echo "uv is required. Install it from https://docs.astral.sh/uv/." >&2
		exit 1
	fi

	if [ "$MODE" = "local" ]; then
		stop_running_daemon
		if ((DRY_RUN)); then
			print_cd_cmd "$ROOT" uv run --no-project --python 3.13 python -m scripts.local_entry install
		else
			local_entry="$(cd "$ROOT" && uv run --no-project --python 3.13 python -m scripts.local_entry install)"
			echo "Installed agent-practice-docs CLI -> $local_entry"
		fi
		return
	fi

	if [ "$MODE" = "client" ]; then
		# Install the specific published wheel to avoid resolving the project from a package index.
		if ! [[ "$WHEEL_VERSION" =~ ^[0-9][0-9A-Za-z.!+_-]*$ ]]; then
			echo "Invalid client wheel version: $WHEEL_VERSION" >&2
			exit 2
		fi
		wheel_path="$AGENT_PRACTICE_DOCS_WHEEL_DIR/${DISTRIBUTION//-/_}-$WHEEL_VERSION-py3-none-any.whl"
		if [[ "$wheel_path" != /* ]]; then
			wheel_path="$PWD/$wheel_path"
		fi
		if [ "$DRY_RUN" -eq 0 ] && [ ! -f "$wheel_path" ]; then
			echo "Client wheel not found: $wheel_path" >&2
			exit 1
		fi
		stop_running_daemon
		run_cmd uv tool install --force --reinstall --link-mode copy --python "$AGENT_PRACTICE_DOCS_PYTHON" \
			--find-links "$AGENT_PRACTICE_DOCS_WHEEL_DIR" "$wheel_path"
		return
	fi

	stop_running_daemon
	run_cmd uv tool install --force --reinstall --link-mode copy "$REPO_PACKAGE"
}

publish_wheel() {
	# Avoid changing the hash of a published wheel that managed clients may still pin.
	run_cmd mkdir -p "$AGENT_PRACTICE_DOCS_WHEEL_DIR"
	published="$AGENT_PRACTICE_DOCS_WHEEL_DIR/${PROJECT_DISTRIBUTION//-/_}-$PROJECT_VERSION-py3-none-any.whl"
	if [ -e "$published" ]; then
		echo "agent-practice-docs: wheel $PROJECT_VERSION already published; keeping it so the client hash pin stays valid" >&2
		return
	fi
	if [ "$DRY_RUN" -eq 1 ]; then
		print_cd_cmd "$ROOT" uv build --wheel --out-dir "$AGENT_PRACTICE_DOCS_WHEEL_DIR"
	else
		(cd "$ROOT" && uv build --wheel --out-dir "$AGENT_PRACTICE_DOCS_WHEEL_DIR")
	fi
}

build_plugin() {
	local host="$1"
	local target="$DIST_DIR/${host}-${MODE}"
	set -- --host "$host" \
		--mode "$MODE" \
		--target "$target" \
		--repo-url "$AGENT_PRACTICE_DOCS_REPO_URL" \
		--repo-ref "$AGENT_PRACTICE_DOCS_REPO_REF" \
		--distribution "$DISTRIBUTION" \
		--wheel-dir "$AGENT_PRACTICE_DOCS_WHEEL_DIR"
	if [ "$MODE" = "bridge" ]; then
		set -- "$@" --bridge-command "$bridge_command"
	fi
	if [ "$MODE" = "client" ]; then
		set -- "$@" --client-device "$CLIENT_DEVICE"
	fi
	# Reuse the CLI runtime when this invocation has already built it.
	if [ -n "${AGENT_PRACTICE_DOCS_TOOL_BIN_DIR:-}" ]; then
		set -- "$@" --tool-bin-dir "$AGENT_PRACTICE_DOCS_TOOL_BIN_DIR"
	fi
	if [ -n "${AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR:-}" ]; then
		set -- "$@" --local-bin-dir "$AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR"
	elif [[ $MODE == local && -n ${local_entry:-} ]]; then
		set -- "$@" --local-bin-dir "${local_entry%/*}"
	fi
	if [[ -z ${AGENT_PRACTICE_DOCS_DIST_DIR:-} ]]; then
		set -- "$@" --snapshot-parent "$DIST_DIR"
	fi
	if ((DRY_RUN)); then
		print_cmd uv run python "$ROOT/scripts/build_plugin.py" "$@"
	else
		(cd "$ROOT" && uv run python "$ROOT/scripts/build_plugin.py" "$@")
	fi
}

prewarm_plugin_env() {
	# Build the exact uvx tool-run environment the plugin's MCP server uses, so the
	# one-time heavy [semantic] (torch) install lands here at install time rather
	# than inside a session's MCP tool-enumeration window — the cold-install that
	# can leave agent-practice-docs "connected but no tools". Best-effort: never fail the
	# install. Local mode installed its runtime venv while building the plugin, and
	# the model cache is shared, so there is nothing extra to pre-warm. Client mode installs no torch
	# and loads no model (it connects to the shared daemon), so there is nothing to warm.
	# Bridge mode installs no host runtime at all — the wrapper container does — so it
	# likewise has nothing to warm here.
	if [ "$MODE" = "local" ] || [ "$MODE" = "client" ] || [ "$MODE" = "bridge" ]; then
		return
	fi
	# `agent-practice-docs warm` builds the uvx env (Layer 1: torch/deps -> fast tool
	# registration) AND downloads the bge-m3 embedding model (Layer 2: instant
	# first semantic query). inproc mode loads the model in-process and exits,
	# so no daemon is left running after install.
	print_cmd env AGENT_PRACTICE_DOCS_SEMANTIC_MODE=inproc uvx --from "$REPO_PACKAGE" agent-practice-docs warm
	if [ "$DRY_RUN" -eq 1 ]; then
		return
	fi
	echo "Pre-warming agent-practice-docs: installing [semantic] deps and downloading the bge-m3"
	echo "model (~5GB on a cold cache; one time). This BLOCKS until the download finishes"
	echo "(progress streamed below) so tool registration AND the first semantic query are"
	echo "instant ..."
	# Stream the download live (visible, blocking) AND capture it so we can report from
	# the actual `semantic_ready` result rather than the exit code (which is always 0).
	warm_log="$(mktemp "${TMPDIR:-/tmp}/agent-practice-docs-warm.XXXXXX")"
	AGENT_PRACTICE_DOCS_SEMANTIC_MODE=inproc uvx --from "$REPO_PACKAGE" agent-practice-docs warm 2>&1 | tee "$warm_log"
	warm_rc="${PIPESTATUS[0]}"
	if grep -q '"semantic_ready": true' "$warm_log"; then
		echo "Pre-warm complete: [semantic] deps + bge-m3 model cached."
	elif [ "$warm_rc" -ne 0 ]; then
		echo "Pre-warm skipped (uvx unavailable or offline); the first session installs on demand." >&2
	else
		echo "WARNING: deps installed but the semantic model did NOT warm (see output above)." >&2
		echo "         agent-practice-docs still works lexically and its tools register; semantic stays" >&2
		echo "         disabled until the cause is resolved (e.g. a broken torch install)." >&2
	fi
	rm -f "$warm_log"
}

# Bridge mode installs no host CLI, but repo docs (AGENT-PRACTICE-DOCS.md and generated
# guidance) use bare `agent-practice-docs ...` commands. Install a forwarding shim so the
# bare command keeps working through the configured bridge executable.
# A foreign `agent-practice-docs` binary (e.g. a uv tool install from local/repo/client mode)
# is never overwritten; the shim is marked so only our own file is ever replaced.
install_bridge_shim() {
	bin_dir="${AGENT_PRACTICE_DOCS_BIN_DIR:-$HOME/.local/bin}"
	shim="$bin_dir/agent-practice-docs"
	bridge_command="${AGENT_PRACTICE_DOCS_BRIDGE_COMMAND:-}"
	if [[ -z $bridge_command ]] && ! bridge_command="$(type -P agent-practice-docs-host-bridge)"; then
		bridge_command="$HOME/.local/bin/agent-practice-docs-host-bridge"
	fi
	if [[ $bridge_command != /* ]]; then
		echo "AGENT_PRACTICE_DOCS_BRIDGE_COMMAND must be an absolute path." >&2
		exit 1
	fi
	if [ "$DRY_RUN" -eq 1 ]; then
		print_cmd install-bridge-shim "$shim" "$bridge_command"
		return
	fi
	if [[ ! -f $bridge_command || ! -x $bridge_command || $bridge_command -ef $shim || $bridge_command == "$shim" ]]; then
		echo "Set AGENT_PRACTICE_DOCS_BRIDGE_COMMAND to an executable distinct from the shim: $bridge_command" >&2
		exit 1
	fi
	if [ -e "$shim" ] && ! grep -q "agent-practice-docs bridge shim" "$shim" 2>/dev/null; then
		echo "WARNING: $shim exists and is not the bridge shim; keeping it." >&2
		echo "         Bare 'agent-practice-docs' runs that binary, not the host bridge. Remove it and" >&2
		echo "         re-run this installer if the bridge should own the command." >&2
		return
	fi
	mkdir -p "$bin_dir"
	tmp_shim="$(mktemp "$bin_dir/.agent-practice-docs.XXXXXX")"
	{
		echo '#!/usr/bin/env bash'
		echo '# agent-practice-docs bridge shim (managed by Agent Practice Docs install.sh bridge mode).'
		printf 'exec %q cli "$@"\n' "$bridge_command"
	} >"$tmp_shim"
	chmod 0755 "$tmp_shim"
	mv -f "$tmp_shim" "$shim"
	echo "Installed agent-practice-docs shim -> $shim (forwards to $bridge_command cli)"
}

# `codex plugin add` can report success while the registration never lands (or a
# later config rewrite removes it) — a cached snapshot under ~/.codex/plugins/cache
# is NOT an installation. Read the layers back and fail actionably when one is missing.
verify_codex_plugin() {
	if [ "$DRY_RUN" -eq 1 ]; then
		return
	fi
	marketplace="agent-practice-docs-${MODE}"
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
	if ! grep -q "^agent-practice-docs@${marketplace}[[:space:]]\{1,\}installed, enabled" \
		<<<"$plugins_out"; then
		missing="${missing:+$missing; }plugin agent-practice-docs@${marketplace} is not installed and enabled"
	fi
	if [ -n "$missing" ]; then
		echo "ERROR: Codex registration verification failed: ${missing}." >&2
		echo "       'codex plugin add' completed but 'codex plugin list' does not reflect it;" >&2
		echo "       a cached snapshot under ~/.codex/plugins/cache is not an installation." >&2
		echo "       Re-run: ./install.sh ${MODE} --skip-cli --host codex" >&2
		exit 1
	fi
	echo "Verified Codex registration: marketplace '${marketplace}' present, agent-practice-docs@${marketplace} installed and enabled."
}

# Every reinstall changes the plugin's Codex content hash, so new Codex sessions stop at
# "Hooks need review" until its hooks are trusted again. agent-ops re-trusts them. An
# agent-ops that is missing or predates --plugin only warns; a failed re-trust fails.
trust_codex_hooks() {
	selector="agent-practice-docs@agent-practice-docs-${MODE}"
	if [ "$DRY_RUN" -eq 1 ]; then
		print_cmd agent-ops trust-codex-hooks --plugin "$selector"
		return
	fi
	if ! command -v agent-ops >/dev/null 2>&1; then
		echo "WARNING: agent-ops is not on PATH; Codex will ask to review ${selector} hooks. Run: agent-ops trust-codex-hooks --plugin ${selector}" >&2
		return
	fi
	help_out="$(agent-ops trust-codex-hooks --help 2>&1)" || help_out=""
	# A here-string, not a pipe: see verify_codex_plugin.
	if ! grep -q -- "--plugin" <<<"$help_out"; then
		echo "WARNING: installed agent-ops trust-codex-hooks has no --plugin; Codex will ask to review ${selector} hooks until agent-ops is updated." >&2
		return
	fi
	if ! run_cmd agent-ops trust-codex-hooks --plugin "$selector"; then
		echo "ERROR: 'agent-ops trust-codex-hooks --plugin ${selector}' failed; Codex will ask to review its hooks." >&2
		echo "       Fix agent-ops, then re-run: ./install.sh ${MODE} --skip-cli --host codex" >&2
		exit 1
	fi
}

verify_claude_plugin() {
	if [ "$DRY_RUN" -eq 1 ]; then
		return
	fi
	marketplace="agent-practice-docs-${MODE}"
	if ! plugins_out="$(claude plugin list 2>/dev/null)"; then
		echo "WARNING: 'claude plugin list' exited non-zero; checking what it printed." >&2
	fi
	if ! grep -F -A4 "agent-practice-docs@${marketplace}" <<<"$plugins_out" | grep -F "✔ enabled" >/dev/null; then
		echo "ERROR: Claude registration verification failed: agent-practice-docs@${marketplace} is not" >&2
		echo "       installed and enabled according to 'claude plugin list'." >&2
		echo "       Re-run: ./install.sh ${MODE} --skip-cli --host claude" >&2
		exit 1
	fi
	echo "Verified Claude registration: agent-practice-docs@${marketplace} installed and enabled."
}

register_plugin() {
	local host=$1 name=$2 target=$3 market=$4 action=install other
	shift 4
	if ((UNINSTALL)); then action=uninstall; fi
	if ((! DRY_RUN)); then
		python3 "$ROOT/scripts/plugin_registration.py" "$host" "$name" "$action" "$target" "$market" "$@"
		return
	fi
	case "$host" in
	claude | codex)
		print_cmd "$host" plugin marketplace list --json
		echo 'If present and being removed or replaced:'
		for other in "$market" "$@"; do
			if [[ $host == codex ]]; then
				print_cmd codex plugin remove "$name@$other"
			else
				print_cmd claude plugin uninstall --scope user "$name@$other" --keep-data
			fi
			print_cmd "$host" plugin marketplace remove "$other"
		done
		if ((! UNINSTALL)); then
			if [[ $host == codex ]]; then
				print_cmd codex plugin marketplace add "$target"
				print_cmd codex plugin add "$name@$market"
			else
				print_cmd claude plugin marketplace add "$target" --scope user
				print_cmd claude plugin install --scope user "$name@$market"
			fi
		fi
		;;
	grok)
		print_cmd grok plugin list --json
		print_cmd grok plugin uninstall "<matching registration for $name>" --keep-data
		if ((! UNINSTALL)); then print_cmd grok plugin install "$target" --trust; fi
		if [[ $name == agent-practice-docs ]]; then
			if ((UNINSTALL)); then
				print_cmd grok mcp remove --scope user "$name"
			else print_cmd grok mcp add --scope user "$name" -- "<staged MCP command and arguments>"; fi
		fi
		;;
	agy)
		if ((UNINSTALL)); then
			print_cmd agy plugin uninstall "$name"
		else
			print_cmd agy plugin validate "$target" --strict
			print_cmd agy plugin install "$target"
		fi
		;;
	esac
}

core_host() {
	local host=$1 target="$DIST_DIR/$1-$MODE" mode
	local others=()
	for mode in local repo client bridge; do
		if [[ $mode != "$MODE" ]]; then others+=("agent-practice-docs-$mode"); fi
	done
	if ((! UNINSTALL)); then
		if ((DRY_RUN)); then
			build_plugin "$host"
		else
			target=$(build_plugin "$host")
		fi
	fi
	if [[ $host == grok ]]; then target+="/plugins/agent-practice-docs"; fi
	register_plugin "$host" agent-practice-docs "$target" "agent-practice-docs-$MODE" "${others[@]}"
	if ((! UNINSTALL)); then
		case "$host" in
		claude) verify_claude_plugin ;;
		codex)
			verify_codex_plugin
			trust_codex_hooks
			;;
		esac
	fi
}

reject_repo_url_userinfo() {
	repo_url="${AGENT_PRACTICE_DOCS_REPO_URL#git+}"
	case "$repo_url" in
	*://*@* | *://*\?* | *://*\#*)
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
	case "$AGENT_PRACTICE_DOCS_REPO_REF" in
	refs/heads/*)
		echo "Repo-pinned ref must be a semver tag or full commit SHA, not a branch: $AGENT_PRACTICE_DOCS_REPO_REF" >&2
		exit 2
		;;
	esac
	if printf '%s' "$AGENT_PRACTICE_DOCS_REPO_REF" | grep -Eq '^v?[0-9]+\.[0-9]+\.[0-9]+([-.+][A-Za-z0-9.-]+)?$'; then
		return
	fi
	if printf '%s' "$AGENT_PRACTICE_DOCS_REPO_REF" | grep -Eq '^[0-9a-fA-F]{40}$'; then
		return
	fi
	echo "Repo-pinned ref must be a semver tag (for example v0.2.2) or full commit SHA: $AGENT_PRACTICE_DOCS_REPO_REF" >&2
	exit 2
}

validate_repo_ref() {
	if [ "$MODE" != "repo" ] || [ "$SKIP_REF_CHECK" -eq 1 ]; then
		return
	fi
	validate_repo_ref_shape
	if ! command -v git >/dev/null 2>&1; then
		echo "git is required to validate repo-pinned ref '$AGENT_PRACTICE_DOCS_REPO_REF'." >&2
		exit 1
	fi
	repo_url="${AGENT_PRACTICE_DOCS_REPO_URL#git+}"
	if git ls-remote --exit-code "$repo_url" \
		"refs/tags/$AGENT_PRACTICE_DOCS_REPO_REF" >/dev/null 2>&1; then
		return
	fi
	if printf '%s' "$AGENT_PRACTICE_DOCS_REPO_REF" | grep -Eq '^[0-9a-fA-F]{40}$'; then
		if git ls-remote "$repo_url" | grep -Eiq "^${AGENT_PRACTICE_DOCS_REPO_REF}[0-9a-fA-F]*[[:space:]]"; then
			return
		fi
		temp_git_dir="$(mktemp -d "${TMPDIR:-/tmp}/agent-practice-docs-ref.XXXXXX")" || {
			echo "Could not create a temporary repository to validate '$AGENT_PRACTICE_DOCS_REPO_REF'." >&2
			exit 1
		}
		if git init --bare --quiet "$temp_git_dir" &&
			git -C "$temp_git_dir" fetch --quiet --depth=1 --no-tags "$repo_url" "$AGENT_PRACTICE_DOCS_REPO_REF"; then
			fetched_ref="$(git -C "$temp_git_dir" rev-parse FETCH_HEAD)"
			rm -rf "$temp_git_dir"
			if [ "$(printf '%s' "$fetched_ref" | tr '[:upper:]' '[:lower:]')" = \
				"$(printf '%s' "$AGENT_PRACTICE_DOCS_REPO_REF" | tr '[:upper:]' '[:lower:]')" ]; then
				return
			fi
		else
			rm -rf "$temp_git_dir"
		fi
	fi
	echo "Repo-pinned ref '$AGENT_PRACTICE_DOCS_REPO_REF' was not found in $repo_url." >&2
	echo "Publish that tag/ref first, or pass --ref/AGENT_PRACTICE_DOCS_REPO_REF for an existing ref." >&2
	exit 1
}

# shellcheck source=scripts/writing-docs-host.sh
source "$ROOT/scripts/writing-docs-host.sh"
if ((! WRITING_ONLY)); then
	if ((UNINSTALL)); then
		if ((! SKIP_CLI)); then
			shim="${AGENT_PRACTICE_DOCS_BIN_DIR:-$HOME/.local/bin}/agent-practice-docs"
			if [[ ! -L $shim && -f $shim ]] && grep -Fxq '# agent-practice-docs bridge shim (managed by Agent Practice Docs install.sh bridge mode).' "$shim"; then
				run_cmd rm -- "$shim"
			fi
		fi
	else
		reject_repo_url_userinfo
		REPO_PACKAGE="${DISTRIBUTION}[semantic] @ git+${AGENT_PRACTICE_DOCS_REPO_URL#git+}@$AGENT_PRACTICE_DOCS_REPO_REF"
		validate_repo_ref
		if ((PUBLISH_WHEEL)); then publish_wheel; fi
		if ((! SKIP_CLI)); then install_cli; fi
		if [[ $MODE == bridge ]]; then install_bridge_shim; fi
	fi
fi

for host in ${selected_hosts[@]+"${selected_hosts[@]}"}; do
	if ((! WRITING_ONLY)); then core_host "$host"; fi
	if ((WRITING_ONLY || WITH_WRITING)); then writing_docs_host "$host"; fi
done
if ((! WRITING_ONLY && ! UNINSTALL && ${#selected_hosts[@]})); then prewarm_plugin_env; fi
if ((! WRITING_ONLY && UNINSTALL && ! SKIP_CLI)) && [[ $MODE != bridge ]]; then
	if ((DRY_RUN)); then
		if [[ $MODE == local ]]; then
			print_cd_cmd "$ROOT" uv run --no-project --python 3.13 python -m scripts.local_entry uninstall
		fi
		print_cmd uv tool uninstall agent-practice-docs
	elif command -v uv >/dev/null; then
		if [[ $MODE == local ]]; then
			(cd "$ROOT" && uv run --no-project --python 3.13 python -m scripts.local_entry uninstall)
		fi
		installed_tools=$(uv tool list)
		if grep -q '^agent-practice-docs ' <<<"$installed_tools"; then
			run_cmd uv tool uninstall agent-practice-docs
		fi
	fi
fi
echo "Done."
