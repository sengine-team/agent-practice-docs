# Run just to list the recipes. Run just ci for the full local gate.
# This file holds every build, test, install and release command.
set shell := ["sh", "-eu", "-c"]
set dotenv-filename := ".env.just"
set positional-arguments

VERSION := `sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1`
DISTRIBUTION := `sed -n 's/^name = "\(.*\)"/\1/p' pyproject.toml | head -1`
ARCHIVE_NAME := replace(DISTRIBUTION, "-", "_") + "-" + VERSION
RELEASE_REF := `tr -d '\r\n' < release-pin.txt`

# The caller's environment wins over each default.
export AGENT_PRACTICE_DOCS_REPO_REF := env("AGENT_PRACTICE_DOCS_REPO_REF", RELEASE_REF)
export AGENT_PRACTICE_DOCS_REPO_URL := env("AGENT_PRACTICE_DOCS_REPO_URL", "https://github.com/sengine-team/agent-practice-docs")
export AGENT_PRACTICE_DOCS_DISTRIBUTION := env("AGENT_PRACTICE_DOCS_DISTRIBUTION", "")

# Build recipes default to checkout artifacts. The installer defaults to XDG data.
export APD_BUILD_ARTIFACT_DIR := env("AGENT_PRACTICE_DOCS_DIST_DIR", justfile_directory() / "dist")

# List available recipes.
default:
    @just --list --unsorted

# Sync dev + semantic deps, install mise tools when available, and install pre-commit hooks when supported.
setup:
    #!/bin/sh
    set -eu
    uv sync --group all-dev --extra semantic
    if command -v mise >/dev/null 2>&1; then
        mise install
    fi
    if [ -f .git ]; then
        echo "Skipping pre-commit hook install in linked worktree."
    elif [ -n "$(git config --get core.hooksPath 2>/dev/null)" ]; then
        echo "Skipping pre-commit hook install because core.hooksPath is set."
    else
        uv run pre-commit install --hook-type pre-commit --hook-type commit-msg
    fi

# Install Agent Practice Docs with the same arguments as ./install.sh.
install *args:
    @./install.sh "$@"

# Register the local plugin or print the ACP session entry.
install-agent-practice-docs agent:
    #!/bin/sh
    set -eu
    if [ "$1" != acp ]; then exec ./install.sh local --skip-cli --host "$1"; fi
    exec uv run --no-project --python 3.13 python -m scripts.local_entry acp

# Install the local semantic runtime and auto-reinstall detected host plugins.
install-local:
    ./install.sh local

# Install semantic CLI and auto-reinstall detected host plugins pinned to AGENT_PRACTICE_DOCS_REPO_REF.
install-repo:
    ./install.sh repo

# Install the CLI from a built copy of this checkout.
install-cli-local:
    ./install.sh local --host none

# Install semantic CLI from git repo pinned to AGENT_PRACTICE_DOCS_REPO_REF.
install-cli-repo:
    ./install.sh repo --host none

# Alias for local Claude plugin install.
install-claude: install-claude-plugin-local

# Build and install local Claude plugin.
install-claude-plugin-local:
    ./install.sh local --skip-cli --host claude

# Build and install repo-pinned Claude plugin.
install-claude-plugin-repo:
    ./install.sh repo --skip-cli --host claude

# Build and install deployed Claude plugin (published wheel + shared daemon).
install-claude-plugin-client:
    ./install.sh client --skip-cli --host claude

# Alias for local Codex plugin install.
install-codex: install-codex-plugin-local

# Build and install local Codex plugin.
install-codex-plugin-local:
    ./install.sh local --skip-cli --host codex

# Build and install repo-pinned Codex plugin.
install-codex-plugin-repo:
    ./install.sh repo --skip-cli --host codex

# Build and install deployed Codex plugin (published wheel + shared daemon).
install-codex-plugin-client:
    ./install.sh client --skip-cli --host codex

