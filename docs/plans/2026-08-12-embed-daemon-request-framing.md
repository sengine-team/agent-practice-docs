---
Status: active
Owner: docgraph
Created: 2026-08-12
Last verified: 2026-08-12
Kind: plan
Level: I1
---

# Embed Daemon Request Framing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep the daemon's 1 MiB request boundary while making large document embedding calls batch safely and oversized-frame errors close cleanly.

**Architecture:** Add one exact outbound-frame encoder and a byte-aware document batcher in `embed_daemon.py`. Route daemon-mode document embedding through that batcher, keep protocol v3, and make the server discard a bounded oversized-frame remainder within its original read deadline before sending the error.

**Tech Stack:** Python 3.13, Unix domain sockets, newline-delimited JSON, pytest, Ruff, BasedPyright, uv.

---

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-08-12
- **Audience:** how-to
- **Read when:** implementing or reviewing bounded embed-daemon request batching.
- **Search terms:** embed_documents batch, MAX_REQUEST_BYTES, request frame, oversized drain, protocol v3
- **Relates to:** [Bound and Batch Embed Daemon Requests](../specs/2026-08-12-embed-daemon-request-framing.md)
- **Evidence:** `src/docgraph/embed.py`, `src/docgraph/embed_daemon.py`, `src/docgraph/hybrid.py`, `tests/test_embed.py`, `tests/test_embed_daemon.py`, `tests/test_embed_daemon_cross_container.py`, `tests/test_hybrid.py`

## Goal

Ship docgraph-mcp 0.9.4 with exact, byte-aware document request batching and
bounded oversized-frame draining. The rollout must restore hybrid indexing for
the observed 1,492-chunk repository. It must not change protocol v3,
connect-only ownership, UID 1000 trust, GPU access, shared-gpu, shared-ai-cache,
or the 300-second model unload policy.

## Architecture

`embed_daemon.py` will own wire framing. It already owns JSON encoding,
the nonce, recovery, and socket limits. `embed.py` will call one new batched
document transport function and keep final vector validation. The server reader
will retain at most 1 MiB and discard at most another 1 MiB under the same
deadline.

No new module or wire operation is needed. Repeated protocol-v3
`embed_documents` requests work with the deployed owner and preserve rollout
compatibility.

## Tech Stack

- **Language / runtime:** Python 3.13
- **Transport:** Unix domain sockets with newline-delimited JSON
- **Semantic stack:** sqlite-vec, sentence-transformers, Torch, CUDA
- **Test harness:** pytest with real socket threads and focused fakes at the transport boundary
- **Verification:** Ruff, BasedPyright, full serial pytest, docgraph strict check, live connect-only hybrid search

## Global Constraints

- Follow red-green TDD for every production change.
- Keep `MAX_REQUEST_BYTES = 1_048_576` and `PROTOCOL_VERSION = "3"`.
- Count the exact encoded frame, including JSON escaping, UTF-8 bytes, nonce,
  and newline.
- Never return partial vectors from a failed multi-batch call.
- Preserve the existing one-restart recovery rule for one logical document call.
- Never spawn a daemon in connect-only mode.
- Preserve unrelated work and the named pre-release stash in the default checkout.
- Use the isolated `fix/embed-request-framing` worktree.
- Run full suites serially.
- Merge and push directly. Do not create a pull request.

---

## Task 1 — Drain oversized frames before closing

**Files:**
- modified: `tests/test_embed_daemon.py`
- modified: `src/docgraph/embed_daemon.py`
- referenced: `docs/specs/2026-08-12-embed-daemon-request-framing.md`

**Interfaces:**
- in: one socket frame, `MAX_REQUEST_BYTES`, and the existing absolute read deadline
- out: the existing `embedding daemon message too large` error after a bounded discard

**Steps:**

- [ ] Add a failing regression beside `test_serve_drops_oversized_requests`.
  Send a complete frame whose length is between one and two configured limits.
  Repeat the exchange enough times to expose the close race. Require a JSON
  error every time:

```python
@pytest.mark.parametrize("_attempt", range(20))
def test_serve_returns_error_after_draining_oversized_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _attempt: int,
) -> None:
    path = tmp_path / f"oversized-{_attempt}.sock"
    monkeypatch.setattr(embed_daemon, "MAX_REQUEST_BYTES", 32)
    thread = threading.Thread(
        target=lambda: embed_daemon.serve(path, idle_ttl_sec=0.05),
    )
    thread.start()
    deadline = time.monotonic() + 1.0
    while not embed_daemon._can_connect(path):
        assert time.monotonic() < deadline
        time.sleep(0.01)

    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(1.0)
        client.connect(str(path))
        client.sendall(b'{"op":"' + b"x" * 40 + b'"}\n')
        response = json.loads(client.recv(4096).decode("utf-8"))
    finally:
        client.close()
    thread.join(timeout=1.0)

    assert response["ok"] is False
    assert "too large" in response["error"]
```

