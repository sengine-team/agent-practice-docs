---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: C1
---

# Async Semantic via Background Daemon — Design

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** C1
- **Read when:** implementing the light-server / background-semantic-daemon split,
  the `[vec]`/`[semantic]` extras, or the non-blocking semantic readiness protocol.
- **Last verified:** 2026-06-26
- **Search terms:** semantic daemon, vec extra, torch install, tool registration,
  non-blocking semantic, preparing status, uvx pin, cold start.

## Problem

The MCP server is launched via `uvx --from docgraph-mcp[semantic]@<tag> …`. The
`[semantic]` extra pulls **torch** (GBs). On a new tag the cold `uvx` install runs
**before the server process exists**, so the server can't answer `tools/list`
within Claude's enumeration window → **its tools never register** ("connected but
no tools"). Separately, semantic `find_docs` **blocks** on the first model-weights
download with no status. Two layers:

- **Layer 1 (registration):** the torch *install* gates server launch. A "still
  downloading" message is impossible — no server is running yet.
- **Layer 2 (model load):** the bge-m3 weights download at runtime; the daemon
  already backgrounds this with `loading/ready/error`, but `find_docs(semantic)`
  blocks on it instead of reporting status.

Goal: **keep semantic**, register tools **immediately**, and bring semantic online
in the **background** with status-reporting tools.

## Goals

- MCP server starts **fast** (light deps) → all tools register; lexical works at once.
- All **torch-heavy** work (deps install + model download) runs in a **background
  daemon**, off the registration path.
- Semantic tools are **non-blocking**: when semantic isn't ready they return
  lexical results plus a `semantic` status (`stage`, `started_at`, `elapsed_sec`),
  and full hybrid once ready.
- Semantic capability is **preserved** (not dropped, not opt-out).

## Non-goals

- Dropping semantic, or making it opt-in/off by default.
- Pre-warm-only (a cold first session would still drop tools).
- In-process semantic on the MCP server (it must stay torch-free).
- Changing the retrieval algorithm (BM25 + bge-m3 normalized-weighted fusion).

## Design

### 1. Split the extras (`pyproject.toml`)

```
[project.optional-dependencies]
vec = ["sqlite-vec>=0.1.9"]                  # light: store/query vectors
semantic = ["docgraph-mcp[vec]", "sentence-transformers>=5.6.0", "torch>=2.0"]
```

`sqlite-vec` (~MB) lets a torch-less process store/query vec0; `torch` +
`sentence-transformers` (the GBs) are only needed to *compute* embeddings.

### 2. Server pins light; daemon pins heavy (`scripts/build_plugin.py`)

`_mcp_config` writes the **server** command as
`uvx --from docgraph-mcp[vec]@<ref> docgraph-mcp` (fast install) and bakes the
**daemon** spec into the server's mcpServers `env`:

```json
"env": { "DOCGRAPH_DAEMON_SPEC": "docgraph-mcp[semantic] @ git+…@<ref>" }
```

(MCP server config supports an `env` block.) Same `<ref>` for both so the daemon
matches the server's tag. Applies to claude + codex manifests.

### 3. Daemon = its own uvx env, spawned in the background

- Add a `docgraph-embed-daemon` console script (`[project.scripts]`) →
  `docgraph.embed_daemon:main`.
- Change `embed_daemon.ensure_daemon` spawn from
  `[sys.executable, "-m", "docgraph.embed_daemon", "serve", …]` to
  `["uvx", "--from", <DOCGRAPH_DAEMON_SPEC>, "docgraph-embed-daemon", "serve", …]`.
  - `DOCGRAPH_DAEMON_SPEC` from env (baked by the build). **Fallbacks** when unset:
    a local editable/path spec for dev (`<repo>` when running from a source
    checkout), else `docgraph-mcp[semantic]` (latest). The CLI uses the same
    resolution.
- The spawn is **non-blocking** (`Popen`, existing pattern): the server returns
  immediately; the daemon's uvx install + model load happen in its own process.

### 4. The server stays torch-free (hard constraint)

The `[vec]` server reaches embeddings **only over the daemon socket**. No eager
`import torch` / `import sentence_transformers` on any server/CLI/daemon-client
path. A test asserts `torch` is **not** in `sys.modules` after
`import docgraph.server` and after a daemon-mode embed *request* path. (`embed.py`
already imports torch only inside the in-proc `_load()`; this hardens + locks it.)

### 5. Daemon status: stages + timing

Extend the daemon's background loader (already `loading/ready/error`) to track and
**persist to the metadata file**:
- `stage`: `resolving-deps` | `downloading-model` | `loading` | `ready` | `error`
- `started_at` (ISO), `elapsed_sec` (int), optional `error`.