# Build local host plugin artifacts.
build-plugins-local: build-claude-plugin-local build-codex-plugin-local

# Build repo-pinned host plugin artifacts.
build-plugins-repo: build-claude-plugin-repo build-codex-plugin-repo

# Local plugin builds in recipes install the checkout's runtime venv under the run's temp
# dir, so `just ci` never adds one to the installer's XDG data root.
LOCAL_RUNTIME_ROOT := env("AGENT_PRACTICE_DOCS_RUNTIME_ROOT", env("TMPDIR", env("TEMP", "/tmp")) / "agent-practice-docs-runtimes")

# Stage dist/claude-local marketplace from this checkout.
build-claude-plugin-local $AGENT_PRACTICE_DOCS_RUNTIME_ROOT=LOCAL_RUNTIME_ROOT:
    uv run python scripts/build_plugin.py --host claude --mode local --target "$APD_BUILD_ARTIFACT_DIR/claude-local"

# Stage dist/claude-repo marketplace pinned to AGENT_PRACTICE_DOCS_REPO_REF.
build-claude-plugin-repo:
    uv run python scripts/build_plugin.py --host claude --mode repo --target "$APD_BUILD_ARTIFACT_DIR/claude-repo" --repo-url "$AGENT_PRACTICE_DOCS_REPO_URL" --repo-ref "$AGENT_PRACTICE_DOCS_REPO_REF"

# Stage dist/codex-local marketplace from this checkout.
build-codex-plugin-local $AGENT_PRACTICE_DOCS_RUNTIME_ROOT=LOCAL_RUNTIME_ROOT:
    uv run python scripts/build_plugin.py --host codex --mode local --target "$APD_BUILD_ARTIFACT_DIR/codex-local"

# Stage dist/codex-repo marketplace pinned to AGENT_PRACTICE_DOCS_REPO_REF.
build-codex-plugin-repo:
    uv run python scripts/build_plugin.py --host codex --mode repo --target "$APD_BUILD_ARTIFACT_DIR/codex-repo" --repo-url "$AGENT_PRACTICE_DOCS_REPO_URL" --repo-ref "$AGENT_PRACTICE_DOCS_REPO_REF"

# Remove installed local/repo agent-practice-docs plugins from both hosts.
uninstall: uninstall-claude-plugin uninstall-codex-plugin

# Remove agent-practice-docs Claude plugin and local marketplaces.
uninstall-claude-plugin:
    claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-local || true
    claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-repo || true
    claude plugin uninstall --scope user agent-practice-docs || true
    claude plugin marketplace remove agent-practice-docs-local || true
    claude plugin marketplace remove agent-practice-docs-repo || true

# Remove agent-practice-docs Codex plugin and local marketplaces.
uninstall-codex-plugin:
    codex plugin remove agent-practice-docs@agent-practice-docs-local || true
    codex plugin remove agent-practice-docs@agent-practice-docs-repo || true
    codex plugin marketplace remove agent-practice-docs-local || true
    codex plugin marketplace remove agent-practice-docs-repo || true

# Remove the project virtual environment.
remove-venv:
    rm -rf .venv

# Rebuild the local development environment.
reset: clean remove-venv setup

# Upgrade lockfile and resync dev + semantic dependencies.
upgrade-deps:
    uv lock --upgrade
    uv sync --group all-dev --extra semantic

# Run ruff lint checks without writing.
lint-py:
    uv run --locked ruff check --no-fix .

# Apply ruff lint fixes.
lint-fix-py:
    uv run --locked ruff check --fix .

# Check Python formatting without writing.
format-check-py:
    uv run --locked ruff format --check .

# Format Python files in place.
format-py:
    uv run --locked ruff format .

# Run basedpyright in strict mode.
typecheck-py:
    uv run --locked basedpyright --threads