- [ ] Run the new regression before implementation:

```bash
make test-single TEST='tests/test_embed_daemon.py::test_serve_returns_error_after_draining_oversized_request'
```

Expected: at least one parametrized case fails with `ConnectionResetError` on
the unfixed implementation.

- [ ] Extend `_read_line_limited` with a keyword-only
  `discard_after_limit: int = 0`. Keep one absolute deadline. Stop appending
  after `max_bytes` and discard without storing. Raise `ValueError` after
  consuming a newline. The total read must never exceed
  `max_bytes + discard_after_limit`.

```python
def _read_line_limited(
    conn: socket.socket,
    *,
    max_bytes: int,
    timeout_sec: float,
    discard_after_limit: int = 0,
) -> bytes:
    deadline = time.monotonic() + timeout_sec
    chunks: list[bytes] = []
    total = 0
    oversized = False
    total_limit = max_bytes + discard_after_limit
    while True:
        remaining_timeout = deadline - time.monotonic()
        if remaining_timeout <= 0:
            raise TimeoutError("embedding daemon message read timed out")
        conn.settimeout(remaining_timeout)
        remaining = total_limit - total
        if remaining <= 0:
            raise ValueError("embedding daemon message too large")
        chunk = conn.recv(min(4096, remaining))
        if not chunk:
            if oversized:
                raise ValueError("embedding daemon message too large")
            return b"".join(chunks)
        total += len(chunk)
        if not oversized:
            chunks.append(chunk)
            oversized = total > max_bytes
            if oversized:
                chunks.clear()
        if b"\n" in chunk:
            if oversized:
                raise ValueError("embedding daemon message too large")
            line = b"".join(chunks)
            line, _separator, _rest = line.partition(b"\n")
            return line
```

- [ ] Pass `discard_after_limit=MAX_REQUEST_BYTES` only on the server request
  read. Leave response reads at the default zero discard.

- [ ] Add one bounded-negative test. Send more than twice the configured limit
  without a newline. Assert the server thread finishes and never invokes
  `_handle_request`. Do not require an error response after the allowance ends.

- [ ] Run the focused reader and server tests:

```bash
make test-k K='read_line_limited or oversized_request or stalled_client'
```

Expected: all selected tests pass.

- [ ] Commit the server fix:

```bash
git add src/docgraph/embed_daemon.py tests/test_embed_daemon.py
git commit -m "fix(embed-daemon): drain oversized request frames"
```

---

## Task 2 — Batch document requests by exact encoded bytes

**Files:**
- modified: `tests/test_embed_daemon.py`
- modified: `src/docgraph/embed_daemon.py`
- referenced: `src/docgraph/embed.py`

**Interfaces:**
- in: ordered document texts and the current daemon nonce
- out: ordered protocol-v3 batches, each no larger than `MAX_REQUEST_BYTES`

**Steps:**

- [ ] Add failing tests for exact frame encoding and partitioning. Cover an
  aggregate split, JSON escaping, non-ASCII input, an exact boundary, and one
  individually oversized text. Capture every outbound frame through a fake
  `_request_once`. Assert that its encoded bytes fit.

```python
def test_request_document_embeddings_splits_exact_encoded_frames(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "embed.sock"
    monkeypatch.setattr(embed_daemon, "socket_path", lambda: path)
    monkeypatch.setattr(embed_daemon, "ensure_daemon", lambda _path: None)
    monkeypatch.setattr(
        embed_daemon,
        "_read_metadata",
        lambda _path: _loader_metadata(path, nonce="secret"),
    )
    monkeypatch.setattr(embed_daemon, "MAX_REQUEST_BYTES", 100)
    frames: list[bytes] = []

    def fake_request_once(
        _path: Path,
        message: dict[str, object],
        *,
        nonce: str | None = None,
        timeout_sec: float = embed_daemon.CLIENT_REQUEST_TIMEOUT_SEC,
    ) -> object:
        del timeout_sec
        frame = embed_daemon._encode_request(message, nonce=nonce)
        frames.append(frame)
        texts = cast("list[str]", message["texts"])
        return [[float(ord(text[0]))] for text in texts]

    monkeypatch.setattr(embed_daemon, "_request_once", fake_request_once)
    result = embed_daemon.request_document_embeddings(
        ["plain" * 6, 'quote"slash\\', "é" * 8, "tail" * 6]
    )

    assert result is not None
    assert len(frames) > 1
    assert all(len(frame) <= embed_daemon.MAX_REQUEST_BYTES for frame in frames)
    assert result == [
        [float(ord("p"))],
        [float(ord("q"))],
        [float(ord("é"))],
        [float(ord("t"))],
    ]
```

