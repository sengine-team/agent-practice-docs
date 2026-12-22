---
Status: implemented
Owner: agent-practice-docs
Created: 2026-12-01
Last verified: 2026-12-21
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/retrieval-semantic.md
Disposition: Splits the embedding daemon module, then implements the machine semantic settings spec in this repository; the workstation rollout is a later plan.
---

# Machine Semantic Settings

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking. Python tasks also follow the `writing-python` skill and
> [the Python conventions](../../.python-conventions.md).

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** I1
- **Last verified:** 2026-12-21
- **Audience:** how-to
- **Read when:** splitting embed_daemon.py, implementing the machine settings file, the machine
  socket, `config show`, or the shared-mode fallback rules
- **Search terms:** semantic_settings, SemanticSettings, load_semantic_settings, config show,
  machine socket, endpoint, start, unload_after, settings_report, AGENT_PRACTICE_DOCS_CONFIG,
  embed_daemon_files, embed_daemon_control, embed_client, daemon split
- **Relates to:** [machine semantic settings spec](../specs/2026-12-01-machine-semantic-settings.md)
- **Evidence:** `src/agent_practice_docs/semantic/embedding/embed.py`, `src/agent_practice_docs/semantic/daemon.py`,
  `src/agent_practice_docs/semantic/daemon_client/client.py`, `src/agent_practice_docs/semantic/provider.py`,
  `src/agent_practice_docs/interfaces/cli/__init__.py`, `src/agent_practice_docs/interfaces/mcp/__init__.py`, `tests/conftest.py`,
  `tests/semantic/test_embed_daemon_machine_settings.py`, `tests/semantic/embedding/server/test_embed_daemon_multiprocess.py`

## Goal

First split `embed_daemon.py`, which holds both the daemon and its clients in 2,505 lines, into
a server module and the client-side modules, with no behavior change. Then ship a machine
settings file that every client reads, one daemon socket per machine, and a `config show`
command, so all clients on a machine share one loaded model unless the file says otherwise.
Rolling it out on a workstation, and the remote endpoint, are out of scope.

## Architecture

### The module split (Tasks 1–3)

The owner asked on 2026-12-01 to do this refactor now rather than as a follow-up. Sizes
measured with `ast` on 2026-12-01: server code 822 lines, shared on-disk code 286, request
sending 272, find/start/stop/status control 774, module-level constants 78.

| Module | Owns | Status |
|---|---|---|
| `embed_daemon.py` | The daemon process: `serve`, `main`, request handling, model loader, idle unload, heartbeat, writing status and semantic-error files, peer checks. `python -m agent_practice_docs.embed_daemon serve` stays. | existing, shrinks to the server |
| `embed_daemon_files.py` | Names and files both sides share: default configuration, socket naming (`socket_path`, socket directory, socket identity, install identity, device policy), production identity and command, metadata read and write, status and semantic-error file paths and readers, runtime directory and private lock, stale socket removal. | new |
| `embed_client.py` | Sending requests: frames, size-scaled deadlines, busy retry, document batching, `_request_once`. | existing, grows |
| `embed_daemon_control.py` | Finding, starting and controlling a daemon from a client: `ensure_daemon`, connect-only, the daemon-bound `request` and `request_document_embeddings` with their transport, `ensure_ready`, `probe_embedding`, `daemon_status`, `loader_status`, `stop_daemon`, `kill_daemon`, `reap_recorded_daemon_if_any`, PID and wait helpers. | new |

Deletion test, as the refactor skill asks:

- **`embed_daemon_files`:** deleting it would copy the metadata, status-file and socket-naming
  rules into both the server and the control module, where they could drift. It earns its place.
- **`embed_daemon_control`:** deleting it would put client lifecycle code back beside the server,
  which is the coupling this split removes. CLI, MCP server and `embed` all call it. It earns
  its place.

Permitted edges after the split, as consumer → contract:

- `embed_daemon` (server) → `embed_daemon_files`, `embed_provider`, `search_budget`. Never
  `embed_daemon_control` or `embed_client`.
- `embed_daemon_control` → `embed_daemon_files`, `embed_client`, `embed_provider`, `search_budget`.
- `embed_client` → `embed_daemon_files` only for metadata reads, `search_budget`.
- `embed`, `cli`, `server`, `scripts/benchmarks/*` → `embed_daemon_control` and `embed_client`
  for what they call today. `cli` keeps importing `embed_daemon` only for `serve`.