# Lint tracked shell scripts, found by extension or shebang.
lint-sh:
    #!/bin/sh
    set -euf
    for t in shfmt shellcheck; do
        command -v "$t" >/dev/null || { echo "install $t" >&2; exit 1; }
    done
    IFS='
    '
    set -- $(git ls-files -z | xargs -0 -r shfmt -f)
    [ "$#" -gt 0 ] || { echo "lint-sh: no tracked shell scripts" >&2; exit 1; }
    shellcheck "$@"

# Check formatting of tracked shell scripts without writing.
format-check-sh:
    #!/bin/sh
    set -euf
    command -v shfmt >/dev/null || { echo "install shfmt" >&2; exit 1; }
    IFS='
    '
    set -- $(git ls-files -z | xargs -0 -r shfmt -f)
    [ "$#" -gt 0 ] || { echo "format-check-sh: no tracked shell scripts" >&2; exit 1; }
    shfmt -d "$@"

# Rewrite tracked shell scripts in place.
format-sh:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git ls-files -z | xargs -0 -r shfmt -f)
    [ "$#" -gt 0 ] || { echo "format-sh: no tracked shell scripts" >&2; exit 1; }
    shfmt -w "$@"

# Check justfile and TOML formatting.
format-check-config: format-check-just-config format-check-toml-config

# Lint workflows, Markdown, YAML, TOML and the exclusion ratchet.
lint-config: lint-actions-config lint-md-config lint-yaml-config lint-toml-config check-exclusions-config

format-check-just-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*justfile' '*Justfile' '*.just')
    [ "$#" -gt 0 ] || { echo "no justfiles; skipping"; exit 0; }
    for f in "$@"; do just --unstable --fmt --check --justfile "$f"; done

format-check-toml-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*.toml')
    [ "$#" -gt 0 ] || { echo "no TOML files; skipping"; exit 0; }
    command -v taplo >/dev/null || { echo "install taplo" >&2; exit 1; }
    taplo fmt --check "$@"

lint-toml-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*.toml')
    [ "$#" -gt 0 ] || { echo "no TOML files; skipping"; exit 0; }
    command -v taplo >/dev/null || { echo "install taplo" >&2; exit 1; }
    taplo lint "$@"

lint-actions-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '.github/workflows/*.yml' '.github/workflows/*.yaml')
    [ "$#" -gt 0 ] || { echo "no workflows; skipping"; exit 0; }
    for t in actionlint zizmor; do
        command -v "$t" >/dev/null || { echo "install $t" >&2; exit 1; }
    done
    actionlint "$@"
    zizmor --offline "$@"

lint-md-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    if [ -s strict-exclusions.txt ]; then
        set -- $(git -c core.quotepath=off ls-files -- '*.md' | grep -Fvx -f strict-exclusions.txt || true)
    else
        set -- $(git -c core.quotepath=off ls-files -- '*.md')
    fi
    [ "$#" -gt 0 ] || { echo "no Markdown files; skipping"; exit 0; }
    command -v markdownlint-cli2 >/dev/null || { echo "install markdownlint-cli2" >&2; exit 1; }
    markdownlint-cli2 "$@"

lint-yaml-config:
    #!/bin/sh
    set -euf
    IFS='
    '
    set -- $(git -c core.quotepath=off ls-files -- '*.yml' '*.yaml')
    [ "$#" -gt 0 ] || { echo "no YAML files; skipping"; exit 0; }
    command -v yamllint >/dev/null || { echo "install yamllint" >&2; exit 1; }
    yamllint --strict "$@"

check-exclusions-config:
    #!/bin/sh
    set -eu
    max=52
    n=$(grep -c . strict-exclusions.txt || true)
    [ "$n" -le "$max" ] || { echo "strict-exclusions.txt grew to $n (max $max)" >&2; exit 1; }

# Run all lint checks (Python, shell, config).
lint: lint-py lint-sh lint-config

# Alias for Python lint checks.
lint-check: lint-py

# Apply ruff lint fixes and formatting.
format:
    uv run --locked ruff check --select I --fix .
    uv run --locked ruff check --fix .
    uv run --locked ruff format .

