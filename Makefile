AI ?=
LOG := .ci-ai.log
VERSION := $(shell sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)
DISTRIBUTION := $(shell sed -n 's/^name = "\(.*\)"/\1/p' pyproject.toml | head -1)
ARCHIVE_NAME := $(subst -,_,$(DISTRIBUTION))-$(VERSION)
RELEASE_REF := $(shell tr -d '\r\n' < release-pin.txt)
AGENT_PRACTICE_DOCS_REPO_REF ?= $(RELEASE_REF)
AGENT_PRACTICE_DOCS_REPO_URL ?= https://github.com/sengine-team/agent-practice-docs
# Where staged marketplace artifacts are written. One setting for install.sh, these
# build targets and the validator, so a build never overwrites the marketplace root a
# live Claude or Codex session is reading.
AGENT_PRACTICE_DOCS_DIST_DIR ?= dist
export AGENT_PRACTICE_DOCS_REPO_REF
export AGENT_PRACTICE_DOCS_REPO_URL
export AGENT_PRACTICE_DOCS_DISTRIBUTION
export AGENT_PRACTICE_DOCS_DIST_DIR

ifdef AI
_goals := $(or $(MAKECMDGOALS),ci)
.PHONY: $(_goals)
$(_goals):
	@rm -f $(LOG)
	@$(MAKE) --no-print-directory AI= $@ > $(LOG) 2>&1 \
		&& echo "$@ passed (log: $(LOG))" \
		|| (echo "$@ failed:"; tail -80 $(LOG); echo "(full log: $(LOG))"; exit 1)

else

.PHONY: help setup install install-local install-repo install-cli-local install-cli-repo \
	install-claude install-claude-plugin-local install-claude-plugin-repo install-claude-plugin-client \
	install-codex install-codex-plugin-local install-codex-plugin-repo install-codex-plugin-client \
	build-plugins-local build-plugins-repo build-claude-plugin-local build-claude-plugin-repo \
		build-codex-plugin-local build-codex-plugin-repo uninstall uninstall-claude-plugin \
		uninstall-codex-plugin remove-venv reset upgrade-deps lint-check format typecheck \
	format-check test test-single test-k pre-commit-check plugin-check build repo-ref-check \
		mcp-startup-smoke mcp-startup-smoke-codex-local mcp-startup-smoke-claude-local \
		mcp-startup-smoke-repo mcp-startup-smoke-codex-repo mcp-startup-smoke-claude-repo \
		mcp-dogfood mcp-dogfood-codex-local mcp-dogfood-claude-local \
		release-source-check semantic-smoke clean ci ci-slow writing-fallback

.DEFAULT_GOAL := help

help: ## Show this help message
	@echo "Available commands:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-28s %s\n", $$1, $$2}'

setup: ## Sync dev + semantic deps and install pre-commit hooks when supported
	uv sync --group all-dev --extra semantic
	@if [ -f .git ]; then \
		echo "Skipping pre-commit hook install in linked worktree."; \
	elif [ -n "$$(git config --get core.hooksPath 2>/dev/null)" ]; then \
		echo "Skipping pre-commit hook install because core.hooksPath is set."; \
	else \
		uv run pre-commit install --hook-type pre-commit --hook-type commit-msg; \
	fi

install: install-local ## Install editable CLI and auto-reinstall detected host plugins

install-local: ## Install editable semantic CLI and auto-reinstall detected host plugins
	./install.sh local

install-repo: ## Install semantic CLI and auto-reinstall detected host plugins pinned to AGENT_PRACTICE_DOCS_REPO_REF
	./install.sh repo

install-cli-local: ## Install editable semantic CLI from this checkout
	./install.sh local --host none

install-cli-repo: ## Install semantic CLI from git repo pinned to AGENT_PRACTICE_DOCS_REPO_REF
	./install.sh repo --host none

install-claude: install-claude-plugin-local ## Alias for local Claude plugin install