No adapter or re-export stays behind in `embed_daemon.py`. Every in-repo caller and test patch
target moves in the task that moves its function. The one outside caller is the CPU owner
container's entrypoint, which imports `ensure_daemon` from the old module.
The workstation rollout plan changes it to `embed_daemon_control`.

### Settings ownership (Tasks 4–9)

A new module, `src/agent_practice_docs/semantic/settings.py`, owns every read of the semantic
environment variables and the settings file. It resolves each setting to a value and a source.
It imports only the standard library.

![Semantic settings ownership](../diagrams/machine-semantic-settings.svg)

Source: [machine-semantic-settings.puml](../diagrams/machine-semantic-settings.puml).

| Rule or state | Owner | Readers |
|---|---|---|
| Settings file lookup, parsing, validation, precedence, defaults | `semantic_settings` | `embed`, `embed_daemon_files`, `embed_daemon_control`, `embed_daemon` |
| Semantic mode, device policy, forced-daemon and in-process fallback decisions | `embed` | `server`, `cli`, `search`, `indexer` (unchanged callers) |
| Socket path and explicit endpoint | `embed_daemon_files` | server, control |
| Connect-only role, spawning, settings report | `embed_daemon_control` | `embed`, `cli` |
| Model idle time inside the daemon | `embed_daemon` | none |

`semantic_settings` imports no project module, so these edges add no cycle.

### Consumer compatibility

- Tasks 1–3 change no behavior. Public names keep their signatures in their new modules.
- `semantic_search_configuration()` keeps every existing key and value vocabulary.
  `semantic_mode` still reports `auto`, `daemon`, `inproc` or `disabled`: file or default
  `shared` reports `auto`, `SEMANTIC_MODE=daemon` reports `daemon`, `lexical` reports
  `disabled`. It gains `semantic_settings_source` (a file path string or `null`) and
  `semantic_overrides` (a list of `{"key", "variable"}` objects). MCP `status` and CLI `status`
  pass these through unchanged.
- Every existing variable keeps working. `SEMANTIC_MODE=daemon` still raises
  `SemanticDaemonError` on failure.
- The default socket name changes, because it drops the install identity. A daemon already
  running under the old name is not found once. A client with the semantic extra starts a new
  one, and the old daemon unloads its model on its own timer. Deployments that pin
  `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` keep their socket names.
- With no file and no variables, the in-process fallback can no longer fire. It still fires
  when `AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK=inproc` is set.

## Tech Stack

- **Language / runtime:** Python 3.13+
- **Key libraries:** standard library `tomllib`, Typer (CLI), existing embed daemon IPC
- **Test harness:** pytest through the Makefile
- **Other tooling:** ruff, basedpyright, Agent Practice Docs strict check, Agent Practice Sprawl
  (observe mode), PlantUML through the diagramming skill's launcher

## Global Constraints

- Tasks 1–3 move code without changing behavior. The daemon test files must pass with the same
  pass, skip and fail counts recorded before Task 1.
- Settings file lookup order, first existing file only, no merging: `AGENT_PRACTICE_DOCS_CONFIG`,
  then `${XDG_CONFIG_HOME:-~/.config}/agent-practice-docs/config.toml`, then
  `/etc/agent-practice-docs/config.toml`.
- `[semantic]` keys and values: `mode = shared | inproc | lexical`, `device = auto | cpu | cuda`,
  `endpoint = auto | unix:///absolute/path.sock`, `start = auto | never`,
  `unload_after = <duration> | never`. Defaults: `shared`, `auto`, `auto`, `auto`, `15m`.
- Unknown keys, unknown tables and invalid values are errors naming the file and the key.
- A variable counts as set only with a non-empty value that today's code acts on.
- Precedence table, copied from the spec:
  - `mode` ← `AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1`, then `AGENT_PRACTICE_DOCS_SEMANTIC_MODE`
  - `device` ← `AGENT_PRACTICE_DOCS_EMBED_DEVICE`
  - `endpoint` ← `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`, `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID`
  - `start` ← `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1` (maps to `never`)
  - `unload_after` ← `AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC`
