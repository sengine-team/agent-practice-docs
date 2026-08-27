---
Status: retired
Owner: docgraph
Created: 2026-07-18
Last verified: 2026-07-18
Kind: plan
Level: I1
---

# Shared Semantic Daemon Product Work Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a side-effect-free loader-status command that the host supervisor can use without starting a daemon or loading a model.

**Architecture:** Add one product API that reads the existing daemon `status` operation only when the socket is already connectable. Expose that API through `docgraph embed-daemon loader-status`, then stop at the product boundary; the systemd supervisor remains deferred to `machine-configuration`.

**Tech Stack:** Python 3.13, Typer, Unix sockets, pytest, ruff, basedpyright, docgraph governance.

---

## Agent Index

- **Kind:** plan
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-07-18
- **Audience:** how-to
- **Read when:** implementing the product prerequisite for shared embedding-daemon supervision.
- **Search terms:** embed-daemon loader-status, pure status, no spawn, owner supervisor, stale socket.
- **Relates to:** [Shared Semantic Daemon Supervision](../specs/2026-07-18-shared-semantic-daemon-supervision.md)
- **Evidence:** `src/docgraph/embed_daemon.py`, `src/docgraph/cli.py`, `tests/test_embed_daemon.py`, `tests/test_cli.py`.

## Goal

Ship the product-side prerequisite for durable host supervision. The new command must report the
existing loader state without calling `ensure_daemon`, spawning a process, loading the model, or
removing stale artifacts. This plan excludes host service code.

## Architecture

The existing `request()` helper cannot implement this command. It always calls `ensure_daemon()`
before sending an operation. In an owner container, that may create a daemon and clean stale state.

Add `loader_status()` beside `daemon_status()` in `src/docgraph/embed_daemon.py`. It first checks the
existing socket. If the socket is connectable, it reads and validates the private metadata. It then
sends the existing pure `status` operation through `_request_once()`. The API returns the daemon's
loader-state object unchanged. If the socket, metadata, reply, or request is unusable, it returns
the existing `_unavailable_status()` shape.

The Typer command prints that JSON. Each valid observation exits zero: `idle`, `loading`, `ready`,
`unloaded`, and `error`. Only `state=unavailable` exits one. The host supervisor will decide how to
recover each valid state.

## Tech Stack

- **Language / runtime:** Python 3.13.
- **Key libraries:** Typer and the existing standard-library Unix-socket client.
- **Test harness:** pytest with `CliRunner`, temporary sockets, and monkeypatch guards.
- **Repository gates:** ruff, basedpyright, pytest, pre-commit, docgraph reindex and strict check.

## Global Constraints

- Preserve `PROTOCOL_VERSION`, socket digest inputs, `DOCGRAPH_EMBED_SOCKET_ID`, peer-UID checks,
  nonce validation, model/device policy, and vector dimensions.
- Keep `loader-status` torch-free and safe to poll. It must never call `ensure_daemon()`,
  `_remove_stale_socket_or_raise()`, the `ensure` wire operation, or an embed operation.
- Do not change `daemon_status()`. It remains the process/socket diagnostic surface.
- Do not add supervision, Docker, devcontainer, or systemd behavior to this repository.
- Do not change clients. They remain connect-only and retain the existing hybrid backend behavior.

---

## Task 1 — Add the pure loader-status API with TDD

**Files:**
- modified: `tests/test_embed_daemon.py`
- modified: `src/docgraph/embed_daemon.py`
- referenced: `src/docgraph/embed.py`

**Interfaces:**
- in: the current socket path, validated metadata nonce, and existing pure `status` wire operation.
- out: `loader_status(path: Path | None = None) -> JsonObject`.

**Steps:**

- [ ] Add a failing test that supplies a missing socket and installs guards which fail if
  `ensure_daemon`, `_remove_stale_socket_or_raise`, `_request_once`, `stop_daemon`, `kill_daemon`,
  or any loader function runs. Assert the result has `state == "unavailable"`,
  `available is False`, and `resident is False`.
- [ ] Run `uv run pytest -q tests/test_embed_daemon.py -k loader_status`; expect failure because
  `loader_status` does not exist.
- [ ] Add a failing parametrized test for `idle`, `loading`, `ready`, `unloaded`, and `error`.
  Monkeypatch `_can_connect`, `_read_metadata`, and `_request_once`; assert each response is returned
  unchanged and `_request_once` receives only `{"op": "status"}` with the validated nonce.
- [ ] Add failing negative tests for unreadable metadata, missing or empty nonce, metadata bound to
  another socket or source, socket request failure, a malformed response envelope, and a non-dict
  reply. Each must produce `state=unavailable` without retrying, spawning, killing, or cleaning.
- [ ] Add a stale-artifact regression with an existing unconnectable Unix socket and private
  metadata. Record the socket inode and mode plus the metadata bytes before the call. Assert the
  socket still has the same inode and mode, the metadata bytes are unchanged, and every cleanup,
  spawn, kill, and loader guard remains untouched.
- [ ] Implement the minimum API in `src/docgraph/embed_daemon.py`. Keep the request path direct:

```python
def loader_status(path: Path | None = None) -> JsonObject:
    """Read the existing daemon's loader state without spawning or loading it."""
    target = path or socket_path()
    if not _can_connect(target):
        return _unavailable_status("embedding daemon socket is not connectable")
    try:
        metadata = _read_metadata(target)
        binding_error = _metadata_binding_error(metadata, target)
        if binding_error is not None:
            return _unavailable_status(binding_error)
        if metadata.nonce is None:
            return _unavailable_status("embedding daemon metadata has no nonce")
        result = _request_once(target, {"op": "status"}, nonce=metadata.nonce)
    except (OSError, TypeError, UnicodeError, ValueError) as exc:
        return _unavailable_status(f"embedding daemon status is unavailable: {exc}")
    if not isinstance(result, dict):
        return _unavailable_status("embedding daemon returned invalid status")
    return cast(JsonObject, result)
```