install-claude-plugin-local: ## Build and install local Claude plugin
	./install.sh local --skip-cli --host claude

install-claude-plugin-repo: ## Build and install repo-pinned Claude plugin
	./install.sh repo --skip-cli --host claude

install-claude-plugin-client: ## Build and install deployed Claude plugin (published wheel + shared daemon)
	./install.sh client --skip-cli --host claude

install-codex: install-codex-plugin-local ## Alias for local Codex plugin install

install-codex-plugin-local: ## Build and install local Codex plugin
	./install.sh local --skip-cli --host codex

install-codex-plugin-repo: ## Build and install repo-pinned Codex plugin
	./install.sh repo --skip-cli --host codex

install-codex-plugin-client: ## Build and install deployed Codex plugin (published wheel + shared daemon)
	./install.sh client --skip-cli --host codex

build-plugins-local: build-claude-plugin-local build-codex-plugin-local ## Build local host plugin artifacts

build-plugins-repo: build-claude-plugin-repo build-codex-plugin-repo ## Build repo-pinned host plugin artifacts

build-claude-plugin-local: ## Stage dist/claude-local marketplace from this checkout
	uv run python scripts/build_plugin.py --host claude --mode local --target "$$AGENT_PRACTICE_DOCS_DIST_DIR/claude-local"

build-claude-plugin-repo: ## Stage dist/claude-repo marketplace pinned to AGENT_PRACTICE_DOCS_REPO_REF
	uv run python scripts/build_plugin.py --host claude --mode repo --target "$$AGENT_PRACTICE_DOCS_DIST_DIR/claude-repo" --repo-url "$$AGENT_PRACTICE_DOCS_REPO_URL" --repo-ref "$$AGENT_PRACTICE_DOCS_REPO_REF"

build-codex-plugin-local: ## Stage dist/codex-local marketplace from this checkout
	uv run python scripts/build_plugin.py --host codex --mode local --target "$$AGENT_PRACTICE_DOCS_DIST_DIR/codex-local"

build-codex-plugin-repo: ## Stage dist/codex-repo marketplace pinned to AGENT_PRACTICE_DOCS_REPO_REF
	uv run python scripts/build_plugin.py --host codex --mode repo --target "$$AGENT_PRACTICE_DOCS_DIST_DIR/codex-repo" --repo-url "$$AGENT_PRACTICE_DOCS_REPO_URL" --repo-ref "$$AGENT_PRACTICE_DOCS_REPO_REF"

uninstall: uninstall-claude-plugin uninstall-codex-plugin ## Remove installed local/repo agent-practice-docs plugins from both hosts

uninstall-claude-plugin: ## Remove agent-practice-docs Claude plugin and local marketplaces
	claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-local || true
	claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-repo || true
	claude plugin uninstall --scope user agent-practice-docs || true
	claude plugin marketplace remove agent-practice-docs-local || true
	claude plugin marketplace remove agent-practice-docs-repo || true

uninstall-codex-plugin: ## Remove agent-practice-docs Codex plugin and local marketplaces
	codex plugin remove agent-practice-docs@agent-practice-docs-local || true
	codex plugin remove agent-practice-docs@agent-practice-docs-repo || true
	codex plugin marketplace remove agent-practice-docs-local || true
	codex plugin marketplace remove agent-practice-docs-repo || true

remove-venv: ## Remove the project virtual environment
	rm -rf .venv

reset: clean remove-venv setup ## Rebuild the local development environment

upgrade-deps: ## Upgrade lockfile and resync dev + semantic dependencies
	uv lock --upgrade
	uv sync --group all-dev --extra semantic

lint-check: ## Run ruff lint checks
	uv run ruff check .

format: ## Apply ruff lint fixes and formatting
	uv run ruff check --select I --fix .
	uv run ruff check --fix .
	uv run ruff format .