- `shared` never loads the model in-process. On failure it degrades to lexical with a reason.
- An explicit `unix://` endpoint is always connect-only.
- Missing-daemon messages, exact text, one per cause:
  - No semantic extra: `no shared embedding daemon at <socket>; start one with
    agent-practice-docs embed-daemon up from an install with the semantic extra, or set
    mode = "lexical" in <file>`
  - `start = "never"` from the file: `no shared embedding daemon at <socket>; this client only
    connects (start = "never"). Start the daemon's owner, or set start = "auto" or
    mode = "lexical" in <file>`. From `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1`, the message
    names the variable: `... this client only connects (AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1).
    Start the daemon's owner, or unset AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY, or set
    mode = "lexical" in <file>`
  - Explicit endpoint: `no shared embedding daemon at <socket>; this endpoint is set in <file>,
    so only its owner can start it. Start that daemon, or set mode = "lexical" in <file>`

  When no file is in effect, `<file>` is the user path from the lookup order, or "the user
  settings file (home directory unknown)".
- No new third-party dependency.

## Review Focus

1. **A settings file that exists but cannot be read**, as a directory or without read
   permission, errors with the path, not a silent fallback to defaults. Pinned in Task 4.
2. **`AGENT_PRACTICE_DOCS_CONFIG` naming a missing file** errors, since the user asked for that
   file. An empty value counts as unset. Pinned in Task 4.
3. **A relative `XDG_CONFIG_HOME`** is ignored, as the XDG spec requires, and `~/.config` is used.
   Pinned in Task 4.
4. **A platform without daemon IPC**, such as macOS without `SO_PEERCRED`, in `shared` mode
   returns lexical results with a reason. Today it silently loads in-process, one copy per
   process. Pinned in Task 5.
5. **A test that still patches a moved function on its old module** passes without testing
   anything, because the patch no longer reaches the code. Pinned in Task 3 by a check that no
   test patches a name `embed_daemon` no longer defines.

## Complexity budget

| Item | Budget | Planned | Over by | Reason |
|---|---|---|---|---|
| New modules or packages | 3 | 3 | 0 | |
| New external services or daemons | 0 | 0 | 0 | |
| New protocols or wire formats | 0 | 0 | 0 | |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | |
| New lines, estimated | 950 | 910 | 0 | |

The three new modules are `semantic_settings.py`, `embed_daemon_files.py` and
`embed_daemon_control.py`. The owner set the module budget at 3 by asking for the split in this
plan. Moved lines are not new lines: Tasks 1–3 add about 60 lines of imports and module
docstrings. The settings work adds about 230 source lines in `semantic_settings.py`, a net 120
across the other modules, and about 500 test lines. The `agent_practice_docs` Sprawl module
measured 18,843 lines against its 21,564-line budget on 2026-12-01, and `tests` measured
37,464 against 38,951. Both stay within budget.

The removals: `embed.py` and the daemon modules drop their direct reads of the variables in the
precedence table and of `AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK`.

## Library search

not needed: the standard library tomllib parses TOML, and durations use three fixed suffixes

## Sprawl charter changes for the owner

These need the owner's agreement, since they edit `agent-practice-sprawl.toml`. They are not part
of any task.

- Add `src/agent_practice_docs/semantic/settings.py`, `embed_daemon_files.py` and
  `embed_daemon_control.py` to the `agent_practice_docs` module's `paths`. Without them the
  files count in `unassigned`. No `budget_lines` change.
- Add `src/agent_practice_docs/lifecycle.py`, released in 0.14.1, to the same `paths` for the
  same reason.

Existing Sprawl findings, which this plan does not fix: the baseline predates the package
rename, so every cross-module import reports as a new edge, and `unassigned` measures 3,338
lines against a 638-line budget.

---

## Task 1 — Move the shared daemon files and names into embed_daemon_files

**Files:**
- created: `src/agent_practice_docs/semantic/daemon_files.py`
- modified: `src/agent_practice_docs/semantic/daemon.py`, every module and test that refers to a
  moved name (find them with `grep -rn 'embed_daemon\.<name>' src scripts tests`)

