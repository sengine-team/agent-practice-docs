---
Status: implemented
Owner: docgraph
Created: 2026-08-09
Last verified: 2026-08-09
Kind: plan
Level: I1
---

# Configured Semantic Search Status Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make CLI and MCP status report the default search path's semantic
configuration without probing or loading the semantic runtime.

**Architecture:** Add one torch-free environment reader to `docgraph.embed` and
merge its five-field payload into both status surfaces. Preserve every existing
backend and health field, then document the difference between configured intent
and observed runtime state.

**Tech Stack:** Python 3.13, Typer, FastMCP, pytest, Ruff, BasedPyright, Make.

---

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** I1
- **Last verified:** 2026-08-09
- **Audience:** how-to
- **Read when:** implementing configured semantic-search fields in CLI and MCP status.
- **Search terms:** semantic configuration helper, status parity, hybrid configured backend, TDD
- **Relates to:** [Report Configured Semantic Search in Status](../specs/2026-08-09-configured-semantic-search-status.md)
- **Evidence:** `src/docgraph/embed.py`, `src/docgraph/cli.py`, `src/docgraph/server.py`, `tests/test_embed.py`, `tests/test_cli.py`, `tests/test_server.py`

## Goal

Ship five additive status fields that describe configured default-search intent:

```json
{
  "semantic_search_configured": true,
  "semantic_search_backend": "hybrid",
  "semantic_mode": "daemon",
  "semantic_connect_only": true,
  "semantic_device_policy": "auto"
}
```

The implementation must not change search selection, fallback behavior, daemon
ownership, model loading, or existing status fields.

## Architecture

`docgraph.embed.semantic_search_configuration()` will be the only interpreter of
the relevant environment variables. It returns a typed five-field mapping and
does not call `_semantic_mode()`, inspect IPC support, inspect the fallback latch,
or touch the daemon.

CLI `status` and `Tools.status()` will merge that mapping into their normal
payloads. The existing `backend` remains the currently bound backend.
`semantic_search_backend` reports only the default search configuration.

No new module is needed. The behavior belongs beside the existing semantic-mode
and device-policy parsing in `embed.py`.

## Tech Stack

- **Language / runtime:** Python 3.13
- **Public surfaces:** Typer CLI JSON and FastMCP structured tool output
- **Types:** `TypedDict` and `Literal`
- **Test harness:** pytest with `monkeypatch`, `CliRunner`, and existing subprocess guards
- **Repository gates:** `make lint-check`, `make format-check`, `make typecheck`, `make test`
- **Documentation gate:** docgraph reindex plus strict session-baseline check

## Global Constraints

- Follow strict TDD for every production change. Run each new test red before
  writing the implementation that makes it green.
- Keep status torch-free. Do not import Torch or SentenceTransformers, load a
  model, probe a daemon socket, or initialize CUDA.
- Read only environment variables in the new helper. Existing configuration
  warnings may still be logged.
- Do not call `_semantic_mode()` or read `_inproc_fallback_active` from the new
  helper.
- Preserve `backend`, `embeddings_available`, `vector_count`, model metadata,
  `device`, and `semantic_error` meanings.
- Add the same five keys and value types to CLI and MCP normal status payloads.
- Do not add the fields to Markdown-preflight error payloads; those remain error
  responses rather than normal status responses.
- Preserve unrelated dirty work. Stage and commit only task-owned paths. If a
  task-owned path already has unrelated edits, leave the task uncommitted and
  report the overlap.
- Do not bump the package version or rebuild fleet images in this plan.

---

## Execution preflight

- [ ] Inspect `git status --short` and record every pre-existing change.
- [ ] Before the first production edit, change this plan's frontmatter and Agent
  Index status from `draft` to `active`.
- [ ] Reindex after activation and confirm the session-baseline check reports no
  new blocking issue.
- [ ] Do not stage or commit any pre-existing change that this implementation
  does not own.

---

## Task 1 — Add the typed configuration helper with TDD

**Files:**
- modified: `tests/test_embed.py`
- modified: `src/docgraph/embed.py`
- referenced: `docs/specs/2026-08-09-configured-semantic-search-status.md`