# Check formatting for Python, shell and config files.
format-check: format-check-py format-check-sh format-check-config

# Run basedpyright.
typecheck: typecheck-py

# Run pytest. Pass pytest arguments, such as a node id or -k 'a or b'.
# agent-practice-builds: pytest
test *args:
    #!/bin/sh
    set -eu
    exec scripts/with-build-scratch uv run pytest -q -n "${PYTEST_WORKERS:-8}" "$@"

# Run static test-suite audit (monolithic files, sleep flakiness, and test hazards).
test-audit *args:
    #!/bin/sh
    set -eu
    command -v audit-tests >/dev/null || { echo "install audit-tests" >&2; exit 1; }
    has_path=0
    for arg in "$@"; do
        case "$arg" in
            -*) ;;
            *) [ -e "$arg" ] && has_path=1 ;;
        esac
    done
    if [ "$has_path" -eq 1 ]; then
        exec audit-tests "$@"
    fi
    exec audit-tests "$@" tests

_select-tests base:
    #!/usr/bin/env bash
    set -euo pipefail
    args=(test-select --base "$1" --format pytest --record-selection)
    if [[ -n "${SPRAWL_BIN:-}" ]]; then exec "$SPRAWL_BIN" "${args[@]}"; fi
    common=$(git rev-parse --path-format=absolute --git-common-dir)
    lib=${SPRAWL_LIB:-"$common/../../agent-practice-sprawl/scripts/lib"}
    if [[ -f "$lib/../agent_practice_sprawl_main.py" ]]; then
        exec python3 -I "$lib/../agent_practice_sprawl_main.py" "${args[@]}"
    fi
    exec agent-practice-sprawl "${args[@]}"