**Interfaces:**
- in: nothing from other tasks.
- out: `embed_daemon_files` defines `_default_configuration`, `_socket_path_for_configuration`,
  `socket_path`, `_socket_dir`, `_socket_identity`, `_socket_id_pinned`, `_install_identity`,
  `_uid`, `_device_policy`, `_production_identity`, `_production_command`, `PROTOCOL_VERSION`,
  `_metadata_path`, `_DaemonMetadata`, `_MetadataState`, `_lstat`, `_is_owned_by_current_user`,
  `_prepare_runtime_dir`, `_open_private_lock`, `_open_metadata_fd`, `_write_metadata`,
  `_read_metadata`, `_private_runtime_dir`, `_metadata_for_stale_cleanup`,
  `_unlink_removable_metadata`, `_remove_stale_socket_or_raise` with the probes it needs
  (`_can_connect`, `_recorded_daemon_is_alive`, `_pid_is_alive`, `_process_command`),
  `_daemon_module_path()` (the path of `embed_daemon.py`, so socket digests and the kill check
  do not change with the move), `_json_object`, `MAX_METADATA_BYTES`, `_status_file_path`,
  `_semantic_error_path`, `read_semantic_error`, `_idle_ttl_sec` with `DEFAULT_IDLE_TTL_SEC`
  (the control code passes it when spawning), and the constants these use. A constant that
  both the server and client-side code use, such as `MAX_REQUEST_BYTES` or
  `MAX_RESPONSE_BYTES`, also lives here. Signatures are unchanged.

**Steps:**
- [ ] Record the baseline: run `uv run pytest -q tests/semantic/ tests/interfaces/cli/ tests/interfaces/mcp/ tests/benchmarks/runtime_trials/`
  (`make test-single` passes TEST as one argument, so it cannot take several files)
  and write the pass, skip and fail counts in the task's commit message.
- [ ] Move the names above. Update every caller and every `monkeypatch.setattr` target to the
  new module. Leave no alias in `embed_daemon.py`.
- [ ] Run the same command. Expected: identical counts.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Move shared daemon files and names into embed_daemon_files`.

---

## Task 2 — Move request sending into embed_client

**Files:**
- modified: `src/agent_practice_docs/semantic/daemon_client/client.py`, `src/agent_practice_docs/semantic/daemon.py`,
  callers and tests that refer to a moved name

**Interfaces:**
- in: `embed_daemon_files` from Task 1.
- out: `embed_client` defines `DaemonRequestTooLargeError`, `_RequestOutcome`, the request
  deadline and timeout functions and constants, `_busy_retry_sleep_sec`, `_send_embed_frame`,
  `_encode_request`, `_document_request_batches` and `_request_once`. The daemon-bound
  `_request_transport`, `request` and `request_document_embeddings` do not move here, because
  `_request_transport` calls `ensure_daemon` and `_can_connect`; they move to
  `embed_daemon_control` in Task 3. `embed_client` imports no daemon module except
  `embed_daemon_files`.

**Steps:**
- [ ] Move the names. Update callers and patch targets.
- [ ] Run the Task 1 baseline command. Expected: identical counts.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Move daemon request sending into embed_client`.

---

## Task 3 — Move client lifecycle control into embed_daemon_control

**Files:**
- created: `src/agent_practice_docs/semantic/control.py`
- modified: `src/agent_practice_docs/semantic/daemon.py`, `embed.py`, `cli.py`, `server.py`,
  `scripts/benchmarks/daemon_runtime_trial.py`, `scripts/benchmarks/retrieval_diagnostic_capture.py`,
  and the tests that refer to a moved name
- created: `tests/semantic/test_embed_daemon_split.py`

**Interfaces:**
- in: Tasks 1 and 2.
- out: `embed_daemon_control` defines `ensure_daemon`, `_connect_only`, `_connect_wait_sec`,
  `_ensure_connect_only`, `_request_transport`, `request`, `request_document_embeddings`,
  `probe_embedding`, `_unavailable_status`, `_poll_status_to_terminal`,
  `ensure_ready`, `_warn_on_policy_mismatch`, `daemon_status`, `loader_status`, `stop_daemon`,
  `kill_daemon`, `reap_recorded_daemon_if_any`, `_reap_recorded_daemon`, `_metadata_binding_error`,
  `_metadata_signal_binding_error`, `_remove_stale_metadata_or_raise`, `_wait_for_socket`, `_wait_for_path_absent`, `_wait_for_pid_exit`, `_pid_has_exited`,
  `_pid_is_zombie`, and the constants only this code uses (`STARTUP_TIMEOUT_SEC`,
  `DAEMON_CONTROL_TIMEOUT_SEC`, `PROBE_TIMEOUT_SEC`, `_PROBE_TEXT`, `_STATUS_POLL_INTERVAL_SEC`).
  `embed_daemon` keeps only the server.