**Interfaces:**
- in: `DOCGRAPH_DISABLE_SEMANTIC`, `DOCGRAPH_SEMANTIC_MODE`,
  `DOCGRAPH_EMBED_DAEMON`, `DOCGRAPH_EMBED_CONNECT_ONLY`, and
  `DOCGRAPH_EMBED_DEVICE`
- out: `SemanticSearchConfiguration` from
  `semantic_search_configuration()`

**Steps:**

- [ ] **Step 1: Add failing mapping tests.**

Add these tests near the existing semantic-mode tests in `tests/test_embed.py`:

```python
def _clear_semantic_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DOCGRAPH_DISABLE_SEMANTIC",
        "DOCGRAPH_SEMANTIC_MODE",
        "DOCGRAPH_EMBED_DAEMON",
        "DOCGRAPH_EMBED_CONNECT_ONLY",
        "DOCGRAPH_EMBED_DEVICE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_semantic_search_configuration_defaults_to_hybrid_auto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import docgraph.embed as m

    _clear_semantic_configuration(monkeypatch)

    assert m.semantic_search_configuration() == {
        "semantic_search_configured": True,
        "semantic_search_backend": "hybrid",
        "semantic_mode": "auto",
        "semantic_connect_only": False,
        "semantic_device_policy": "auto",
    }


@pytest.mark.parametrize(
    ("environment", "expected_mode", "expected_backend"),
    [
        (
            {"DOCGRAPH_DISABLE_SEMANTIC": "1", "DOCGRAPH_SEMANTIC_MODE": "daemon"},
            "disabled",
            "lexical",
        ),
        ({"DOCGRAPH_SEMANTIC_MODE": "disabled"}, "disabled", "lexical"),
        ({"DOCGRAPH_SEMANTIC_MODE": " DAEMON "}, "daemon", "hybrid"),
        ({"DOCGRAPH_SEMANTIC_MODE": "INPROC"}, "inproc", "hybrid"),
        ({"DOCGRAPH_SEMANTIC_MODE": "invalid"}, "auto", "hybrid"),
        ({"DOCGRAPH_EMBED_DAEMON": "1"}, "inproc", "hybrid"),
        (
            {"DOCGRAPH_SEMANTIC_MODE": "auto", "DOCGRAPH_EMBED_DAEMON": "1"},
            "inproc",
            "hybrid",
        ),
        (
            {"DOCGRAPH_SEMANTIC_MODE": "invalid", "DOCGRAPH_EMBED_DAEMON": "1"},
            "inproc",
            "hybrid",
        ),
    ],
)
def test_semantic_search_configuration_mode_precedence(
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected_mode: str,
    expected_backend: str,
) -> None:
    import docgraph.embed as m

    _clear_semantic_configuration(monkeypatch)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    result = m.semantic_search_configuration()

    assert result["semantic_mode"] == expected_mode
    assert result["semantic_search_backend"] == expected_backend
    assert result["semantic_search_configured"] is (expected_backend == "hybrid")


@pytest.mark.parametrize(
    ("raw_policy", "expected_policy"),
    [("AUTO", "auto"), ("CUDA", "cuda"), ("cpu", "cpu"), ("invalid", "auto")],
)
def test_semantic_search_configuration_reports_connect_only_and_device_policy(
    monkeypatch: pytest.MonkeyPatch,
    raw_policy: str,
    expected_policy: str,
) -> None:
    import docgraph.embed as m

    _clear_semantic_configuration(monkeypatch)
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "inproc")
    monkeypatch.setenv("DOCGRAPH_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("DOCGRAPH_EMBED_DEVICE", raw_policy)

    result = m.semantic_search_configuration()

    assert result["semantic_search_configured"] is True
    assert result["semantic_search_backend"] == "hybrid"
    assert result["semantic_connect_only"] is True
    assert result["semantic_device_policy"] == expected_policy


def test_semantic_search_configuration_ignores_runtime_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import docgraph.embed as m

    _clear_semantic_configuration(monkeypatch)
    monkeypatch.setattr(m, "_inproc_fallback_active", True)

    def forbidden_ipc_probe() -> bool:
        raise AssertionError("configuration must not inspect daemon IPC")

    monkeypatch.setattr(m, "_daemon_ipc_supported", forbidden_ipc_probe)

    assert m.semantic_search_configuration()["semantic_mode"] == "auto"

    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")
    assert m.semantic_search_configuration()["semantic_mode"] == "daemon"
```