format-check: ## Check import sorting and ruff formatting
	uv run ruff check --select I .
	uv run ruff format --check .

typecheck: ## Run basedpyright
	uv run basedpyright --threads

test: ## Run pytest
	uv run pytest -q

test-single: ## Run one pytest node id: make test-single TEST='tests/...::test_name'
	@if [ -z "$(TEST)" ]; then echo "Missing TEST parameter."; exit 2; fi
	uv run pytest -q "$(TEST)"

test-k: ## Run tests by pytest -k expression: make test-k K='pattern'
	@if [ -z "$(K)" ]; then echo "Missing K parameter."; exit 2; fi
	uv run pytest -q -k "$(K)"

pre-commit-check: ## Run pre-commit on all files; fails if any hook modified a file
	@if ! git diff --quiet || ! git diff --cached --quiet; then \
		echo "pre-commit-check: working tree is dirty; commit or stash first."; \
		echo "It cannot tell hook edits from yours."; \
		exit 2; \
	fi
	uv run pre-commit run --all-files
	@if ! git diff --quiet; then \
		echo; \
		echo "pre-commit-check: hooks modified files. Run 'make format', review, and commit."; \
		git --no-pager diff --stat; \
		exit 1; \
	fi

writing-fallback: ## Rewrite the writing-docs plugin's fallback scan copies from the package source
	uv run python scripts/sync_writing_fallback.py

plugin-check: build-plugins-local build-plugins-repo ## Validate staged Codex and Claude plugin artifacts
	uv run python scripts/validate_plugin_artifacts.py
	@if [ -f /home/local-contributor/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py ]; then \
		uv run python /home/local-contributor/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py .; \
		uv run python /home/local-contributor/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py dist/codex-local/plugins/agent-practice-docs; \
		uv run python /home/local-contributor/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py dist/codex-repo/plugins/agent-practice-docs; \
	else \
		echo "Skipping Codex plugin validator; validator script not found."; \
	fi
	@if command -v claude >/dev/null 2>&1; then \
		claude plugin validate --strict .claude-plugin/plugin.json; \
		claude plugin validate --strict dist/claude-local/plugins/agent-practice-docs; \
		claude plugin validate --strict dist/claude-repo/plugins/agent-practice-docs; \
		claude plugin validate --strict dist/claude-local; \
		claude plugin validate --strict dist/claude-repo; \
	else \
		echo "Skipping Claude plugin validation; claude CLI not found."; \
	fi

mcp-startup-smoke: mcp-startup-smoke-codex-local mcp-startup-smoke-claude-local ## Smoke-test generated local MCP startup

mcp-startup-smoke-codex-local: build-codex-plugin-local ## Smoke-test generated local Codex MCP startup
	uv run python scripts/mcp_startup_smoke.py \
		--manifest dist/codex-local/plugins/agent-practice-docs/.codex-plugin/plugin.json \
		--fixture-repo \
		--disable-semantic \
		--timeout-sec 30

mcp-startup-smoke-claude-local: build-claude-plugin-local ## Smoke-test generated local Claude MCP startup
	uv run python scripts/mcp_startup_smoke.py \
		--manifest dist/claude-local/plugins/agent-practice-docs/.claude-plugin/plugin.json \
		--fixture-repo \
		--disable-semantic \
		--timeout-sec 30

mcp-startup-smoke-repo: mcp-startup-smoke-codex-repo mcp-startup-smoke-claude-repo ## Smoke-test generated repo-pinned MCP startup

mcp-startup-smoke-codex-repo: repo-ref-check build-codex-plugin-repo ## Smoke-test generated repo-pinned Codex MCP startup
	uv run python scripts/mcp_startup_smoke.py \
		--manifest dist/codex-repo/plugins/agent-practice-docs/.codex-plugin/plugin.json \
		--fixture-repo \
		--disable-semantic \
		--timeout-sec 30