**Steps:**
- [ ] Write `tests/semantic/test_embed_daemon_split.py`:
  - `test_server_does_not_import_client_modules`: parse `embed_daemon.py` with `ast`; it imports
    neither `embed_daemon_control` nor `embed_client`.
  - `test_no_test_patches_missing_daemon_names`: parse every file under `tests/`; each
    `monkeypatch.setattr(embed_daemon, "<name>", ...)` and each `embed_daemon.<name>` attribute
    access names something `embed_daemon` defines.
  - `test_module_entry_point_still_serves`: `python -m agent_practice_docs.embed_daemon --help`
    exits 0 and mentions `serve`.
- [ ] Run `make test-single TEST='tests/semantic/test_embed_daemon_split.py'`. Expected: fail.
- [ ] Move the names. Update callers and patch targets.
- [ ] Run `tests/semantic/test_embed_daemon_split.py` and the Task 1 baseline command. Expected: the new
  tests pass, and the baseline counts are identical.
- [ ] Make cross-module names public. Every name that one of the four daemon modules, `embed`,
  `cli`, `server` or a script imports from another of the four daemon modules drops its leading
  underscore. Rename callers and test patch targets with it. Then remove the file-level
  `# pyright: reportPrivateUsage=false` from `embed_daemon.py` and
  `# pyright: reportUnusedFunction=false` from `embed_daemon_files.py` that Task 1 added, and
  any similar file-level pragma Tasks 2 and 3 added to these modules. Tests may keep reaching
  underscore names that stay private.
- [ ] Run `grep -n '^# pyright:' src/agent_practice_docs/embed_daemon*.py src/agent_practice_docs/semantic/daemon_client/client.py`.
  Expected: no output.
- [ ] Run `wc -l` on the four modules. Expected: none above 900 lines.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Move client lifecycle control into embed_daemon_control`.

---

## Task 4 — Resolve semantic settings from variables, the file and defaults

**Files:**
- created: `src/agent_practice_docs/semantic/settings.py`
- created: `tests/semantic/test_semantic_settings.py`
- modified: `tests/conftest.py` (extend `isolate_embed_daemon_env`)

**Interfaces:**
- in: nothing from other tasks.
- out, all in `agent_practice_docs.semantic_settings`:
  - `class SettingsError(ValueError)`: message names the file and key.
  - `@dataclass(frozen=True) class Setting[T]`: `value: T`, `source: Literal["environment", "file", "default"]`, `variable: str | None` (the overriding variable name when `source == "environment"`).
  - `@dataclass(frozen=True) class SemanticSettings`:
    `mode: Setting[Literal["shared", "inproc", "lexical"]]`,
    `daemon_forced: bool` (true only for `SEMANTIC_MODE=daemon`),
    `device: Setting[Literal["auto", "cpu", "cuda"]]`,
    `endpoint: Setting[Path | None]` (`None` means `auto`),
    `endpoint_variables: tuple[str, ...]` (socket variables that are set),
    `start: Setting[Literal["auto", "never"]]`,
    `unload_after_sec: Setting[float]` (`0.0` means never unload, as the variable does today),
    `inproc_fallback: bool` (only from `SEMANTIC_FALLBACK=inproc`),
    `file: Path | None`, `user_file: Path` (the lookup path shown in messages),
    and `overrides() -> list[tuple[str, str]]` returning `(key, variable)` pairs.
  - `load_semantic_settings(environ: Mapping[str, str] | None = None) -> SemanticSettings`.
    `None` reads `os.environ`. Results are cached on the relevant variables plus the file's
    path, modification time and size, so a file edit takes effect on the next call.

**Steps:**
- [ ] Extend `isolate_embed_daemon_env` in `tests/conftest.py`: write an empty file under
  `tmp_path_factory` and set `AGENT_PRACTICE_DOCS_CONFIG` to it, so no test reads the
  developer's own settings.
- [ ] Write failing tests in `tests/semantic/test_semantic_settings.py`:
  - `test_defaults_without_file`: `mode.value == "shared"`, `device.value == "auto"`,
    `endpoint.value is None`, `start.value == "auto"`, `unload_after_sec.value == 900.0`,
    every source `"default"`, `file is None`.
  - `test_lookup_order`: `AGENT_PRACTICE_DOCS_CONFIG` beats the XDG file, which beats `/etc`
    (pass the `/etc` path through a module constant the test monkeypatches); only one file is
    read, so a key set only in the lower file stays `"default"`.
  - `test_relative_xdg_config_home_ignored`: `XDG_CONFIG_HOME="rel"` uses `~/.config`.
  - `test_config_variable_missing_file_errors` and `test_empty_config_variable_is_unset`.
  - `test_unreadable_file_errors`: a directory at the path, and a file with mode `000`, raise
    `SettingsError` naming the path.
  - `test_unknown_key_and_table_errors`, `test_invalid_value_names_key`.
  - `test_https_endpoint_not_supported_yet`: message contains
    `remote endpoints are not supported yet`.
  - `test_unix_endpoint_must_be_absolute`.
  - `test_durations`: `"90s" → 90.0`, `"15m" → 900.0`, `"2h" → 7200.0`, `"never" → 0.0`,
    `"15"` raises.
  - One test per precedence row, asserting value, `source == "environment"` and `variable`:
    `DISABLE_SEMANTIC=1 → lexical`; `SEMANTIC_MODE=daemon → shared` with `daemon_forced`;
    `SEMANTIC_MODE=auto → shared`; `SEMANTIC_MODE=disabled → lexical`;
    `EMBED_DEVICE=cpu`; `EMBED_SOCKET_DIR` or `EMBED_SOCKET_ID` set → `endpoint.value is None`
    and listed in `endpoint_variables`; `CONNECT_ONLY=1 → never`; `CONNECT_ONLY=0` leaves the
    file value; `MODEL_IDLE_SEC=0 → 0.0`.
  - `test_file_edit_invalidates_cache`.
- [ ] Run `make test-single TEST='tests/semantic/test_semantic_settings.py'`. Expected: fails on import.
- [ ] Implement the interfaces above in `semantic_settings.py`. Parse with `tomllib`.
- [ ] Run the same command. Expected: all pass.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Resolve semantic settings from one machine file`.