- [ ] Run the aggregate test and confirm it fails because
  `request_document_embeddings` and `_encode_request` do not exist:

```bash
make test-single TEST='tests/test_embed_daemon.py::test_request_document_embeddings_splits_exact_encoded_frames'
```

- [ ] Add `DaemonRequestTooLargeError(ValueError)` and one encoder used for both
  sizing and sending:

```python
class DaemonRequestTooLargeError(ValueError):
    """An outbound daemon frame cannot fit within the protocol request bound."""


def _encode_request(message: JsonObject, *, nonce: str | None) -> bytes:
    outbound = dict(message)
    if nonce is not None:
        outbound["nonce"] = nonce
    return json.dumps(outbound).encode("utf-8") + b"\n"
```

- [ ] Make `_request_once` call `_encode_request` once. Raise
  `DaemonRequestTooLargeError` before `connect()` when the frame exceeds
  `MAX_REQUEST_BYTES`.

- [ ] Add a linear-time `_document_request_batches`. Compute the empty-frame
  overhead once. Encode each text once with the same JSON settings. Add the exact
  `", "` list separator, and verify each final frame through `_encode_request`.
  Raise this message for one oversized text:

```python
raise DaemonRequestTooLargeError(
    f"embedding daemon document at index {index} needs {candidate_size} bytes; "
    f"maximum request is {MAX_REQUEST_BYTES} bytes"
)
```

- [ ] Add `request_document_embeddings(texts)`. Ensure the daemon, read its nonce,
  plan batches, call `_request_once` in order, and concatenate list results. On a
  dead socket, allow one `ensure_daemon` recovery for the logical call. Read the
  new nonce, then re-plan the failed and remaining texts before retrying. On an
  alive but failed socket, raise `DaemonBusyError`. Return `None` for an empty or
  malformed daemon result. Never return completed partial vectors.

- [ ] Add tests that prove:

  - no socket connect occurs for one oversized document;
  - the error includes zero-based position and exact byte count;
  - a replacement nonce causes remaining texts to be re-planned;
  - a later `None` result returns `None`, not completed vectors;
  - a connectable failed socket raises `DaemonBusyError`;
  - a dead socket receives only one recovery attempt.

- [ ] Run the exact batching workset:

```bash
make test-k K='request_document_embeddings or encode_request or document_request_batches'
```

Expected: all selected tests pass.

- [ ] Run the Python static gate before committing:

```bash
make lint-check
make format-check
make typecheck
```

Expected: Ruff and BasedPyright pass without suppressions.

- [ ] Commit the transport batching:

```bash
git add src/docgraph/embed_daemon.py tests/test_embed_daemon.py
git commit -m "feat(embed-daemon): batch document request frames"
```

---

## Task 3 — Route semantic indexing through batched transport

**Files:**
- modified: `tests/test_embed.py`
- modified: `src/docgraph/embed.py`
- modified: `tests/test_embed_daemon_cross_container.py`
- modified: `tests/test_hybrid.py`

**Interfaces:**
- in: `embed_daemon.request_document_embeddings(texts)`
- out: the existing `embed.embed_documents(texts)` vector contract

**Steps:**

- [ ] Add a failing daemon-mode test. It must forbid the old single request and
  return two batched vectors from the new helper:

```python
def test_daemon_embed_documents_uses_batched_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import docgraph.embed as m
    from docgraph import embed_daemon

    _enter_daemon_mode(monkeypatch)
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(
        embed_daemon,
        "request",
        lambda _op, _payload: pytest.fail("single-frame request must not be used"),
    )
    monkeypatch.setattr(
        embed_daemon,
        "request_document_embeddings",
        lambda texts: [[0.0] * m.DIM for _text in texts],
    )

    result = m.embed_documents(["first", "second"])

    assert result is not None
    assert len(result) == 2
```

- [ ] Run it and confirm red because `embed_documents` still calls
  `embed_daemon.request("embed_documents", ...)`.

- [ ] Replace that one call with
  `embed_daemon.request_document_embeddings(texts)`. Keep the existing exception
  wrapper, empty-result handling, and `_coerce_daemon_vectors` validation.

- [ ] Change `_handle_daemon_failure` so its message includes `str(exc)`. Record
  that complete message through `record_serving_fallback()` before automatic mode
  returns. In forced mode, raise `SemanticDaemonError` with the same complete
  message and preserve the original exception as its cause:

```python
def _handle_daemon_failure(action: str, exc: Exception) -> None:
    message = f"semantic daemon request failed during {action}: {exc}"
    logger.warning("embed: %s", message)
    record_serving_fallback(message)
    if _daemon_mode_explicitly_forced():
        raise SemanticDaemonError(message) from exc
```

- [ ] Add forced and automatic mode tests for an individually oversized text.
  Forced mode must raise `SemanticDaemonError` containing its index and byte size.
  Automatic mode must return `None` and store the same details in
  `last_serving_fallback()`.

- [ ] Extend the real cross-container test. Set a low request limit and submit
  texts whose aggregate exceeds it. Assert that all vectors return. Keep `Popen`
  forbidden while `DOCGRAPH_EMBED_CONNECT_ONLY=1`.

- [ ] Add a hybrid regression that builds enough chunks to force multiple daemon
  frames through the real stubbed socket. Assert that the bound backend remains
  `HybridBackend`. Assert that `chunk_meta` and `chunks_vec` contain the full,
  equal count.

- [ ] Run the focused integration workset:

```bash
make test-k K='daemon_embed_documents or shared_daemon_single_load or request_frame or hybrid'
```

Expected: all selected tests pass.

- [ ] Run Ruff and BasedPyright, then commit:

```bash
make lint-check
make format-check
make typecheck
git add src/docgraph/embed.py tests/test_embed.py tests/test_embed_daemon_cross_container.py tests/test_hybrid.py
git commit -m "fix(embed): use bounded daemon document batches"
```

---

## Task 4 — Record the shipped transport contract

**Files:**
- modified: `docs/architecture/retrieval-semantic.md`
- modified: `docs/context/current-state.md`
- modified: `docs/context/intent-map.md`
- modified: `docs/specs/2026-08-12-embed-daemon-request-framing.md`
- modified: `docs/plans/2026-08-12-embed-daemon-request-framing.md`

**Interfaces:**
- in: verified product behavior and test evidence
- out: current architecture and lifecycle truth

**Steps:**

- [ ] Update Retrieval and Semantic Stack with the 1 MiB retained-frame limit,
  exact client batching, one logical recovery attempt, 2 MiB total server read
  ceiling, and protocol-v3 compatibility.

- [ ] Change the current-state release line to 0.9.4. Record the live large-repo
  hybrid proof only after it passes.

- [ ] Change the intent-map framing item from `accepted` to `shipped`. Retire this
  plan after all code, review, and verification steps pass. Keep the accepted spec
  as the durable decision record. Add final evidence to its Resolution.

- [ ] Run the docgraph postflight once:

```bash
uv run docgraph reindex --repo .
uv run docgraph check --strict --repo . --summary
git diff --check
```

Expected: no blocking docgraph issue and no whitespace error.

- [ ] Commit the architecture and lifecycle truth:

```bash
git add docs/architecture/retrieval-semantic.md docs/context/current-state.md \
  docs/context/intent-map.md docs/specs/2026-08-12-embed-daemon-request-framing.md \
  docs/plans/2026-08-12-embed-daemon-request-framing.md
git commit -m "docs: record bounded daemon request framing"
```

---

## Task 5 — Review, verify, and release 0.9.4

**Files:**
- modified: `pyproject.toml`
- modified: `uv.lock`
- modified: `.claude-plugin/plugin.json`
- modified: `.codex-plugin/plugin.json`
- verified: every source, test, and documentation path changed above

**Interfaces:**
- in: reviewed green implementation
- out: commit on `main`, signed or annotated `v0.9.4` tag, and published wheel

**Steps:**

- [ ] Run the mandatory Python review after the focused static and test gates.
  Give one Python reviewer the changed source and tests, the accepted spec, this
  plan, and gate output. Require review of behavioral correctness, failure paths,
  compatibility, data integrity, and performance. Fix every confirmed finding.
  Rerun the affected focused tests and static gates.

- [ ] Bump all release metadata from 0.9.3 to 0.9.4 and refresh `uv.lock`:

```bash
uv lock
```

- [ ] Commit the release metadata before the clean-tree gate:

```bash
git add pyproject.toml uv.lock .claude-plugin/plugin.json .codex-plugin/plugin.json
git commit -m "chore(release): 0.9.4"
```

- [ ] Push the candidate branch without creating a pull request. Then record its
  full commit:

```bash
git push -u origin fix/embed-request-framing
candidate_commit="$(git rev-parse HEAD)"
```

