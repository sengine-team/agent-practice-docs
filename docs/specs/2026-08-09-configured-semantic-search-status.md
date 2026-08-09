---
Status: implemented
Owner: docgraph
Created: 2026-08-09
Last verified: 2026-08-09
Kind: spec
Level: C1
Supersedes: N/A
---

# Report Configured Semantic Search in Status

## Agent Index

- **Kind:** spec
- **Status:** implemented
- **Level:** C1
- **Last verified:** 2026-08-09
- **Audience:** reference
- **Read when:** changing CLI or MCP status fields that describe semantic search configuration.
- **Search terms:** semantic search configured, expected backend, hybrid status, CLI MCP parity
- **Relates to:** [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md)
- **Implementation plan:** [Configured Semantic Search Status](../plans/2026-08-09-configured-semantic-search-status.md)
- **Evidence:** `src/docgraph/cli.py`, `src/docgraph/server.py`, `src/docgraph/embed.py`, `tests/test_cli.py`, `tests/test_server.py`

## Problem

`docgraph status` and the MCP `docgraph_status` tool do not clearly report how
the default search path is configured. They must report that configuration, not
only the backend bound to the status process. Their existing `backend` field
reports that currently bound backend. CLI status
always builds a lexical backend, and a cold MCP server can also remain lexical
until a search. As a result, `backend: "lexical"` is easy to misread as a decision
to disable semantic search.

The existing `embeddings_available` field answers a different question. It says
whether compatible vectors exist on disk. It does not describe whether searches
are configured to request hybrid retrieval.

Clients need configuration truth, not a prediction that a future model load,
daemon connection, or GPU operation will succeed.

## Goals

- Report whether the default search path is configured to request semantic
  retrieval.
- Report the configured search backend as `hybrid` or `lexical`.
- Expose the configured semantic mode, connect-only setting, and device policy.
- Keep the five new CLI and MCP configuration fields consistent.
- Preserve the current side-effect-free status contract: no model load, daemon
  start, daemon probe, socket cleanup, or GPU initialization.
- Preserve every existing status field and its meaning.

## Non-goals

- Predict whether a model load or CUDA operation will succeed.
- Claim that the current status process has a hybrid backend bound.
- Report daemon reachability, loader state, or model residency. The semantic
  daemon status tools already own those health questions.
- Change search fallback, connect-only behavior, daemon supervision, or model
  lifecycle policy.
- Require CUDA for semantic search. CPU semantic search remains a valid
  configuration.

## Design

CLI and MCP status will add the same five fields:

```json
{
  "semantic_search_configured": true,
  "semantic_search_backend": "hybrid",
  "semantic_mode": "daemon",
  "semantic_connect_only": true,
  "semantic_device_policy": "auto"
}
```

The fields describe that process's default search request. They do not describe
the backend currently bound to status or depend on daemon health.

### Configuration mapping

`semantic_search_configured` is `false` only when
`DOCGRAPH_DISABLE_SEMANTIC=1` explicitly disables semantic search or when the
configured semantic mode is `disabled`. Otherwise, it is `true`.

`semantic_search_backend` comes from that boolean. It is `hybrid` when semantic
search is configured and `lexical` when semantic search is disabled. This field
reports intent. Under the existing fallback rules, a later runtime failure can
still make an individual search fall back to lexical.

`semantic_mode` reports configured intent, not runtime state. Its values are
`auto`, `daemon`, `inproc`, or `disabled`.

`semantic_connect_only` reports whether `DOCGRAPH_EMBED_CONNECT_ONLY=1`.

`semantic_device_policy` reports the normalized `auto`, `cuda`, or `cpu` policy
already returned by `embed.device_policy()`.

The helper trims surrounding whitespace and lowercases
`DOCGRAPH_SEMANTIC_MODE` before it applies this precedence:

1. `DOCGRAPH_DISABLE_SEMANTIC=1` reports `disabled`.
2. `DOCGRAPH_SEMANTIC_MODE=disabled` also reports `disabled`.
3. Explicit `daemon` or `inproc` reports that value.
4. An empty, `auto`, or unrecognized mode reports `inproc` when the legacy
   `DOCGRAPH_EMBED_DAEMON=1` process marker is set. Otherwise it reports `auto`.

This mapping does not call the runtime `_semantic_mode()` selector. It does not
inspect daemon IPC support or read the process-local in-process fallback latch.
Forced daemon mode therefore remains configured as `daemon` on an unsupported
platform. The existing runtime health and error paths report that it cannot run.
A process that fell back from auto mode still reports its original configured
intent.

CUDA availability does not change the configuration result. A process configured
for semantic search reports `hybrid`. The device policy and runtime health
surfaces explain where and whether the work can run. In the shared deployment, a
connect-only client reports `hybrid`, `daemon`, `true`, and `auto` even while the
owner model is `unloaded` or the socket is temporarily unreachable.

### One shared configuration helper

`docgraph.embed` will expose one torch-free helper that returns the five fields.
Both CLI and MCP status will merge its result into their payloads. One shared
helper prevents the two public surfaces from interpreting environment variables
differently.

