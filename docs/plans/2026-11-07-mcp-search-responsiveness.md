---
Status: implemented
Owner: agent:codex
Created: 2026-11-07
Last verified: 2026-12-28
Kind: plan
Level: I1
---

# Keep MCP search responsive

Current MCP search uses the 10-second overall deadline with time reserved for lexical fallback. The fresh-process probes below belong to the original patch. See the [MCP contract](../architecture/mcp-cli-parity.md) for the current result envelope.

> **For agentic workers:** Use the Python implementation workflow and run the project gate before review.

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** I1
- **Last verified:** 2026-12-28
- **Read when:** implementing or validating bounded MCP search.
- **Search terms:** MCP search, deadline, cancellation, event loop, lexical fallback
- **Relates to:** [Read surface](../architecture/read-surface.md)
- **Evidence:** `src/agent_practice_docs/interfaces/mcp/document_tools.py`, `src/agent_practice_docs/index/store/hybrid.py`, `src/agent_practice_docs/semantic/daemon.py`

## Goal

Keep MCP status and cancellation responsive during slow search. Return lexical results with an explicit degradation reason when semantic work exceeds one interactive deadline. The owner approved this approach in the conversation on November 7, 2026.

## Architecture

Move blocking search work off the MCP event loop. Carry one deadline through semantic indexing and daemon requests. Apply this deadline to MCP search only; preserve existing CLI search behavior.

The default MCP search deadline is 10 seconds, including admission and initial index construction. Reserve 20% of the total budget for current lexical fallback, capped at one second. Semantic work gets the remaining time. The default split is nine seconds for semantic work and one second for fallback. A 0.3-second test budget splits into 0.24 seconds and 0.06 seconds.

Preserve incremental embedding reuse, result filters, and healthy hybrid results. Admit one search worker per canonical repository until that worker exits.

Run the seven other index handlers off the event loop too. Their lock waits cannot block search cancellation.

SQLite table creation, statements, and commits use the same remaining budget. When its deadline interrupts a transaction, roll it back. Restore the connection's prior timeout for later unbudgeted calls.

During rebuilds, status reads one immutable reference containing the previously published graph and semantic health. It marks any busy index operation with `operation_in_progress`. It adds `refresh_in_progress` for rebuilds.

If another request is constructing the first index in that repository, status returns `initializing` instead of waiting for counts that do not exist yet. Separate initialization locks keep work in one repository from delaying status in another.

**Spec:** the approved approach in this conversation, scoped to MCP responsiveness. The [earlier investigation](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md) supplies historical context, not proof of the current stall's cause.

### Approaches

Moving search to a thread alone restores the event loop, but leaves long requests and lock waits. The approved approach also bounds semantic work and provides lexical fallback. Moving indexing to a separate background service would require a larger lifecycle change and is deferred.

## Tech Stack

- Python, MCP SDK, SQLite, and the existing embedding daemon.
- pytest, Ruff, and basedpyright through the project Makefile and existing environment.

## Global Constraints

- Keep stored embeddings and reuse unchanged document vectors.
- Preserve current result views, filters, freshness checks, and non-deadline error handling.
- Never publish an incomplete replacement index as a successful build.
- Keep the installed runtime and configuration unchanged.
- This patch does not establish the cause of the earlier session stall. A fresh installed MCP connection completed the same search in 0.91 seconds with healthy hybrid retrieval.

## Review Focus

Check shared locks, canceled callers, repeated timeouts, partial vector writes, unavailable daemons, and query filters. A lexical timeout response must carry actual filtered results and a concrete degradation reason.

Fallback results must reflect current repository files, including edits, additions, and deletions. Refresh the lexical index before returning those results. If that refresh cannot complete, report an explicit incomplete refresh rather than presenting old results as current. Status may show the last published index while labeling a refresh in progress.

An in-process model call may not stop immediately when its caller cancels. Keep its repository admission held until it exits. The MCP response deadline still applies, and repeated requests must not create more workers for that repository.

## Task 1 — Bound search without blocking MCP

**Files:**
- Modify: `src/agent_practice_docs/server.py` and the deadline boundaries it calls in the embedding and indexing modules.
- Add: `src/agent_practice_docs/search_budget.py` and `src/agent_practice_docs/sqlite_budget.py` with dedicated tests.
- Modify: `src/agent_practice_docs/index/store/backend.py` and `src/agent_practice_docs/index/store/db_health.py` to respect SQLite wait budgets.
- Add or extend: scoped MCP, embedding, and indexing tests.

**Interfaces:**
- Input: existing MCP search parameters and current repository state.
- Output: the existing retrieval envelope, with explicit lexical degradation on deadline expiry.

**Steps:**
- [x] Write and run failing regressions for event-loop responsiveness and daemon deadline boundaries. Add coverage for fallback and cancellation.
- [x] Implement bounded blocking work while preserving incremental vectors and healthy search.
- [x] Run lint, formatting, types, and scoped tests.
- [x] Run an independent source review and resolve material findings.

## Task 2 — Verify the full behavior

**Files:**
- Inspect: existing MCP launchers and the resulting source diff.
- Update: this plan and the authored context only as supported by final evidence.

**Interfaces:**
- Input: the tested source patch.
- Output: reproducible test results and a fresh MCP probe from source.

**Steps:**
- [x] Run the complete test suite with fixture locations suited to its existing path assumptions.
- [x] Verify healthy hybrid search and slow-daemon behavior through fresh MCP processes.
- [x] Run the final agent-practice-docs integrity check and leave the patch reviewable.

## Fresh MCP probe results

A fresh source process searched a small invented fixture through the real shared CPU owner in 0.261 seconds. It reported healthy hybrid retrieval.

A second source process used an absent owner with a 60-second connection wait and a 0.3-second MCP search deadline. It returned the current fixture document through lexical retrieval in 0.245 seconds, with a deadline degradation reason. Concurrent status returned in 0.007 seconds and reported `refresh_in_progress: true`.

A same-process recovery probe used a one-second MCP budget. With the owner absent, search returned the fixture through lexical retrieval in 0.805 seconds. A fixture-only tool then pointed that child process at the real shared CPU owner. The next search in that same process returned healthy hybrid results in 0.323 seconds.

These probes exercised the source through MCP stdio. They did not replace the installed runtime or establish the cause of the original session stall.

## Test results

The Makefile lint, import sorting, formatting, and type checks pass. The affected backend, embedding, indexing, SQLite, and budget tests passed 366 tests with two opt-in semantic skips.

The complete suite passed 1,570 tests with three opt-in semantic skips across two serial groups.

The server, server-writing, and writing-content files passed 183 tests with fixtures under `/var/tmp`. The remaining files passed 1,387 tests with a short fixture path under `/tmp`.

The split avoids existing environmental assumptions. `/tmp/.git` breaks fixtures that must be outside Git. Two memory tests require `/tmp` in error text. Long paths exceed Unix socket limits.

A worktree-local link to the existing environment keeps the plugin validator's entry-point path inside the checkout. No dependencies were installed or upgraded.

One broader run failed two daemon tests. `test_build_index_semantic_recovers_via_daemon_shared_model` failed at startup. `test_idle_unload_writes_only_the_actual_custom_socket_status` failed at a ready/unloaded assertion. Both passed in isolated reruns on this patch and unchanged main. The final broader rerun passed. Their relationship to this patch remains unproven.

The independent source review ended with no actionable findings. The patch bounds SQLite waits, keeps status snapshots consistent, and isolates cold initialization by repository.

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
