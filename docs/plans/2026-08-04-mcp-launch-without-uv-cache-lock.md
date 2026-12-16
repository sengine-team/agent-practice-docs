---
Status: active
Owner: agent-practice-docs deployment
Created: 2026-08-04
Last verified: 2026-12-15
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: N/A
Disposition: Active execution plan; remaining host and fleet acceptance must be verified.
---

# Launch Client and Local MCP From Installed Entry Points

This plan records the original change and acceptance work. Local builds now start a wheel installed into a hash-named runtime outside the checkout. See the [current launch contract](../user-manual.md#how-the-plugins-start-the-mcp-server).

The launch commands and package names below describe the earlier release. Use the [current installation guide](../user-manual.md#install) for Agent Practice Docs.

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** how-to
- **Read when:** implementing the uv-cache-lock spec, changing how `_mcp_config` builds
  manifest commands, or touching the completion gate's plugin-manifest translation
- **Search terms:** mcp launch, uv cache lock, uvx, tool bin dir, build_plugin,
  validate_plugin_artifacts, completion gate, entry point, uv tool dir
- **Relates to:** [Launch the MCP Server Without Holding the Shared uv Cache Lock](../specs/2026-08-03-mcp-launch-without-uv-cache-lock.md)
- **Evidence:** `scripts/build_plugin.py` (`_mcp_config`, lines 218-287);
  `scripts/validate_plugin_artifacts.py` (`_validate_mcp_server`, line 221);
  `scripts/completion_gate.py` (`_agent_practice_docs_cli_command`, line 78); `install.sh`
  (`install_cli` line 167, `build_plugin` line 221); `Makefile` (lines 88-98, 164, 215-233)

## Goal

Client-mode and local-mode plugin manifests name an installed console script instead of a
uv executable, so no uv process stays alive for the life of the MCP server and the shared
uv cache stays prunable. Repo mode and bridge mode are unchanged.

## Architecture

`scripts/build_plugin.py` `_mcp_config` produces the `mcpServers.agent-practice-docs` block for four
modes. Today three of the four name `uv` or `uvx`. This plan changes two of them to
`{"command": "<abs>/agentic-docs-mcp", "args": []}` and leaves repo and bridge alone.

Three consumers read that block:

- `scripts/validate_plugin_artifacts.py` gates `make plugin-check` / `ci` / `release-check`
  and currently hard-rejects any command that is not `uv` or `uvx`.
- `scripts/completion_gate.py` translates the MCP entry point into a `agent-practice-docs` CLI command
  for the Stop hook, and currently returns `None` for any other shape.
- `scripts/mcp_startup_smoke.py` already accepts any command and empty args; no change.

**Task ordering follows from that.** Both consumers are taught the new shape *first*, as
purely additive changes that leave every current test passing, and only then does the
builder start emitting it. The reverse order is not viable: `tests/test_install_packaging.py`
`test_repo_owned_plugin_artifact_validator_passes` (line 1082) runs `make
build-plugins-local` and then the validator with `check=True`, so a builder-first commit
fails its own test run.

## Tech Stack

- **Language / runtime:** Python 3.13, POSIX sh (`install.sh`), GNU make
- **Key libraries:** stdlib only in `completion_gate.py` (hook constraint); `argparse`,
  `subprocess`, `pathlib` in `build_plugin.py`
- **Test harness:** pytest
- **Other tooling:** ruff, basedpyright, `agent-practice-docs check --strict`, uv 0.11.32

## Global Constraints

- **C1 — Repo mode and bridge mode are byte-identical after this change.** Their existing
  assertions (`SEMANTIC_MCP_ARGS`, `_validate_repo_uvx_args`, the bridge `"uvx" not in blob`
  check at `tests/test_install_packaging.py:926`) must pass unmodified. Do not touch the
  checked-in root manifests `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json`.
- **C2 — The client-mode `env` block is unchanged:** five `AGENTIC_DOCS_EMBED_*` keys plus
  `AGENTIC_DOCS_SEMANTIC_MODE`, six in all. It is what puts the client in connect-only mode
  against the shared daemon.
- **C3 — A manifest naming a missing entry point is a build failure, not a runtime
  mystery.** Verification happens at build time and names the missing path.
- **C4 — No `basedpyright` / `ruff` suppressions.** `completion_gate.py` stays stdlib-only.
- **C5 — Scoped commits.** One commit per task with an explicit pathspec, never
  `git add -A`.
- **C6 — Every task leaves the full test suite green.** No task may depend on a later task
  to restore a passing gate.

## Decisions

D1-D3 implement the spec. D4-D9 correct it; each is recorded back into the spec in Task 7.

- **D1 — `--tool-bin-dir` ships as the spec specifies, mirroring `--wheel-dir`.** A
  `--tool-bin-dir` flag with a `AGENTIC_DOCS_TOOL_BIN_DIR` environment override, threaded
  through the same call chain as `wheel_dir`.
- **D2 — The builder also resolves the directory itself when the flag is absent.** The
  manifest is always built in the container that will run it, so `uv tool dir --bin`
  answers the question locally. This matters for shipping order, not for design: shared-devtools
  builds agentic-docs from a commit-pinned source cache (`AGENTIC_DOCS_COMMIT` in
  `shell/agentic-docs/agentic-docs-pins.sh:5`), so an agentic-docs release must land *and* the pin must
  bump before `setup-plugins.sh` can pass a new flag. With a working default, the two repos
  do not have to ship in the same change.
- **D3 — The spec's install-before-manifest ordering already holds on the fleet, with no
  shared-devtools edit.** `setup-plugins.sh:287-290` runs `shell/agentic-docs/install-agentic-docs.sh`,
  whose line 60 is `uv tool install --python "$AGENTIC_DOCS_PYTHON" --force --find-links
  "$AGENTIC_DOCS_WHEEL_DIR" "agentic-docs-mcp==${AGENTIC_DOCS_VERSION}"` with SHA-256 wheel
  verification, and only then `setup-plugins.sh:296` runs `./install.sh client --host both
  --skip-cli`. Install precedes manifest build today. Adding a second `uv tool install` in
  `setup-plugins.sh` would duplicate it and bypass that hash check.
- **D4 — There is no `git` mode.** `--mode` accepts `local`, `repo`, `client`, `bridge`.
  The spec's "repo / git mode" is one mode, `repo`, whose `--from` happens to be a git URL.
- **D5 — `/opt/agentic-docs/bin` is the host-bridge Docker image, not a client devcontainer.**
  It comes from `shared-devtools/shell/agentic-docs/install-host-client-image.sh:304-306`, which
  sets `UV_TOOL_BIN_DIR=/opt/agentic-docs/bin` in a Dockerfile. In a client devcontainer the
  tool bin dir is `~/.local/bin`. Never hardcode either — resolve it.
- **D6 — Local mode does not need a build-time `uv sync --extra semantic`.**
  `pyproject.toml:73-79` defines a `semantic` dependency group included in `dev`, which is
  uv's default group, so any `uv run` or `uv sync` already installs torch and populates
  `.venv/bin/agentic-docs-mcp`. The launch-time `--extra semantic` this change removes was
  redundant with the dev group, not load-bearing. Adding a `sync-semantic` make target
  would also nest a venv-mutating `uv sync` inside a running pytest, via
  `test_repo_owned_plugin_artifact_validator_passes` → `make build-plugins-local`.
- **D7 — The `--python` pin on `install.sh`'s client install is inert on the fleet.**
  `setup-plugins.sh:296` passes `--skip-cli`, so `install_cli` (`install.sh:167`) never runs
  there; the fleet pin comes from `install-agentic-docs.sh:60`. Add the pin anyway for a
  standalone `./install.sh client`, but do not claim it satisfies the spec's
  interpreter-pin goal on the fleet.
- **D8 — On the fleet, shared-devtools' install wins; `install.sh`'s loses.** This is now
  load-bearing: the manifest points at exactly the installed tool, so
  `install.sh:185`'s unversioned `--force --reinstall` would silently replace the
  SHA-256-verified `agentic-docs-mcp==$AGENTIC_DOCS_VERSION` that the manifest then launches.
  `--skip-cli` is what keeps that from happening, and it must be documented as required in
  fleet containers rather than left as a convention.
- **D9 — Client and bridge artifacts stay outside `validate_plugin_artifacts.py`'s mode
  loop** (lines 35-37). Validating a client build requires a real installed entry point in
  the build environment, which CI cannot assume. Recorded as follow-up, not built here.

---

## Task 1 — Validator accepts the installed-entry-point shape

Additive: nothing emits the new shape yet, so the full suite must stay green.

**Files:**
- modified: `scripts/validate_plugin_artifacts.py`
- referenced: `tests/test_install_packaging.py::test_repo_owned_plugin_artifact_validator_passes`
  (line 1082)

**Interfaces:**
- in: staged `dist/{claude,codex}-{local,repo}` manifests, either shape
- out: a validator that accepts uvx, uv, and the entry-point shape

**Steps:**
- [x] Thread `mode` into the manifest validators. `_validate_mcp_server` (line 221) and
      `_validate_manifest` (line 137) currently receive no mode; `mode` exists only in
      `_validate_staged_marketplace` (line 68). Add a `mode: str | None` parameter and
      update all four `_validate_manifest` call sites (lines 54, 60, 81, 90). The two
      root-source calls (54, 60) pass `None`.
- [x] In `_validate_mcp_server`, replace the `command in {"uv","uvx"}` check (line 223)
      with a three-way dispatch: `uv` → `_validate_local_uv_args` (kept for now), `uvx` →
      `_validate_repo_uvx_args` (unchanged), otherwise → a new
      `_validate_entry_point_command`.
- [x] `_validate_entry_point_command` asserts: the command is an absolute path; its
      basename is `agentic-docs-mcp`; `args == []`. When `mode == "local"`, additionally assert
      the path is under `ROOT` (line 10) — this replaces what `_validate_local_uv_args`
      protected once `--project` and `--extra semantic` stop appearing in the manifest.
- [x] Move the `arg_strings[-1:] == ["agentic-docs-mcp"]` check (line 229) into the uv and uvx
      branches only. `[][-1:]` is `[]`, so at line 229 it fails unconditionally on the new
      shape.
- [x] Keep the `startup_timeout_sec` / `tool_timeout_sec` assertions for every shape.
- [x] Add a comment at the mode loop (lines 35-37) recording D9: client and bridge
      artifacts are not validated here because a client build needs a real installed entry
      point.
- [x] Verify: `uv run pytest` green, `make plugin-check` green — both still exercising the
      old uv/uvx shapes only.

---

## Task 2 — Completion gate translates an installed entry point to the CLI

Additive, and independent of Task 1. Can run concurrently with it.

**Files:**
- modified: `scripts/completion_gate.py`, `tests/test_completion_gate.py`

**Interfaces:**
- in: a plugin manifest in either the uv/uvx shape or the new entry-point shape
- out: a `agent-practice-docs` CLI argv, never `None`, for all four modes

**Steps:**
- [x] Extend `_agent_practice_docs_cli_command` (line 78): when `command` is an absolute path whose
      basename is `agentic-docs-mcp` and `args == []`, return
      `[str(Path(command).with_name(_CLI_COMMAND))]`. Both install shapes place `agent-practice-docs`
      as a sibling: `/home/local-contributor/.local/bin/agent-practice-docs` (symlink into the tool env) and
      `/workspaces/agentic-docs-mcp/.venv/bin/agentic-docs` (regular file). Confirm both before
      relying on it.
- [x] Keep the existing `uv`/`uvx` branch intact so repo mode, bridge mode, and any cached
      older manifest still translate.
- [x] Keep the module stdlib-only (C4); `pathlib` is already imported.
- [x] Add a regression test for the client shape (absolute tool-bin path) and one for the
      local shape (`.venv/bin`), each asserting the derived argv is the sibling `agent-practice-docs`.
      Keep `test_agent_practice_docs_command_uses_local_plugin_mcp_project` (line 279) and
      `test_agent_practice_docs_command_uses_repo_plugin_uvx_from` (line 314) as coverage of the
      legacy shapes; rename the local one if its name now misleads.
- [x] Record the correct rationale in the test module. Without this branch,
      `agent_practice_docs_command_from_plugin` returns `None` and `_agent_practice_docs_commands` (line 181)
      falls back to a bare `agent-practice-docs` on `PATH`. In a fleet client container that binary
      *does* exist — `install-agentic-docs.sh` installs it beside `agentic-docs-mcp` — so the
      failure there is a silently wrong version, not a crash. The
      `FileNotFoundError → (127, "") → json.loads("{}") → gate stops gating` path
      (lines 190-206, 149) applies to environments without it. State both; do not overclaim
      the crash.

---

## Task 3 — Builder emits installed entry points for client and local mode

**Files:**
- modified: `scripts/build_plugin.py`, `tests/test_plugin_packaging.py`,
  `tests/test_install_packaging.py` (local-mode assertions only — see the ownership table)
- referenced: `install.sh`, `Makefile`

**Interfaces:**
- in: `--mode client|local`, optional `--tool-bin-dir` / `--local-bin-dir`
- out: an `mcpServers.agent-practice-docs` block whose `command` is an absolute path and whose `args`
  is `[]`, for client and local mode only

**Steps:**
- [x] Add `--tool-bin-dir` (default `os.environ.get("AGENTIC_DOCS_TOOL_BIN_DIR")`) and
      `--local-bin-dir` (default `os.environ.get("AGENTIC_DOCS_LOCAL_BIN_DIR")`) to `main`'s
      parser, mirroring the `--wheel-dir` shape at lines 60-64. (D1)
- [x] Thread both through `main` (line 52) → `build_plugin` (line 90) → `_mcp_config`
      (line 218). There is no `_build` function; the spec's name for this chain is wrong.
- [x] Add `_resolve_tool_bin_dir(explicit)`: return `explicit` when set; else run
      `uv tool dir --bin` and return its stripped stdout. Raise `ValueError` naming
      `uv tool dir --bin` when uv is absent or the command fails. (D2)
- [x] Add `_resolve_local_bin_dir(explicit, local_source)`: return `explicit` when set;
      else `UV_PROJECT_ENVIRONMENT` resolved against `local_source` when set (uv resolves a
      relative value against the workspace root, and this project declares no
      `[tool.uv.workspace]`, so workspace root is `local_source`); else
      `local_source / ".venv"`. Append `bin`.
- [x] Add `_verify_entry_point(bin_dir)`: `<bin_dir>/agentic-docs-mcp` must be an existing file
      (`Path.is_file()` follows the symlink in the tool-env shape). Otherwise raise
      `ValueError` naming the exact missing path and the install command that creates it.
      (C3)
- [x] Client branch (lines 238-264): replace the `uvx` command and args with
      `command = str(entry_point)`, `args = []`. Keep the `env` dict byte-identical (C2).
- [x] Local branch (lines 228-237): replace `uv run --project … --extra semantic` with
      `command = str(entry_point)`, `args = []`.
- [x] Leave the `repo` and `bridge` branches untouched (C1).
- [x] Update the `UVX_PYTHON` comment (lines 40-44): it now describes repo mode's uvx
      launch and the client-mode `uv tool install`, not a client-mode uvx launch. While
      there, fix the pre-existing error on line 43 — `AGENTIC_DOCS_PYTHON` is defined in
      `shell/agentic-docs/agentic-docs-pins.sh:9`, not in `install-agentic-docs.sh`. Rewrite the
      client-branch comment (lines 239-246) to explain the installed-entry-point shape and
      why no uv process may outlive the launch.
- [x] **Client-mode test must not depend on the ambient machine.** `tests/test_plugin_packaging.py:116`
      is the only client-mode build. It must pass an explicit `tool_bin_dir` pointing at a
      tmp dir and **create a real `agentic-docs-mcp` file there**, or C3's verification will
      fail in CI (`.github/workflows/ci.yml` runs `uv sync` and never
      `uv tool install agentic-docs-mcp`).
- [x] Rewrite `test_client_mode_plugin_uses_find_links_base_wheel` (line 116) for the new
      shape: command is `<tmp bin>/agentic-docs-mcp`, `args == []`, six env keys unchanged.
      Rename it to match what it now asserts.
- [x] Add a test that the builder raises when the entry point is missing, naming the path.
- [x] Add a test that neither the client nor the local manifest names `uv` or `uvx` as its
      command (spec Testing step 2).
- [x] Leave the repo-mode tests at `tests/test_plugin_packaging.py:44-71` and `:96-109`
      untouched; confirm they pass (C1).
- [x] Update `tests/test_install_packaging.py::test_build_plugin_generates_codex_local_marketplace`
      (defined line 775; assertions 818-831) to the new shape. Leave the repo test
      (line 834) and both bridge tests (lines 483 and 888) untouched.
- [x] Verify: `uv run pytest`, `make plugin-check`, `make mcp-startup-smoke`,
      `make mcp-dogfood` all green.

### Ownership of `tests/test_install_packaging.py`

| Test | Line | Mode | Owner |
|---|---|---|---|
| `test_build_plugin_generates_codex_local_marketplace` | 775 | local | Task 3 |
| `test_repo_owned_plugin_artifact_validator_passes` | 1082 | local + repo | Task 1 |
| `test_build_plugin_generates_claude_repo_pinned_marketplace` | 834 | repo | untouched (C1) |
| `test_build_plugin_generates_host_bridge_marketplace` | 888 | bridge | untouched (C1) |
| `test_install_script_bridge_really_invokes_host_clis_…` | 483 | bridge | untouched (C1) |

Local-mode builders elsewhere in that file (lines 401, 422, 587, 611, 632, 653, 1108, 1136,
1161) and in `tests/test_plugin_packaging.py` (155, 194, 286, 309) all invoke a real build
and so gain a dependency on `.venv/bin/agentic-docs-mcp`. That file exists after any `uv run`
because of the `semantic` dev group (D6), so none of them need edits — but if any fails,
the cause is C3's verification, not the shape change.

---

## Task 4 — `install.sh` pins the interpreter and documents the new controls

**Files:**
- modified: `install.sh`

**Interfaces:**
- in: `./install.sh {local,client}`
- out: a pinned standalone client install, and usage text covering the new behavior

**Steps:**
- [x] Define `AGENTIC_DOCS_PYTHON="${AGENTIC_DOCS_PYTHON:-3.13}"` beside the other defaults near
      line 57, and add `--python "$AGENTIC_DOCS_PYTHON"` to the client `uv tool install` at
      line 185. (D7)
- [x] Bind the pin to the builder's: add a test asserting `install.sh`'s default
      `AGENTIC_DOCS_PYTHON` equals `build_plugin.UVX_PYTHON`, so the two do not drift. The repo
      already has precedent for asserting on script text
      (`tests/test_install_packaging.py:23-83` asserts Makefile substrings).
- [x] Extend `build_plugin()` (line 221) to forward `--tool-bin-dir` / `--local-bin-dir`
      only when the corresponding environment variable is set, so the default path stays
      auto-resolution. (D2)
- [x] Document in `usage()` (Environment block, lines 37-44) the new `AGENTIC_DOCS_TOOL_BIN_DIR`,
      `AGENTIC_DOCS_LOCAL_BIN_DIR`, and `AGENTIC_DOCS_PYTHON` overrides, alongside the existing
      `AGENTIC_DOCS_WHEEL_DIR` and `AGENTIC_DOCS_BIN_DIR`.
- [x] Update the `--skip-cli` help text (line 27) and the client `install_cli` comment
      (lines 183-185) to record D8: in a fleet container `--skip-cli` is required, because
      shared-devtools' hash-verified pinned install is the one the manifest now launches,
      and an unversioned `--force --reinstall` here would replace it.
- [x] Note that `make install-claude-plugin-client` / `install-codex-plugin-client`
      (`Makefile:70-71`, `:81-82`) now fail loudly on a machine with no installed
      `agentic-docs-mcp`. That is C3 working as intended; make the failure message say so.
- [x] Do not add a `sync-semantic` make target (D6). The Makefile is unchanged by this task.

---

## Task 5 — Verify the gate and report honestly

**Files:**
- referenced: everything above

**Steps:**
- [x] `uv run pytest` — full suite.
- [x] `uv run ruff check .` and `uv run ruff format --check .`
- [x] `uv run basedpyright`.
- [x] `make plugin-check`.
- [x] `make mcp-startup-smoke` and `make mcp-dogfood`. The second proves the local entry
      point starts and reports the `hybrid` backend.
- [x] Build a client manifest with an explicit `--tool-bin-dir` and confirm it names no uv
      command and keeps all six env keys.
- [ ] Spec Testing step 5 (exclusive lock on the uv cache lock file), step 6 (host cleanup
      worker exits 0), step 7 (server restarts after a prune) are host-side. Attempt what is
      reachable from this container and **state plainly which ones could not run and why**
      rather than reporting them as passed.

**Why this plan stays `active` (verified 2026-08-26).** Tasks 1, 2, 3, 4, 6 and 7 shipped, and
so did every in-repo gate in Task 5. Three host verifications remain, and none of them can run
inside a container:

1. Spec Testing step 5 — hold an exclusive lock on the uv cache lock file while the MCP server
   runs.
2. Spec Testing step 6 — the host cleanup worker exits 0.
3. Spec Testing step 7 — the server restarts after a real `uv cache prune`.

They are tracked in
[the host and shared-devtools work doc](../process/2026-08-26-host-and-shared-devtools-work.md).

### Host verification on 2026-10-16

The plan remains active because the cleanup-worker check is unresolved. The
[spec update](../specs/2026-08-03-mcp-launch-without-uv-cache-lock.md#host-verification-on-2026-10-16)
records current evidence alongside the historical container results above.

The exclusive cache-lock probe passed while the same installed MCP session answered a
status request. The [overlap receipt](../research/data/2026-10-16-cache-lock-connected-mcp.json)
records successful status requests before, during, and after the lock.

Earlier, a real prune exited 0. A successful fresh MCP process launch through the installed
Claude plugin manifest followed. The long fixture returned the expected hybrid result without
degradation. These results close Testing steps 5 and 7 for that host launch path. They do not
prove all fleet consumers.

Testing step 6 remains open: no cleanup service was installed, and the maintained old unit
names a missing script. A direct prune is not a successful run of that absent worker. Current
SeriesEngine and status-tray launch behavior still needs verification. The
[host receipt](../research/data/2026-10-16-host-cache-prune-mcp-restart.json) records the
prune and restart evidence; [roadmap Task 2](2026-10-16-roadmap-completion.md) tracks the
remaining consumer checks. No unfinished checklist item is marked complete here.

---

## Task 6 — Documentation reflects the new launch shape

**Files:**
- modified: `README.md`, `docs/architecture/completion-gate.md`,
  `docs/context/current-state.md`

**Steps:**
- [x] `README.md:77-79` claims local entries run `uv run --project <checkout> --extra
      semantic agentic-docs-mcp` "so Codex and Claude execute the checkout source directly
      instead of reusing an older cached wheel". Rewrite: local entries name
      `<checkout>/.venv/bin/agentic-docs-mcp`; the checkout is still what executes because
      `.venv` holds an editable install of it; the semantic stack comes from the `semantic`
      dev dependency group, not from a launch-time extra (D6). Do not write "the build step
      guarantees the extra" — that was the plan's own error.
- [x] `docs/architecture/completion-gate.md:39-42`: rewrite the translation sentence to
      cover the entry-point shape alongside the uvx shape.
- [x] `docs/context/current-state.md`: record that client and local MCP launches no longer
      hold the shared uv cache lock; that the agentic-docs-maintainer server in the same container
      still launches through `uv run`, so the cache is not prunable until that side changes;
      and that existing fleet containers keep the old `uvx` manifest until `AGENTIC_DOCS_COMMIT`
      in `shared-devtools/shell/agentic-docs/agentic-docs-pins.sh:5` is bumped and `setup-plugins.sh`
      reruns.
- [x] Leave `docs/context/intent-map.md:193-199` alone: that entry is `retired` and records
      history.

---

## Task 7 — Record decisions back into the spec

**Files:**
- modified: `docs/specs/2026-08-03-mcp-launch-without-uv-cache-lock.md`,
  `docs/context/intent-map.md`

**Steps:**
- [x] Correct the factual errors: there is no `git` mode (D4); the env block is five
      `AGENTIC_DOCS_EMBED_*` plus `AGENTIC_DOCS_SEMANTIC_MODE`; the call chain is `main` →
      `build_plugin` → `_mcp_config`, not `_build`; `/opt/agentic-docs/bin` is the host-bridge
      image, not a client devcontainer (D5); `install.sh`'s foreign-binary warning is
      bridge-mode-only (`install.sh:280`, `:295-299`, gated at `:493`) and concerns the
      `agentic-docs` CLI, not `agentic-docs-mcp`.
- [x] Rewrite "Name the install trigger": the ordering it requires already holds on the
      fleet with no shared-devtools edit (D3), and the builder resolves the directory when
      the flag is absent so the two repos need not ship together (D2).
- [x] Correct the local-mode section: the `--extra semantic` it worried about losing is
      supplied by the `semantic` dev dependency group (D6).
- [x] Add the missed consumers to Testing: `validate_plugin_artifacts.py`,
      `completion_gate.py`, and the `make` targets.
- [x] Add Adversarial Review entries for what the spec omitted: local-mode dependency
      staleness (`uv run --project` re-synced on every launch; an entry point does not);
      `make remove-venv` (`Makefile:115-116`) now leaves an installed local plugin dead
      until a resync, where `uv run --project` used to recreate the venv; the collision in
      D8; and the missing client/bridge validator coverage in D9.
- [x] Set `Status: accepted` in both frontmatter and Agent Index, and fill in Resolution
      with the session and a pointer to this plan.
- [x] Link this plan from `docs/context/intent-map.md` so it is not an orphan, then
      `agent-practice-docs reindex` and `agent-practice-docs check --strict`.

## Complexity budget

This budget covers the December 15 documentation update. The original plan and
its implementation results remain above.

| Item | Budget | Planned | Over by | Reason |
| --- | --- | --- | --- | --- |
| New modules or packages | 0 | 0 | 0 | Documentation only |
| New external services or daemons | 0 | 0 | 0 | Documentation only |
| New protocols or wire formats | 0 | 0 | 0 | Documentation only |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | Documentation only |
| New lines, estimated | 0 | 0 | 0 | No code changes |

## Library search

Not needed: this documentation update only records current source behavior.