- [ ] In the snippet, pass `metadata.nonce` to `_request_once()`. Keep the established decoding and
  transport exception set shown above. Do not add a broad retry through `request()`.
- [ ] Run `uv run pytest -q tests/test_embed_daemon.py -k loader_status`; expect all new tests to
  pass.
- [ ] Run `uv run ruff check src/docgraph/embed_daemon.py tests/test_embed_daemon.py` and
  `uv run basedpyright src/docgraph/embed_daemon.py tests/test_embed_daemon.py`; expect both to pass.
- [ ] Commit only the API and its tests with `feat(embed-daemon): add pure loader status API`.

---

## Task 2 — Expose `docgraph embed-daemon loader-status` with TDD

**Files:**
- modified: `tests/test_cli.py`
- modified: `src/docgraph/cli.py`

**Interfaces:**
- in: Task 1's `embed_daemon.loader_status()` result.
- out: stable JSON on stdout and an exit code suitable for a shell supervisor.

**Steps:**

- [ ] Add a failing parametrized CLI test for `idle`, `loading`, `ready`, `unloaded`, and `error`.
  Stub `loader_status()` and assert exit code zero plus exact JSON preservation for each state.
- [ ] Add a failing CLI test for `state=unavailable`. Assert exit code one and preserved JSON.
- [ ] Add a subprocess regression like
  `test_embed_daemon_status_command_does_not_spawn_or_load_model`. Point it at an empty socket
  directory with fake `torch` and `sentence_transformers` modules that fail on import. Assert exit
  code one, `state=unavailable`, no import marker, and no socket or metadata creation.
- [ ] Run `uv run pytest -q tests/test_cli.py -k loader_status`; expect failure because the command
  is absent.
- [ ] Add the command next to `embed-daemon status`:

```python
@embed_daemon_app.command("loader-status")
def embed_daemon_loader_status() -> None:
    """Report the existing daemon's loader state without spawning or loading it."""
    from docgraph import embed_daemon

    payload = embed_daemon.loader_status()
    typer.echo(_json.dumps(payload, indent=2))
    if payload.get("state") == "unavailable":
        raise typer.Exit(code=1)
```

- [ ] Run `uv run pytest -q tests/test_cli.py -k 'loader_status or status_command'`; expect all
  selected tests to pass.
- [ ] Run `uv run ruff check src/docgraph/cli.py tests/test_cli.py` and
  `uv run basedpyright src/docgraph/cli.py tests/test_cli.py`; expect both to pass.
- [ ] Commit only the command and its tests with `feat(cli): expose daemon loader status`.

---

## Task 3 — Document and verify the product contract

**Files:**
- modified: `README.md`
- modified: `docs/architecture/retrieval-semantic.md`
- modified: `docs/context/current-state.md`
- modified: `docs/context/intent-map.md`
- modified: `docs/specs/2026-07-18-shared-semantic-daemon-supervision.md`

**Interfaces:**
- in: the verified command from Tasks 1 and 2.
- out: a released product contract ready for the host supervisor to consume.

**Steps:**

- [ ] Before editing documentation, snapshot the existing findings with
  `docgraph check --update-baseline .docgraph/shared-daemon-product-baseline.json --summary`.
- [ ] Document `loader-status` beside the existing daemon commands. State its valid states, exit-code
  contract, torch-free behavior, and no-spawn/no-cleanup guarantee.
- [ ] Mark the product phase complete in the spec and context docs. Keep host supervision active and
  point implementers to `docgraph/SHARED-SEMANTIC-DAEMON-SUPERVISION-TODO.md` in the separate
  `machine-configuration` repository.
- [ ] Run the focused suite:
  `uv run pytest -q tests/test_embed_daemon.py tests/test_cli.py`.
- [ ] Run the full repository gates: `make format-check`, `make lint-check`, `make typecheck`,
  `make test`, and `make pre-commit-check`.
- [ ] Run `docgraph check --baseline .docgraph/shared-daemon-product-baseline.json --summary`. Route
  any `field_conflict` through `docgraph:status-reconciler`, then run `docgraph:context-curator`.
- [ ] Run `docgraph reindex`, `docgraph check --strict`, and
  `docgraph check --baseline .docgraph/shared-daemon-product-baseline.json --summary`. Expect zero
  blocking issues and no new dangling references.
- [ ] Commit the product documentation with `docs: publish loader status contract`.

---

## Task 4 — Hand the verified contract to host deployment work

**Files:**
- referenced: `/home/user/machine-configuration/docgraph/SHARED-SEMANTIC-DAEMON-SUPERVISION-TODO.md`

**Interfaces:**
- in: a docgraph-mcp commit or release containing the verified `loader-status` command.
- out: an exact product reference that unblocks the host supervisor implementation.

**Steps:**

- [ ] Record the product commit and released version in the host TODO.
- [ ] In the owner container, run `docgraph embed-daemon loader-status` against the naturally
  observed state and confirm its JSON and exit code match Task 2. The parametrized product tests,
  not the shared live owner, prove the full five-state contract.
- [ ] Do not start the host migration until that owner-container check passes.
- [ ] Continue with the separate host TODO. Do not add host service code to docgraph-mcp.

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/plans/2026-07-18-shared-semantic-daemon-product-work.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
evidence: docs/architecture/retrieval-semantic.md
-->