- [ ] **Step 2: Run the helper tests and confirm the red state.**

Run:

```bash
make test-k K='semantic_search_configuration'
```

Expected: FAIL because `docgraph.embed` has no
`semantic_search_configuration` attribute.

- [ ] **Step 3: Add the minimal typed helper.**

In `src/docgraph/embed.py`, add `TypedDict` to the `typing` import and define:

```python
class SemanticSearchConfiguration(TypedDict):
    semantic_search_configured: bool
    semantic_search_backend: Literal["hybrid", "lexical"]
    semantic_mode: Literal["auto", "daemon", "inproc", "disabled"]
    semantic_connect_only: bool
    semantic_device_policy: str


def semantic_search_configuration() -> SemanticSearchConfiguration:
    """Return configured default-search intent without touching semantic runtime state."""
    raw_mode = os.environ.get("DOCGRAPH_SEMANTIC_MODE", "").strip().lower()
    if os.environ.get("DOCGRAPH_DISABLE_SEMANTIC") == "1" or raw_mode == "disabled":
        mode: Literal["auto", "daemon", "inproc", "disabled"] = "disabled"
    elif raw_mode == "daemon":
        mode = "daemon"
    elif raw_mode == "inproc":
        mode = "inproc"
    elif os.environ.get("DOCGRAPH_EMBED_DAEMON") == "1":
        mode = "inproc"
    else:
        mode = "auto"

    configured = mode != "disabled"
    backend: Literal["hybrid", "lexical"] = "hybrid" if configured else "lexical"
    return {
        "semantic_search_configured": configured,
        "semantic_search_backend": backend,
        "semantic_mode": mode,
        "semantic_connect_only": os.environ.get("DOCGRAPH_EMBED_CONNECT_ONLY") == "1",
        "semantic_device_policy": device_policy(),
    }
```

- [ ] **Step 4: Run the helper tests and confirm green.**

Run:

```bash
make test-k K='semantic_search_configuration'
```

Expected: all helper tests PASS with no model load or daemon access.

- [ ] **Step 5: Run the Python gate for this workset.**

Run:

```bash
make lint-check
make format-check
make typecheck
make test-k K='semantic_search_configuration or device_policy'
```

Expected: all four commands PASS. If formatting fails, run `make format`, review
the diff, and rerun the four commands.

- [ ] **Step 6: Commit only the helper work.**

```bash
git add src/docgraph/embed.py tests/test_embed.py
git commit -m "feat: report configured semantic search intent"
```

Expected: one commit containing only the helper and its unit tests. If either
path had unrelated edits before execution, do not commit and record that fact.

---

## Task 2 — Add CLI and MCP status parity with TDD

**Files:**
- modified: `tests/test_cli.py`
- modified: `tests/test_server.py`
- modified: `src/docgraph/cli.py`
- modified: `src/docgraph/server.py`
- referenced: `src/docgraph/embed.py`

**Interfaces:**
- in: `embed.semantic_search_configuration()`
- out: five additive keys in normal CLI and MCP status payloads

**Steps:**

- [ ] **Step 1: Add a failing cross-surface parity test.**

Add this test near the MCP status tests in `tests/test_server.py`:

```python
def test_cli_and_mcp_status_share_semantic_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from typer.testing import CliRunner

    from docgraph.cli import app
    from docgraph.server import build_server

    repo = _repo(tmp_path)
    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")
    monkeypatch.setenv("DOCGRAPH_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("DOCGRAPH_EMBED_DEVICE", "auto")
    expected = {
        "semantic_search_configured": True,
        "semantic_search_backend": "hybrid",
        "semantic_mode": "daemon",
        "semantic_connect_only": True,
        "semantic_device_policy": "auto",
    }

    cli_result = CliRunner().invoke(app, ["status", "--repo", str(repo)])
    assert cli_result.exit_code == 0, cli_result.output
    cli_payload = json_object(json.loads(cli_result.output))
    mcp = build_server(repo)
    mcp_payload = _mcp_object(
        asyncio.run(mcp.call_tool("docgraph_status", {"repo": str(repo)}))
    )

    assert {key: cli_payload[key] for key in expected} == expected
    assert {key: mcp_payload[key] for key in expected} == expected
```

Add this disabled-mode assertion near `test_status_is_torch_free` in
`tests/test_server.py`:

```python
def test_mcp_status_reports_configured_lexical_when_semantic_is_disabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOCGRAPH_DISABLE_SEMANTIC", "1")
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")

    out = json_object(build_tools(_repo(tmp_path)).status())

    assert out["semantic_search_configured"] is False
    assert out["semantic_search_backend"] == "lexical"
    assert out["semantic_mode"] == "disabled"
```

- [ ] **Step 2: Run the two status tests and confirm red.**

Run:

```bash
make test-single TEST='tests/test_server.py::test_cli_and_mcp_status_share_semantic_configuration'
make test-single TEST='tests/test_server.py::test_mcp_status_reports_configured_lexical_when_semantic_is_disabled'
```

Expected: both tests FAIL because normal status payloads do not contain the new
keys.

- [ ] **Step 3: Merge the helper into CLI status.**

In `src/docgraph/cli.py`, change the local import and payload tail to:

```python
    from docgraph import embed, embed_daemon
    from docgraph.checks import list_issues as _list_issues

    issue_count = len(_list_issues(idx))
    info = {
        "node_count": len(idx.graph.nodes),
        "edge_count": len(idx.graph.edges),
        "issue_count": issue_count,
        "reindexed_at": idx.reindexed_at,
        "backend": "lexical",
        "embeddings_available": False,
        "device": None,
        "semantic_error": embed_daemon.read_semantic_error(),
        **embed.semantic_search_configuration(),
    }
```

Update the CLI command docstring to say that `backend` is bound runtime state and
the new fields are configured default-search intent.

- [ ] **Step 4: Merge the helper into MCP status.**

In `src/docgraph/server.py`, add the helper mapping to the normal return payload:

```python
            return {
                "node_count": len(self.index.graph.nodes),
                "edge_count": len(self.index.graph.edges),
                "issue_count": issue_count,
                "reindexed_at": self.index.reindexed_at,
                "backend": backend,
                "embeddings_available": health.embeddings_available,
                "vector_count": health.vector_count,
                "model_id": health.model_id,
                "revision": health.revision,
                "device": embed.model_device(),
                "semantic_error": semantic_error,
                **embed.semantic_search_configuration(),
            }
```

Update both the `Tools.status()` docstring and registered `docgraph_status` tool
description. State that the five fields report configured intent, not daemon
health or proof that a search completed semantically.

- [ ] **Step 5: Run the two status tests and confirm green.**

Run:

```bash
make test-single TEST='tests/test_server.py::test_cli_and_mcp_status_share_semantic_configuration'
make test-single TEST='tests/test_server.py::test_mcp_status_reports_configured_lexical_when_semantic_is_disabled'
```

Expected: both tests PASS.

- [ ] **Step 6: Strengthen the existing inert-status tests.**

Extend the existing CLI and MCP no-Torch tests to assert the new configuration
keys while their fake `torch` and `sentence_transformers` modules remain
unimported. Extend `test_docgraph_status_does_not_invoke_ensure_ready` so
`embed_daemon.daemon_status`, `embed_daemon.loader_status`,
`embed_daemon.ensure_ready`, `embed.ensure_loaded`, `embed.is_available`, and
`embed._semantic_mode` raise `AssertionError` if called.