[doc("Run pytest for changes since BASE and direct consumers. Uncertain selections run the full suite.")]
test-changed base="origin/master" *args:
    #!/usr/bin/env bash
    set -euo pipefail
    base=$1; shift
    files=()
    if selection=$(just _select-tests "$base") && [[ -n "$selection" ]]; then
        while IFS= read -r path; do
            case "$path" in
                ./tests/*.py|./marketplace/tests/*.py) ;;
                *) files=(); break ;;
            esac
            [[ -f "$path" && "$path" != */../* ]] || { files=(); break; }
            files+=("$path")
        done <<<"$selection"
    fi
    if (( ! ${#files[@]} )); then files=(tests marketplace/tests); fi
    exec scripts/with-build-scratch uv run pytest -q -n "${PYTEST_WORKERS:-8}" "$@" "${files[@]}"

# Run pre-commit on all files; fails if any hook modified a file (exit 2 on a dirty tree).
pre-commit-check:
    #!/bin/sh
    set -eu
    if ! git diff --quiet || ! git diff --cached --quiet; then
        echo "pre-commit-check: working tree is dirty; commit or stash first."
        echo "It cannot tell hook edits from yours."
        exit 2
    fi
    uv run pre-commit run --all-files
    if ! git diff --quiet; then
        echo
        echo "pre-commit-check: hooks modified files. Run 'just format', review, and commit."
        git --no-pager diff --stat
        exit 1
    fi

# Rewrite the writing-docs plugin's fallback scan copies from the package source.
writing-fallback:
    uv run python scripts/sync_writing_fallback.py

# Validate staged Codex and Claude plugin artifacts.
plugin-check: build-plugins-local build-plugins-repo
    #!/bin/sh
    set -eu
    uv run python scripts/validate_plugin_artifacts.py
    if [ -f "${CODEX_HOME:-$HOME/.codex}"/skills/.system/plugin-creator/scripts/validate_plugin.py ]; then
        uv run python "${CODEX_HOME:-$HOME/.codex}"/skills/.system/plugin-creator/scripts/validate_plugin.py .
        uv run python "${CODEX_HOME:-$HOME/.codex}"/skills/.system/plugin-creator/scripts/validate_plugin.py dist/codex-local/plugins/agent-practice-docs
        uv run python "${CODEX_HOME:-$HOME/.codex}"/skills/.system/plugin-creator/scripts/validate_plugin.py dist/codex-repo/plugins/agent-practice-docs
    else
        echo "Skipping Codex plugin validator; validator script not found."
    fi
    if command -v claude >/dev/null 2>&1; then
        claude plugin validate --strict .claude-plugin/plugin.json
        claude plugin validate --strict dist/claude-local/plugins/agent-practice-docs
        claude plugin validate --strict dist/claude-repo/plugins/agent-practice-docs
        claude plugin validate --strict dist/claude-local
        claude plugin validate --strict dist/claude-repo
    else
        echo "Skipping Claude plugin validation; claude CLI not found."
    fi

# Smoke-test generated local MCP startup.
mcp-startup-smoke: mcp-startup-smoke-codex-local mcp-startup-smoke-claude-local

# Smoke-test generated local Codex MCP startup.
mcp-startup-smoke-codex-local: build-codex-plugin-local
    uv run python scripts/mcp_startup_smoke.py \
        --manifest dist/codex-local/plugins/agent-practice-docs/.codex-plugin/plugin.json \
        --fixture-repo \
        --disable-semantic \
        --timeout-sec 30

# Smoke-test generated local Claude MCP startup.
mcp-startup-smoke-claude-local: build-claude-plugin-local
    uv run python scripts/mcp_startup_smoke.py \
        --manifest dist/claude-local/plugins/agent-practice-docs/.claude-plugin/plugin.json \
        --fixture-repo \
        --disable-semantic \
        --timeout-sec 30

# Smoke-test generated repo-pinned MCP startup.
mcp-startup-smoke-repo: mcp-startup-smoke-codex-repo mcp-startup-smoke-claude-repo

# Smoke-test generated repo-pinned Codex MCP startup.
mcp-startup-smoke-codex-repo: repo-ref-check build-codex-plugin-repo
    uv run python scripts/mcp_startup_smoke.py \
        --manifest dist/codex-repo/plugins/agent-practice-docs/.codex-plugin/plugin.json \
        --fixture-repo \
        --disable-semantic \
        --timeout-sec 30

# Smoke-test generated repo-pinned Claude MCP startup.
mcp-startup-smoke-claude-repo: repo-ref-check build-claude-plugin-repo
    uv run python scripts/mcp_startup_smoke.py \
        --manifest dist/claude-repo/plugins/agent-practice-docs/.claude-plugin/plugin.json \
        --fixture-repo \
        --disable-semantic \
        --timeout-sec 30

# Smoke-test generated local MCP manifests against this repo.
mcp-dogfood: mcp-dogfood-codex-local mcp-dogfood-claude-local

# Dogfood generated local Codex MCP against this repo.
mcp-dogfood-codex-local: build-codex-plugin-local
    uv run python scripts/mcp_startup_smoke.py \
        --manifest dist/codex-local/plugins/agent-practice-docs/.codex-plugin/plugin.json \
        --cwd "{{ justfile_directory() }}" \
        --call-find-docs \
        --find-query "repo-wide doc discovery" \
        --expect-path docs/architecture/discovery-indexing.md \
        --expect-backend hybrid

# Dogfood generated local Claude MCP against this repo.
mcp-dogfood-claude-local: build-claude-plugin-local
    uv run python scripts/mcp_startup_smoke.py \
        --manifest dist/claude-local/plugins/agent-practice-docs/.claude-plugin/plugin.json \
        --cwd "{{ justfile_directory() }}" \
        --call-find-docs \
        --find-query "repo-wide doc discovery" \
        --expect-path docs/architecture/discovery-indexing.md \
        --expect-backend hybrid

# Build Python distribution packages.
build:
    rm -f dist/*.tar.gz dist/*.whl
    uv build

# Validate AGENT_PRACTICE_DOCS_REPO_REF exists without installing packages or plugins.
repo-ref-check:
    ./install.sh repo --host none --skip-cli

# Verify release-critical files are tracked and archives match VERSION.
release-source-check:
    #!/bin/sh
    set -eu
    git ls-files --error-unmatch \
        skills/doc-migrator/SKILL.md \
        skills/doc-migrator/agents/openai.yaml \
        tests/project/scripts/test_mcp_startup_smoke.py >/dev/null
    for archive in dist/*.tar.gz dist/*.whl; do
        [ -f "$archive" ] || continue
        case "$archive" in
            dist/{{ ARCHIVE_NAME }}.tar.gz|dist/{{ ARCHIVE_NAME }}-py3-none-any.whl) ;;
            *) echo "Unexpected release archive for {{ DISTRIBUTION }} {{ VERSION }}: $archive"; exit 1 ;;
        esac
    done

# Run hybrid smoke when semantic embeddings are available (exit 77 from the probe means skip).
semantic-smoke:
    #!/bin/sh
    set -eu
    status=0
    AGENT_PRACTICE_DOCS_SEMANTIC_MODE=inproc uv run python -c "import agent_practice_docs.semantic.embedding.embed as m; raise SystemExit(0 if m.is_available(load=True) else 77)" || status=$?
    if [ "$status" -eq 0 ]; then
        AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC=1 uv run pytest -q \
            tests/semantic/embedding/test_embed_model_loading.py::test_required_semantic_available_when_requested \
            tests/index/indexer/test_hybrid_incremental.py::test_required_semantic_build_uses_hybrid_when_requested
    elif [ "$status" -eq 77 ]; then
        echo "Skipping semantic smoke: semantic embeddings unavailable in this environment."
    else
        exit "$status"
    fi

# Run CI plus release source and repo-pinned runtime gates.
release-check: ci-core repo-ref-check mcp-startup-smoke-repo release-source-check

# Core CI gates, what the CI workflow runs: pre-commit, tests, plugin checks, MCP and semantic smoke, build.
ci-core: pre-commit-check test plugin-check mcp-startup-smoke semantic-smoke build

# Full local gate: format and lint checks, ci-core on build scratch without pre-commit's second
# ruff run, then docs, sprawl, and the fast deterministic count perf budget.
ci: format-check lint && docs sprawl sprawl-perf-ci
    SKIP="ruff-check,ruff-format${SKIP:+,$SKIP}" scripts/with-build-scratch "{{ just_executable() }}" ci-core

# Run pre-commit plus the core CI gates.
ci-slow: pre-commit-check ci-core

# Check indexed documentation, as the CI workflow does.
docs:
    uv run agent-practice-docs check --strict --repo .

# Compare the current code against the Agent Practice Sprawl baseline.
sprawl *args:
    @agent-practice-sprawl check --no-update "$@"

# Run fast deterministic count performance budgets (wired into ci; keeps wall budgets out).
sprawl-perf-ci:
    @agent-practice-sprawl perf --no-update --name index-work

# Run Sprawl performance budgets (default includes just-ci wall time; keep wall budgets out of ci).
sprawl-perf *args:
    @agent-practice-sprawl perf --no-update "$@"

# Run read-only Sprawl audit against per-language base standards and integration-point complexity.
sprawl-audit *args:
    @agent-practice-sprawl audit "$@"

# Run format, lint, typecheck, tests and both repository checks.
check: format-check lint typecheck test docs sprawl

# Remove build, plugin, coverage and cache artifacts, then reclaim completed test runs on the scratch disk.
clean:
    rm -rf dist build htmlcov .coverage .coverage.* coverage.xml .agent-practice-docs
    find . -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
    find . -type d -name ".pytest_cache" -prune -exec rm -rf {} + 2>/dev/null || true
    find . -type d -name "*.egg-info" -prune -exec rm -rf {} + 2>/dev/null || true
    @scripts/clean-build-scratch agent-practice-docs