---

## Task 5 — Decide semantic mode and device from the settings

**Files:**
- modified: `src/agent_practice_docs/semantic/embedding/embed.py` (`_semantic_mode`, `device_policy`,
  `semantic_search_configuration`, `daemon_mode_forced`, `_inproc_fallback_requested`,
  `_maybe_inproc_fallback`, and the other `DISABLE_SEMANTIC` reads)
- modified: `tests/semantic/embedding/test_embed_machine_settings.py`

**Interfaces:**
- in: `load_semantic_settings()`, `SemanticSettings` from Task 4.
- out: `semantic_search_configuration()` returns the existing keys plus
  `semantic_settings_source: str | None` and `semantic_overrides: list[dict[str, str]]`.
  `_semantic_mode()` keeps its return type.

**Steps:**
- [ ] Write failing tests in `tests/semantic/embedding/test_embed_machine_settings.py`:
  - `test_file_lexical_never_imports_torch`: with `mode = "lexical"`, a search-path embed call
    returns unavailable and `sys.modules` gains no `torch`.
  - `test_file_inproc_never_touches_socket_dir`: with `mode = "inproc"` and a socket dir set to
    a path the test watches, no file appears there.
  - `test_shared_failure_degrades_without_inproc`: with `mode = "shared"`, `start = "never"`
    and no daemon, availability is false, the recorded error contains the exact
    missing-daemon message, and the in-process loader is never called.
  - `test_forced_daemon_still_raises`: `SEMANTIC_MODE=daemon` with no daemon raises
    `SemanticDaemonError`.
  - `test_default_never_falls_back_inproc` and `test_fallback_variable_still_honored`.
  - `test_shared_without_ipc_degrades`: patch `_daemon_ipc_supported` to `False` under
    `shared`; availability is false with a reason naming the platform; the in-process loader is
    never called. `mode = "inproc"` on the same platform still loads in-process.
  - `test_search_configuration_compatible`: the existing keys and `semantic_mode` vocabulary
    hold for each mode, and the two new keys report the file path and overrides.
- [ ] Run `make test-k K='file_lexical or file_inproc or shared_failure or forced_daemon or never_falls_back or fallback_variable or without_ipc or configuration_compatible'`.
  Expected: fail.
- [ ] Route each function through `load_semantic_settings()`. `mode = "shared"` maps to today's
  daemon path without the forced flag; without daemon IPC it records the reason and returns
  unavailable instead of choosing in-process.