Add a parametrized regression over `absent`, `unloaded`, `loading`, `ready`, and
`error`. Configure daemon mode plus connect-only for each label. Vary only the
existing marker-health fixture: `None` for the non-error labels and a fixed
message for `error`. Invoke the registered `docgraph_status` tool. Keep the
daemon status, loader status, ensure, availability, and model-load functions
forbidden. Assert that all five configuration fields remain the same hybrid
mapping for every label. This proves configuration output does not depend on an
observed or assumed daemon health state. The existing health fields remain free
to report their own values.

Use this assertion in the MCP test after the forbidden functions are installed:

```python
    out = json_object(tools.status())
    assert out["semantic_search_backend"] == "hybrid"
    assert out["semantic_mode"] == "auto"
```

- [ ] **Step 7: Run the focused CLI and server status suite.**

Run:

```bash
make test-k K='status and (semantic or torch or backend or embeddings or ensure)'
```

Expected: all selected tests PASS. Existing `backend` assertions remain
unchanged.

- [ ] **Step 8: Run the Python gate for the public-surface workset.**

Run:

```bash
make lint-check
make format-check
make typecheck
make test-k K='semantic_search_configuration or status'
```

Expected: all four commands PASS.

- [ ] **Step 9: Commit only the status integration.**

```bash
git add src/docgraph/cli.py src/docgraph/server.py tests/test_cli.py tests/test_server.py
git commit -m "feat: expose semantic search configuration in status"
```

Expected: one commit containing the CLI/MCP integration and regression tests.

---

## Task 3 — Document the public status contract

**Files:**
- modified: `docs/architecture/retrieval-semantic.md`

**Interfaces:**
- in: verified helper and CLI/MCP payload behavior from Tasks 1 and 2
- out: durable architecture truth for the verified fields

**Steps:**

- [ ] **Step 1: Update architecture truth.**

In the `Truthful, inert status` section of
`docs/architecture/retrieval-semantic.md`, add the five configured-search fields
and this distinction:

```text
`semantic_search_backend` reports configured default-search intent.
`backend` reports the backend currently bound to the status process.
`embeddings_available` reports compatible vectors on disk. Configuration
reporting reads environment variables only and never probes or loads the daemon.
```

Update that document's frontmatter and Agent Index `Last verified` values to
`2026-08-09`.

- [ ] **Step 2: Run docgraph verification for the architecture update.**

Run:

```bash
uv run docgraph reindex --repo .
uv run docgraph check --strict --baseline .docgraph/session-baseline.json --repo .
git diff --check
```

Expected: reindex includes the updated docs; the strict baseline command exits
zero with no new blocking issue; `git diff --check` exits zero.

- [ ] **Step 3: Commit the architecture update only when the path is cleanly owned.**

```bash
git add docs/architecture/retrieval-semantic.md
git commit -m "docs: describe configured semantic search status"
```

Expected: one architecture commit. If the file contains unrelated prior work,
leave it uncommitted and report the exact overlap.

---

## Task 4 — Run final gates and live contract checks

**Files:**
- verified: `src/docgraph/embed.py`
- verified: `src/docgraph/cli.py`
- verified: `src/docgraph/server.py`
- verified: `tests/test_embed.py`
- verified: `tests/test_cli.py`
- verified: `tests/test_server.py`
- verified: all documentation changed in Task 3

**Interfaces:**
- in: completed implementation and documentation
- out: acceptance evidence for handoff or merge

**Steps:**

- [ ] **Step 1: Run the complete repository gate serially.**

```bash
make lint-check
make format-check
make typecheck
make test
```

Expected: Ruff lint and formatting checks pass, BasedPyright reports no errors,
and the full pytest suite passes.

- [ ] **Step 2: Verify CLI configuration output directly.**

```bash
DOCGRAPH_SEMANTIC_MODE=daemon \
DOCGRAPH_EMBED_CONNECT_ONLY=1 \
DOCGRAPH_EMBED_DEVICE=auto \
uv run docgraph status --repo . | uv run python -c '
import json, sys
payload = json.load(sys.stdin)
expected = {
    "semantic_search_configured": True,
    "semantic_search_backend": "hybrid",
    "semantic_mode": "daemon",
    "semantic_connect_only": True,
    "semantic_device_policy": "auto",
}
assert {key: payload[key] for key in expected} == expected
print(expected)
'
```