The pushed branch makes the candidate commit available to the repo-ref install
check while remote `main` and `v0.9.4` still point at the last release.

- [ ] Run the exact full release gate serially against the pushed candidate
  commit, rather than the not-yet-created tag:

```bash
make lint-check
make format-check
make typecheck
make test
make plugin-check
DOCGRAPH_REPO_REF="$candidate_commit" make release-check
```

Expected: Ruff passes, BasedPyright reports zero errors, the full pytest suite
passes, plugin artifacts validate, and the release source check passes.

- [ ] Build the wheel and verify its metadata:

```bash
make build
unzip -p dist/docgraph_mcp-0.9.4-py3-none-any.whl '*/METADATA' | sed -n '1,12p'
sha256sum dist/docgraph_mcp-0.9.4-py3-none-any.whl
```

Expected: metadata reports `Version: 0.9.4`; record the SHA-256.

- [ ] Fast-forward remote `main` directly to the verified candidate. Push the
  release tag without a pull request:

```bash
git push origin HEAD:main
git tag -a v0.9.4 -m 'docgraph-mcp 0.9.4'
git push origin v0.9.4
```

Verify both remote refs dereference to the release commit.

---

## Task 6 — Roll out and prove large-repository hybrid search

**Files:**
- modified in Shared Devtools: `shell/docgraph/docgraph-pins.sh`
- modified as required by Shared Devtools tests: docgraph install documentation and tests
- no expected Machine Configuration source change
- runtime-only: owner environment, shared wheel, host client image, host and container plugins

**Interfaces:**
- in: published v0.9.4 tag, wheel SHA, and released commit
- out: one v0.9.4 owner and v0.9.4 connect-only clients using hybrid search

**Steps:**

- [ ] Publish the base wheel from the released owner checkout into
  `/cache/shared-ai/docgraph-dist` with `install.sh --publish-wheel`. Verify the
  filename, metadata, and SHA-256 before changing fleet pins.

- [ ] In an isolated Shared Devtools worktree, update `DOCGRAPH_REF`,
  `DOCGRAPH_COMMIT`, `DOCGRAPH_VERSION`, and `DOCGRAPH_WHEEL_SHA256` to 0.9.4.
  Update only tests or architecture text that asserts the former pin. Run:

```bash
bash shell/docgraph/test-install-docgraph.bash
bash shell/docgraph/test-install-host-client-image.bash
bash shell/test-setup-plugins.bash
bash test-all.bash
```

Expected: every shell suite, 180 or more Python tests, Ruff, and BasedPyright pass.

- [ ] Commit, push the isolated Shared Devtools branch, and fast-forward remote
  `master` directly. Do not create a pull request and do not reset its dirty
  default checkout.

- [ ] Rebuild and promote `docgraph-client:current` through
  `shell/docgraph/install-host-client-image.sh`. Verify image labels record 0.9.4,
  the release commit, and the wheel SHA.

- [ ] Reinstall the host bridge and active container plugins from the 0.9.4
  release. Preserve any current-session compatibility shim until that session
  ends.

- [ ] Stop the owner daemon only through `docgraph embed-daemon stop`. Let the
  active systemd user supervisor warm the replacement. Do not delete the socket
  manually. Verify a new PID, package 0.9.4, `ready`, `cuda:0`, `shared-gpu`, UID
  1000, shared-ai-cache, one owner, and `DOCGRAPH_EMBED_MODEL_IDLE_SEC=300`.

- [ ] Resolve all running bridge containers by immutable image ID. Stop only
  bridges on an older docgraph image. Keep unrelated containers and every 0.9.4
  bridge running.

- [ ] Run a connect-only status check and a small search. Require
  `semantic_search_backend=hybrid`, `semantic_mode=daemon`,
  `semantic_connect_only=true`, and a real `HybridBackend` search.

- [ ] Rebuild the observed large repository. It previously emitted a
  1,637,395-byte request. Require all 1,492 chunks to embed through multiple
  frames, no `BrokenPipeError`, full vector counts, `HybridBackend`, and a
  successful semantic search. Confirm that daemon `last_embed_age_sec` resets.

- [ ] Send independent reviewers to validate runtime, repository gates, release
  artifacts, plugins, owner invariants, old bridge removal, and remaining
  session-only cleanup. Report changed files, exact verification output, stopped
  containers, preserved work, and any remaining host action.

## Execution order

Execute Tasks 1 through 6 in order. Task 1 fixes the server race before Task 2
adds client batching. Task 3 integrates the new transport. Task 4 records only
verified behavior. Task 5 releases only after all gates and review pass. Task 6
updates fleet pins only after the released wheel exists and its SHA is known.