mcp-startup-smoke-claude-repo: repo-ref-check build-claude-plugin-repo ## Smoke-test generated repo-pinned Claude MCP startup
	uv run python scripts/mcp_startup_smoke.py \
		--manifest dist/claude-repo/plugins/agent-practice-docs/.claude-plugin/plugin.json \
		--fixture-repo \
		--disable-semantic \
		--timeout-sec 30

mcp-dogfood: mcp-dogfood-codex-local mcp-dogfood-claude-local ## Smoke-test generated local MCP manifests against this repo

mcp-dogfood-codex-local: build-codex-plugin-local ## Dogfood generated local Codex MCP against this repo
	uv run python scripts/mcp_startup_smoke.py \
		--manifest dist/codex-local/plugins/agent-practice-docs/.codex-plugin/plugin.json \
		--cwd "$(CURDIR)" \
		--call-find-docs \
		--find-query "repo-wide doc discovery" \
		--expect-path docs/architecture/discovery-indexing.md \
		--expect-backend hybrid

mcp-dogfood-claude-local: build-claude-plugin-local ## Dogfood generated local Claude MCP against this repo
	uv run python scripts/mcp_startup_smoke.py \
		--manifest dist/claude-local/plugins/agent-practice-docs/.claude-plugin/plugin.json \
		--cwd "$(CURDIR)" \
		--call-find-docs \
		--find-query "repo-wide doc discovery" \
		--expect-path docs/architecture/discovery-indexing.md \
		--expect-backend hybrid

build: ## Build Python distribution packages
	rm -f dist/*.tar.gz dist/*.whl
	uv build

repo-ref-check: ## Validate AGENT_PRACTICE_DOCS_REPO_REF exists without installing packages or plugins
	./install.sh repo --host none --skip-cli

release-source-check: ## Verify release-critical files are tracked and archives match VERSION
	git ls-files --error-unmatch \
		skills/doc-migrator/SKILL.md \
		skills/doc-migrator/agents/openai.yaml \
		tests/project/scripts/test_mcp_startup_smoke.py >/dev/null
	@for archive in dist/*.tar.gz dist/*.whl; do \
		[ -f "$$archive" ] || continue; \
		case "$$archive" in \
			dist/$(ARCHIVE_NAME).tar.gz|dist/$(ARCHIVE_NAME)-py3-none-any.whl) ;; \
			*) echo "Unexpected release archive for $(DISTRIBUTION) $(VERSION): $$archive"; exit 1 ;; \
		esac; \
	done

semantic-smoke: ## Run hybrid smoke when semantic embeddings are available
	@uv run python -c "import agent_practice_docs.semantic.embedding.embed as m; raise SystemExit(0 if m.is_available(load=True) else 77)"; status=$$?; \
	if [ $$status -eq 0 ]; then \
		AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC=1 uv run pytest -q \
			tests/semantic/embedding/test_embed_model_loading.py::test_required_semantic_available_when_requested \
			tests/index/indexer/test_hybrid_incremental.py::test_required_semantic_build_uses_hybrid_when_requested; \
	elif [ $$status -eq 77 ]; then \
		echo "Skipping semantic smoke: semantic embeddings unavailable in this environment."; \
	else \
		exit $$status; \
	fi

release-check: ci repo-ref-check mcp-startup-smoke-repo release-source-check ## Run CI plus release source and repo-pinned runtime gates

ci: pre-commit-check test plugin-check mcp-startup-smoke semantic-smoke build ## Run local CI gates

ci-slow: pre-commit-check ci ## Run pre-commit plus local CI gates

clean: ## Remove build, plugin, coverage, and cache artifacts
	rm -rf dist build htmlcov .coverage .coverage.* coverage.xml .agent-practice-docs
	find . -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name ".pytest_cache" -prune -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name "*.egg-info" -prune -exec rm -rf {} + 2>/dev/null || true
	rm -f $(LOG)

endif