The helper reads only environment variables. It must not inspect platform IPC
support, read the process fallback latch, import semantic dependencies, open the
daemon socket, read daemon metadata, load a model, or mutate filesystem state.

### Existing fields keep their meanings

The existing `backend` field remains actual process state. The existing
`embeddings_available`, `vector_count`, model metadata, device, and
`semantic_error` fields remain disk or runtime health evidence.

Consumers can therefore distinguish three facts:

- `semantic_search_backend`: configured search intent.
- `backend`: the backend currently bound to the status process.
- `embeddings_available`: compatible semantic index data on disk.

## Error handling

Status must still return configuration fields when the daemon is absent,
unloaded, loading, or failed. It does not probe those states.

An unknown semantic mode reports `auto`, unless the legacy daemon-process marker
selects `inproc`. An unknown device policy remains `auto` after the existing
warning. Explicit semantic disablement takes precedence over every other
semantic setting.

Configuration reporting must not introduce a new status failure. The helper
must remain torch-free and perform no filesystem, network, daemon, or GPU I/O.
Existing configuration warnings may still be logged.

## Testing

- CLI and MCP status return identical configuration fields for the same environment.
- Default daemon configuration reports semantic search as configured with a `hybrid` backend.
- `DOCGRAPH_EMBED_CONNECT_ONLY=1` reports connect-only without changing the
  configured backend.
- `DOCGRAPH_DISABLE_SEMANTIC=1` and semantic mode `disabled` report `lexical`.
- `inproc` with `cpu`, `cuda`, and `auto` policies remains configured for
  `hybrid` search.
- Empty, `auto`, and invalid mode values follow the specified configuration
  mapping, including the legacy daemon-process marker.
- Forced daemon configuration on a platform without daemon IPC still reports
  configured mode `daemon` without raising.
- A process-local in-process fallback latch does not rewrite the configured mode.
- Daemon absence and `unloaded`, `loading`, `ready`, and `error` fixtures do not
  change the configuration fields.
- Status does not call daemon status, daemon ensure, semantic availability, or
  model-loading functions.
- The no-Torch-import subprocess tests continue to pass.
- Existing `backend` and `embeddings_available` assertions remain unchanged.

## Adversarial Review

- **Stage:** Design plus post-implementation.
- **Source:** Owner clarification, two substantive plan reviewers, per-task
  specification and quality reviewers, and two final whole-change reviewers.
- **Accepted findings:** Expanded precedence, device, and daemon-state coverage;
  added registered MCP tests; clarified that exactly the five configuration
  fields are intent while `semantic_error` is runtime health; and used distinct
  inert health fixtures.
- **Residual risks:** A configured hybrid path can still fall back lexically at
  runtime. Health tools remain authoritative for readiness. No new
  implementation finding remains.

The new configured backend could be mistaken for proof that a particular search
completed semantically. The explicit `semantic_search_backend` name and the
preserved actual `backend` field keep intent separate from observed process
state. Tool and CLI descriptions must state this distinction.

Probing `loader-status` would answer a health question and make the result change
with connection state. It is rejected because the requested value is
configuration. It would also weaken the existing inert status contract.

CUDA detection is not part of this field. A connect-only client may have no GPU
device while its shared owner uses CUDA. Semantic retrieval also works on CPU.
Device policy and daemon health remain separate evidence.

Removing or renaming existing fields would break consumers. This design only adds
fields and keeps their value types stable.

## Resolution

Accepted by the owner on 2026-08-09 after written design review confirmed the
field names, mapping, and no-side-effect boundary.

Implementation evidence recorded on 2026-08-09:

- Commits `06611d9` and `d27b245` added the typed helper and exposed it through
  `src/docgraph/embed.py`, `src/docgraph/cli.py`, and `src/docgraph/server.py`.
  Commits `5cf43cb` and `861fc93` clarified field meanings and strengthened the
  runtime-health fixtures. Commit `42c400f` promoted the verified contract into
  `docs/architecture/retrieval-semantic.md`.
- The public intent contract contains exactly five fields:
  `semantic_search_configured`, `semantic_search_backend`, `semantic_mode`,
  `semantic_connect_only`, and `semantic_device_policy`. `semantic_error`
  remains runtime-health evidence.
- Focused tests in `tests/test_embed.py`, `tests/test_cli.py`, and
  `tests/test_server.py` cover configuration precedence, device policy,
  daemon-state independence, inert status behavior, CLI/MCP parity, registered
  MCP invocation, and explicit disablement.
- Ruff lint and format checks passed, and BasedPyright reported no errors. The
  clean serial full suite recorded 1,121 passed and 3 skipped. The sole inherited
  `tests/test_dogfood.py::test_dogfood_check_clean` failure came from the
  unrelated MCP consolidation draft.
- Live CLI and registered MCP status both returned
  `true`/`hybrid`/`daemon`/`true`/`auto`. Explicitly disabled CLI status returned
  `false`/`lexical`/`disabled`.
- The final Python review reported no findings, and the final contract review
  found the implementation spec compliant. The strict docgraph session-baseline
  check reported no new issue.
