# Single Semantic Model Daemon Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** C1
- **Owner:** docgraph
- **Last_Verified:** 2026-06-25
- **Search_Terms:** semantic daemon, implementation plan, CUDA memory, embedding broker

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ensure new docgraph processes share one semantic model broker and stop read-only commands from loading CUDA embeddings.

**Architecture:** Read-only CLI and MCP paths build lexical indexes or read files directly. Semantic embedding calls route through `docgraph.embed_daemon` in default daemon mode, with `DOCGRAPH_SEMANTIC_MODE=inproc` preserving the existing in-process loader for explicit tests and fallback. The daemon owns the model, listens on a per-user/model/device Unix socket, serializes embedding requests, and exits after an idle timeout.

**Tech Stack:** Python stdlib Unix sockets, `fcntl` file locks, subprocess daemon spawning, existing `docgraph.embed`, pytest, Typer CLI tests, MCP server unit tests.

---

## File Structure

- Modify `src/docgraph/cli.py`: make read-only graph commands pass `semantic=False`.
- Modify `src/docgraph/server.py`: build lifecycle/read-only MCP indexes lexically by default; allow `find_docs` to promote to semantic when needed.
- Modify `src/docgraph/embed.py`: add semantic mode selection and route public embedding functions to the daemon client in default mode.
- Create `src/docgraph/embed_daemon.py`: daemon protocol, socket path, lock path, client request helpers, process spawn, idle monitor.
- Modify `tests/test_cli.py`: prove read-only commands avoid semantic indexing.
- Modify `tests/test_server.py`: prove MCP startup/read-only tools avoid eager semantic indexing.
- Create `tests/test_embed_daemon.py`: prove socket keying, lock-protected daemon reuse, protocol calls, and idle exit behavior using fake model hooks.

---

### Task 1: Read-Only CLI Commands Stay Lexical

**Files:**
- Modify: `tests/test_cli.py`
- Modify: `src/docgraph/cli.py`

- [ ] **Step 1: Write failing tests**

Add tests that patch `docgraph.cli.build_index` and assert `show`, `neighbors`, and `graph` pass `semantic=False`:

```python
def test_read_only_graph_commands_do_not_request_semantic_index(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    calls: list[bool] = []
    original = cli.build_index

    def wrapped(repo_root, config, db_path, *, semantic=True):
        calls.append(semantic)
        return original(repo_root, config, db_path, semantic=semantic)

    monkeypatch.setattr(cli, "build_index", wrapped)

    for args in (
        ["show", "docs/a.md", "--repo", str(repo)],
        ["neighbors", "docs/a.md", "--repo", str(repo)],
        ["graph", "--repo", str(repo)],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output

    assert calls == [False, False, False]
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest -q tests/test_cli.py::test_read_only_graph_commands_do_not_request_semantic_index`

Expected: fail because commands currently call `_load(repo)` with default `semantic=True`.

- [ ] **Step 3: Implement minimal fix**

Change CLI read-only commands:

```python
idx = _load(repo, semantic=False)
```

- [ ] **Step 4: Verify task**

Run: `uv run pytest -q tests/test_cli.py::test_read_only_graph_commands_do_not_request_semantic_index`

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/cli.py tests/test_cli.py
git commit -m "fix(cli): keep read-only commands lexical"
```

### Task 2: MCP Startup And Read-Only Tools Stay Lexical

**Files:**
- Modify: `tests/test_server.py`
- Modify: `src/docgraph/server.py`

- [ ] **Step 1: Write failing tests**

Add a server test that patches `docgraph.server.build_index`, calls `status`, `get_doc`, `list_issues_tool`, and `doc_neighbors`, and asserts all build calls use `semantic=False`.

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest -q tests/test_server.py::test_read_only_mcp_tools_do_not_request_semantic_index`

Expected: fail because `build_tools()` currently calls `build_index()` with default semantic mode.

- [ ] **Step 3: Implement minimal fix**

Make `build_tools(repo, semantic=False)` default lexical. Add `Tools.ensure_semantic()` that rebuilds with `semantic=True` only from `find_docs` when embeddings are available.

- [ ] **Step 4: Verify task**

Run: `uv run pytest -q tests/test_server.py::test_read_only_mcp_tools_do_not_request_semantic_index tests/test_server.py::test_find_and_get_doc`

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/server.py tests/test_server.py
git commit -m "fix(mcp): avoid eager semantic index on startup"
```

### Task 3: Daemon Client And Protocol

**Files:**
- Create: `tests/test_embed_daemon.py`
- Create: `src/docgraph/embed_daemon.py`
- Modify: `src/docgraph/embed.py`

- [ ] **Step 1: Write failing tests**

Add tests for socket path stability, lock-protected spawn reuse, JSON request handling, and idle timeout. Use fake embedding functions so tests never load torch.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest -q tests/test_embed_daemon.py`

Expected: fail because `docgraph.embed_daemon` does not exist.

- [ ] **Step 3: Implement daemon module**

Create `embed_daemon.py` with:

```python
def socket_path() -> Path: ...
def request(op: str, payload: dict[str, object]) -> object | None: ...
def serve(socket_path: Path, idle_ttl_sec: float) -> int: ...
def main() -> int: ...
```

Use newline-delimited JSON over a Unix socket. Use `fcntl.flock` on an adjacent lock path before spawning the daemon. Use `subprocess.Popen(..., start_new_session=True)` and set `DOCGRAPH_SEMANTIC_MODE=inproc` plus `DOCGRAPH_EMBED_DAEMON=1` in the daemon environment.

- [ ] **Step 4: Wire `embed.py`**

Default to daemon mode unless disabled or explicitly `inproc`. Keep `DOCGRAPH_DISABLE_SEMANTIC=1` as the strongest override.

- [ ] **Step 5: Verify task**

Run: `uv run pytest -q tests/test_embed_daemon.py tests/test_embed.py::test_disable_semantic_env_disables_embeddings_before_optional_imports`

- [ ] **Step 6: Commit**

```bash
git add src/docgraph/embed.py src/docgraph/embed_daemon.py tests/test_embed_daemon.py
git commit -m "feat(embed): route semantic calls through singleton daemon"
```

### Task 4: Verification And Dogfood

**Files:**
- Modify only if verification exposes a bug in the feature files above.

- [ ] **Step 1: Run focused test set**

```bash
uv run pytest -q tests/test_cli.py tests/test_server.py tests/test_embed.py tests/test_embed_daemon.py tests/test_hybrid.py tests/test_hybrid_incremental.py
```

- [ ] **Step 2: Run full verification**

```bash
uv run pytest -q
uv run ruff check .
uv run basedpyright
make pre-commit-check
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph check --strict --repo .
```

- [ ] **Step 3: GPU process sanity check**

Run `nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader,nounits` after semantic dogfood. Expected: no duplicate long-lived docgraph CLI model holders; at most one daemon process for the configured socket key.

- [ ] **Step 4: Commit final fixes**

```bash
git status --short
git commit -m "fix(embed): address singleton daemon verification findings"
```