Expected: the command prints the expected five-field mapping and exits zero,
regardless of daemon connection state.

- [ ] **Step 3: Verify MCP configuration output directly.**

```bash
DOCGRAPH_SEMANTIC_MODE=daemon \
DOCGRAPH_EMBED_CONNECT_ONLY=1 \
DOCGRAPH_EMBED_DEVICE=auto \
uv run python - <<'PY'
import asyncio
from pathlib import Path
from docgraph.server import build_server

mcp = build_server(Path("."))
raw = asyncio.run(mcp.call_tool("docgraph_status", {"repo": str(Path(".").resolve())}))
if not isinstance(raw, tuple) or len(raw) != 2 or not isinstance(raw[1], dict):
    raise RuntimeError("unexpected MCP tool result envelope")
payload = raw[1].get("result")
if not isinstance(payload, dict):
    raise RuntimeError("docgraph_status did not return an object")
expected = {
    "semantic_search_configured": True,
    "semantic_search_backend": "hybrid",
    "semantic_mode": "daemon",
    "semantic_connect_only": True,
    "semantic_device_policy": "auto",
}
assert {key: payload[key] for key in expected} == expected
print(expected)
PY
```

Expected: MCP status prints the same mapping and exits zero.

- [ ] **Step 4: Prove disabled configuration remains lexical.**

```bash
DOCGRAPH_DISABLE_SEMANTIC=1 \
DOCGRAPH_SEMANTIC_MODE=daemon \
uv run docgraph status --repo . | uv run python -c '
import json, sys
payload = json.load(sys.stdin)
assert payload["semantic_search_configured"] is False
assert payload["semantic_search_backend"] == "lexical"
assert payload["semantic_mode"] == "disabled"
print("disabled configuration is lexical")
'
```

Expected: the command prints `disabled configuration is lexical` and exits
zero.

- [ ] **Step 5: Request read-only implementation review.**

Give one Python reviewer the changed Python and test paths, this plan, the
governing spec, and all gate output. Require review of correctness, strict typing,
CLI/MCP compatibility, no-side-effect behavior, negative cases, and test quality.
Fix verified findings, rerun the affected focused tests, then rerun Step 1.

- [ ] **Step 6: Record shipped lifecycle truth after code and review gates pass.**

Update `docs/context/current-state.md` with the verified CLI/MCP field names and
no-side-effect boundary. Change the intent-map item from `accepted` to `shipped`.
Add the final focused and full-gate evidence to the governing spec Resolution.
Keep its accepted decision record intact and route its lifecycle through
docgraph policy.

Change this plan's frontmatter and Agent Index status from `active` to `retired`.
Use the context-curator workflow, then run:

```bash
uv run docgraph reindex --repo .
uv run docgraph check --strict --baseline .docgraph/session-baseline.json --repo .
git diff --check
git status --short --branch
```

Expected: docgraph reports no new blocking issue, whitespace validation passes,
and status lists only intended changes. Commit these lifecycle documents only
when every path is cleanly owned by this work.

- [ ] **Step 7: Record final evidence without pushing or rebuilding images.**

Report changed files, red-green test evidence, full gate output, CLI/MCP live
payloads, docgraph result, review disposition, and any uncommitted overlap. Do not
push, release, or rebuild the fleet client image unless the owner requests that
separate deployment work.

### Completion record

Tasks 1 through 4 were executed, and the verified status contract was promoted
to the retrieval and semantic architecture document. Ruff lint and format
checks passed, BasedPyright reported no errors, and the clean serial full suite
recorded 1,121 passed and 3 skipped. The sole inherited
`tests/test_dogfood.py::test_dogfood_check_clean` failure came from the unrelated
MCP consolidation draft. Live CLI and registered MCP status returned the same
`true`/`hybrid`/`daemon`/`true`/`auto` configuration, while explicitly disabled
CLI status returned `false`/`lexical`/`disabled`. Final Python review reported no
findings, final contract review found the implementation spec compliant, and
the strict docgraph session-baseline check reported no new issue. This
implemented plan is ready for the `doc-retirer` lifecycle step.