- [ ] Run the same command, then `make test-single TEST='tests/semantic/embedding/test_embed_machine_settings.py'`. Expected: pass.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Choose semantic mode from machine settings`.

---

## Task 6 — Use one socket per machine and honor endpoint and start

**Files:**
- modified: `src/agent_practice_docs/semantic/daemon_files.py` (`_socket_dir`, `_socket_identity`,
  `_socket_id_pinned`, `device_policy`, `socket_path`)
- modified: `src/agent_practice_docs/semantic/control.py` (`_connect_only`, `ensure_daemon`)
- modified: `tests/semantic/test_embed_daemon_machine_settings.py`

**Interfaces:**
- in: `load_semantic_settings()` from Task 4.
- out: `socket_path()` keeps its signature and returns the explicit endpoint when one is in
  effect. `embed_daemon_control._connect_only() -> bool` is true when `start` is `never`, when
  the endpoint is explicit, or when the semantic extra is missing. Add
  `embed_daemon_control.semantic_extra_installed() -> bool`, which checks
  `importlib.util.find_spec` for `torch` and `sentence_transformers` without importing them.

**Steps:**
- [ ] Write failing tests in `tests/semantic/test_embed_daemon_machine_settings.py`:
  - `test_machine_socket_ignores_install_identity`: two different `_install_identity()` values
    give the same `socket_path()`.
  - `test_socket_id_still_partitions`: setting `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` changes
    the path, as today.
  - `test_explicit_endpoint_is_exact_path` and `test_socket_variables_override_endpoint`.
  - `test_explicit_endpoint_never_spawns`: with `start = "auto"`, the semantic extra present
    and no listener, `ensure_daemon()` raises `DaemonUnavailableError`, spawns nothing and
    leaves the directory untouched.
  - `test_stop_and_kill_refuse_explicit_endpoint`.
  - `test_base_install_does_not_spawn`: with `semantic_extra_installed` patched to `False`,
    `ensure_daemon()` spawns nothing and the error carries the missing-daemon message.
  - `test_start_never_is_connect_only`.
- [ ] Run `make test-single TEST='tests/semantic/test_embed_daemon_machine_settings.py'`. Expected: the new tests fail.
- [ ] Implement. Under `endpoint = auto` with no socket variable, `_socket_identity()` returns
  `"machine"`.
- [ ] Run the same command and `make test-single TEST='tests/semantic/embedding/server/test_embed_daemon_cross_container.py'`.
  Expected: pass.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Share one daemon socket per machine`.

---

## Task 7 — Apply unload_after inside the daemon and report it

**Files:**
- modified: `src/agent_practice_docs/semantic/daemon.py` (`_model_idle_sec`,
  `_build_status_snapshot`)
- modified: `src/agent_practice_docs/semantic/daemon_files.py` (`idle_ttl_sec`)
- modified: `src/agent_practice_docs/semantic/control.py` (`_warn_on_policy_mismatch`)
- modified: `tests/semantic/test_embed_daemon_machine_settings.py`

**Interfaces:**
- in: `load_semantic_settings()` from Task 4.
- out: the daemon status snapshot gains `model_idle_sec: float`. `idle_ttl_sec()` returns
  `inf` by default when a settings file is in effect; an explicit
  `AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC` still wins.

**Steps:**
- [ ] Write failing tests:
  - `test_daemon_reads_unload_after_from_file`: `unload_after = "90s"` gives
    `_model_idle_sec() == 90.0` and the snapshot reports `model_idle_sec == 90.0`.
  - `test_idle_ttl_defaults_to_stay_up_with_file` and
    `test_explicit_idle_ttl_still_exits`.
  - `test_unload_after_mismatch_warns`: a status reply with a different `model_idle_sec` logs
    a warning naming both values.