The torch-less server reads this via the existing no-spawn/no-torch metadata
reader (the pattern `status` already uses for `semantic_error`). "resolving-deps"
covers the daemon's own uvx cold install; "downloading-model" the HF weights.

### 6. Non-blocking semantic tools (`server.py`)

`find_docs(semantic=True)` (and any semantic-requiring tool) **never blocks** on
the model. It reads daemon readiness (metadata, no spawn beyond the initial
background launch) and branches:
- **ready** → full hybrid (query embedding via the daemon socket; vec0 KNN +
  fusion locally with `sqlite-vec`).
- **preparing** → **lexical results** + a `semantic` block:
  `{ "state":"preparing", "stage", "started_at", "elapsed_sec",
     "hint":"semantic still warming up — retry shortly for hybrid results" }`.
  (A semantic *query* can't embed its text until the daemon is ready, so preparing
  necessarily serves lexical — correct and explicit.)
- **error** → lexical + `{ "state":"error", "message" }`.

First semantic call also **triggers** the background daemon launch (idempotent),
so the model starts downloading on first use rather than at server start.

### 7. Status tool

`docgraph_semantic_daemon_status` surfaces `stage`/`started_at`/`elapsed_sec`/
`error` so a caller can poll readiness directly.

## Error handling

- Daemon **unstartable** (uvx fails, no network, platform without AF_UNIX): record
  a semantic error; **lexical continues**; semantic tools return `state:"error"`.
  Never crashes the server.
- `DOCGRAPH_SEMANTIC_MODE=daemon` (forced): a failed daemon **fails loudly** for
  semantic ops (existing contract) but still must not block tool registration.
- `disabled`: no daemon spawn; semantic tools return `state:"disabled"`; lexical only.
- Socket dead → single respawn + retry (existing). Idle TTL unload (existing).
- Concurrent sessions spawning the daemon → existing lock-guarded singleton startup.

## Testing

- **Extras:** `[vec]` resolves without torch; `[semantic]` includes `[vec]` + torch.
- **Torch-free server (key):** assert `torch` absent from `sys.modules` after
  `import docgraph.server` and after exercising the daemon-mode embed-request path
  with a stub socket.
- **Daemon spawn:** `ensure_daemon` builds the `uvx --from <DOCGRAPH_DAEMON_SPEC>
  docgraph-embed-daemon serve` command (env + fallbacks); `docgraph-embed-daemon`
  console script invokes `embed_daemon.main`.
- **Status:** loader transitions populate `stage`/`started_at`/`elapsed_sec` in the
  persisted metadata; the no-torch reader returns them.
- **Non-blocking search:** with a stubbed "preparing" daemon state, `find_docs
  (semantic=True)` returns lexical results + the `preparing` block (and does NOT
  block / does NOT import torch); with "ready", returns hybrid; with "error",
  lexical + error.
- **Packaging:** `build_plugin` emits the `[vec]` server `--from` + the
  `DOCGRAPH_DAEMON_SPEC` env (claude + codex); `plugin-check` passes; the
  `startup_timeout_sec` for the now-light server can return to a normal value.

## Adversarial Review

- **A stray `torch` import on the server path silently re-breaks everything**
  (slow start → registration fails again). Mitigation: the `sys.modules` assertion
  test is the guard; treat it as a release gate.
- **Daemon spec derivation is fragile** (wrong tag / env unset → daemon installs a
  mismatched or `latest` build). Mitigation: build bakes the exact `@<ref>` into
  `DOCGRAPH_DAEMON_SPEC`; explicit dev/local fallback; log the resolved spec.
- **Two uvx envs on disk** (server `[vec]` + daemon `[semantic]`, each with its own
  torch/HF cache). Accepted: isolation is the point; document the disk cost.
- **Cold daemon install is still slow** — but now **non-blocking** (tools are up;
  semantic reports `resolving-deps`). This is the intended behavior, not a defect.
- **Semantic query during preparing returns lexical** — a behavior change from
  "block until ready." Intended + documented; the `hint` tells the caller to retry.
- **Forced-daemon mode** must still not block registration. Mitigation: the daemon
  launch is always background; forced mode only changes whether semantic *ops* error
  vs degrade, not whether tools register.
- **Backward compatibility:** existing installs pinned `[semantic]` keep working
  (the server can still run under `[semantic]`; it just also works under `[vec]`).
  The daemon-spawn change is internal. Old plugin manifests (pinned `[semantic]`,
  no `DOCGRAPH_DAEMON_SPEC`) fall back to the `docgraph-mcp[semantic]` default.

## Resolution

_To be completed when implemented._
