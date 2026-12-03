# Compatibility shim. The justfile holds every build, test, install and release command;
# run `just --list` to see them. Each old make target forwards to `just <same name>`, except:
#   make install                -> just install-local
#   make ci                     -> just ci-core   (what make ci always ran; `just ci` is the full gate)
#   make test-single TEST=x     -> just test "x"
#   make test-k K=x             -> just test -k "x"
#   make / make help            -> just --list
# AI=1 still runs the goals quietly into .ci-ai.log and prints only the result.

JUST := $(shell command -v just 2>/dev/null)
ifeq ($(JUST),)
$(error just is not installed. The justfile now holds this repo's commands; install just from https://just.systems and run `just --list`)
endif

AI ?=
LOG := .ci-ai.log

# Settings passed as `make <target> NAME=value` reach just through the environment: make
# exports command-line variables on its own. Do not add `export NAME` here; for an unset name
# it would export an empty value, which just's env() takes as set and uses instead of its default.

ifdef AI
_goals := $(or $(MAKECMDGOALS),ci)
.PHONY: $(_goals)
$(_goals):
	@rm -f $(LOG)
	@$(MAKE) --no-print-directory AI= $@ > $(LOG) 2>&1 \
		&& echo "$@ passed (log: $(LOG))" \
		|| (echo "$@ failed:"; tail -80 $(LOG); echo "(full log: $(LOG))"; exit 1)

else

FORWARDED := setup install-local install-repo install-cli-local install-cli-repo \
	install-claude install-claude-plugin-local install-claude-plugin-repo install-claude-plugin-client \
	install-codex install-codex-plugin-local install-codex-plugin-repo install-codex-plugin-client \
	build-plugins-local build-plugins-repo build-claude-plugin-local build-claude-plugin-repo \
	build-codex-plugin-local build-codex-plugin-repo uninstall uninstall-claude-plugin \
	uninstall-codex-plugin remove-venv reset upgrade-deps lint-check format format-check typecheck \
	test pre-commit-check writing-fallback plugin-check \
	mcp-startup-smoke mcp-startup-smoke-codex-local mcp-startup-smoke-claude-local \
	mcp-startup-smoke-repo mcp-startup-smoke-codex-repo mcp-startup-smoke-claude-repo \
	mcp-dogfood mcp-dogfood-codex-local mcp-dogfood-claude-local \
	build repo-ref-check release-source-check semantic-smoke release-check ci-slow clean

.PHONY: help install ci test-single test-k $(FORWARDED)
.DEFAULT_GOAL := help

help:
	@$(JUST) --list

install:
	$(JUST) install-local

ci:
	$(JUST) ci-core

test-single:
	@if [ -z "$(TEST)" ]; then echo "Missing TEST parameter."; exit 2; fi
	$(JUST) test "$(TEST)"

test-k:
	@if [ -z "$(K)" ]; then echo "Missing K parameter."; exit 2; fi
	$(JUST) test -k "$(K)"

$(FORWARDED):
	$(JUST) $@

endif