- [ ] Run them. Expected: fail.
- [ ] Implement.
- [ ] Run `make test-single TEST='tests/semantic/test_embed_daemon_machine_settings.py'`. Expected: pass.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Let the daemon read unload_after from machine settings`.

---

## Task 8 — Show effective settings with config show and status

**Files:**
- modified: `src/agent_practice_docs/semantic/control.py` (add `settings_report`)
- modified: `src/agent_practice_docs/cli.py` (add `config_app` with `show`)
- modified: `tests/interfaces/cli/test_config_show.py`,
  `tests/interfaces/mcp/test_status_and_reindex.py`

**Interfaces:**
- in: Tasks 4–7.
- out: `embed_daemon_control.settings_report() -> JsonObject` with `file`, `settings` (each
  key's `value`, `source`, `variable`), `socket`, `reachable`, `daemon_model_idle_sec`,
  `other_daemons` (sockets in the same directory that answer `status`), and `warnings`
  (`inproc` copies per client, unload mismatch, overrides). It only reads. CLI:
  `agent-practice-docs config show [--json]`, exit 0, or exit 1 with the `SettingsError`
  message on an invalid file.

**Steps:**
- [ ] Write failing tests:
  - `test_config_show_reports_sources` (`--json`): file, environment and default sources each
    appear for the right keys.
  - `test_config_show_starts_nothing`: with no daemon, `reachable` is false and no socket or
    metadata file is created.
  - `test_config_show_invalid_file_exits_1`: stderr names the file and key.
  - `test_config_show_inproc_warns_per_client_copy`.
  - `test_status_reports_settings_source` in `tests/interfaces/cli/test_config_show.py` and the
    MCP status test in `tests/interfaces/mcp/test_status_and_reindex.py`.
- [ ] Run them. Expected: fail.
- [ ] Implement `settings_report` and the command. Human output is one line per key:
  `<key> = <value>  (<source>[: <variable>])`, then the socket line and warnings.
- [ ] Run `make test-single TEST='tests/interfaces/cli/test_config_show.py'` and
  `make test-single TEST='tests/interfaces/mcp/test_status_and_reindex.py'`. Expected: pass.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Add config show for semantic settings`.

---

## Task 9 — Prove two installs share one model

**Files:**
- modified: `tests/semantic/embedding/server/test_embed_daemon_multiprocess.py`

**Interfaces:**
- in: Tasks 4–6, and the fake model in that file that records each load.

**Steps:**
- [ ] Write `test_two_installs_share_one_model`: two client processes with different
  interpreter paths, for example a symlinked interpreter, and one settings file with
  `mode = "shared"` each embed a query. Assert both succeed, both report the same socket, and
  the fake model recorded exactly one load.
- [ ] Run `make test-single TEST='tests/semantic/embedding/server/test_embed_daemon_multiprocess.py::test_two_installs_share_one_model'`.
  Expected: pass. Run on the commit before Task 6, the same test records two loads, which is
  the bug this plan fixes.
- [ ] Commit: `Prove two installs share one model`.

---

## Task 10 — Document the settings and the split, and verify the whole change

**Files:**
- modified: `docs/user-manual.md` (new section on the settings file, `config show` and the
  three modes, with the precedence table)
- modified: `docs/architecture/retrieval-semantic.md` (the single-daemon bullet: settings owner,
  machine socket, explicit endpoint rule, and the four daemon modules)
- modified: `README.md` (one line pointing to the manual section)
- referenced: `docs/diagrams/machine-semantic-settings.puml` and `.svg`

**Steps:**
- [ ] Write the manual section and the architecture change. Keep every value from Global
  Constraints exact. Link the diagram from the architecture doc.
- [ ] Run `agent-practice-docs check --strict`. Expected: no new findings beyond the 40
  existing stale warnings.
- [ ] Commit: `Document machine semantic settings`.
- [ ] On the clean tree, run `make ci`. Expected: exit 0, all tests pass. This is the required
  gate.
- [ ] Run `agent-practice-sprawl check --no-update --strict`. Advisory, observe mode. Expected:
  no `large-file` warning for the four daemon modules and no new findings beyond the existing
  rename edges and the unassigned new files. Report the result.
- [ ] Run `agent-practice-sprawl plan-lint`. Expected: no findings for this plan.

## Verification handoff

| Check | Command | Directory | Status | Expected |
|---|---|---|---|---|
| Full gate | `make ci` | repo root, clean tree | required | exit 0 |
| Behavior preserved by the split | Task 1 baseline command | repo root | required, Tasks 1–3 | identical counts |
| Focused tests | `make test-single TEST=...`, `make test-k K=...` | repo root | per task | pass |
| Lint, format, types | `make lint-check format-check typecheck` | repo root | per task | clean |
| Documentation | `agent-practice-docs check --strict` | repo root | required | no new findings |
| Growth | `agent-practice-sprawl check --no-update --strict` | repo root | advisory (observe) | no new findings in touched modules |
| Plan | `agent-practice-sprawl plan-lint` | repo root | required | no findings |
