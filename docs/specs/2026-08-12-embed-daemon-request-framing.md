---
Status: retired
Owner: docgraph
Created: 2026-08-12
Last verified: 2026-08-12
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: docs/architecture/retrieval-semantic.md
Disposition: Implemented and released in v0.9.4; retained as the accepted design record.
---

# Bound and Batch Embed Daemon Requests

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** C1
- **Last verified:** 2026-08-12
- **Audience:** reference
- **Read when:** changing embed-daemon request framing, document embedding batches, or oversized-frame handling.
- **Search terms:** MAX_REQUEST_BYTES, embed_documents batching, oversized frame, BrokenPipeError, connection reset
- **Relates to:** [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md)
- **Current truth:** [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md)
- **Evidence:** `src/docgraph/embed.py`, `src/docgraph/embed_daemon.py`, `src/docgraph/hybrid.py`, `tests/test_embed.py`, `tests/test_embed_daemon.py`, `tests/test_embed_daemon_cross_container.py`

## Problem

Large semantic index builds can exceed the daemon's request limit even when every
document is valid. One observed build produced 1,492 chunks and a 1,637,395-byte
JSON request, including the nonce. The daemon accepts at most 1,048,576 bytes, so
the request exceeded the limit by 588,819 bytes. The server closed while the
client was still sending. The repository then fell back instead of building a
hybrid index.

The limit is a required safety boundary. The daemon reads one newline-delimited
JSON frame into memory. An unbounded frame could consume unbounded memory and
hold the single-process server indefinitely. Raising the limit would move the
failure to a larger repository and weaken that boundary.

Oversized-frame rejection also has a response race. The server reads one byte
past the limit, sends a JSON error, and closes while unread request bytes remain.
Linux can reset the connection and discard the response. The client then sees a
connection reset instead of the intended error.

## Goals

- Keep the 1,048,576-byte request limit.
- Split document embedding into valid frames before sending.
- Size frames from their exact UTF-8 JSON bytes, including the current nonce and
  trailing newline.
- Preserve input order and return exactly one vector per input text.
- Preserve connect-only ownership, UID checks, retry behavior, and protocol v3.
- Return a clear failure when one text cannot fit in a request.
- Make normal oversized-frame errors observable without an intermittent reset.

## Non-goals

- Raise or remove `MAX_REQUEST_BYTES`.
- Change model token batching inside the daemon.
- Add streaming, compression, a binary protocol, or concurrent daemon requests.
- Change vector dimensions, chunking, search fusion, or SQLite schema.
- Let connect-only clients start a daemon.

## Design

The client will partition `embed_documents` inputs by encoded frame size. Each
batch will remain an ordinary protocol-v3 `embed_documents` request. Old and new
v3 peers will therefore remain compatible in either rollout order.

### One encoder defines frame size

One helper in `embed_daemon.py` will serialize an outbound message exactly as the
socket writes it: JSON, UTF-8 bytes, and one trailing newline. Both the size check
and `_request_once` will use those bytes. This avoids character-count estimates
that fail for Unicode, escaping, or nonce overhead.

The document helper will first ensure the daemon is reachable, then read its
current nonce. The batch builder will add texts in order until the next text
would exceed `MAX_REQUEST_BYTES`. It will then send the current batch and begin
another. No embed frame will be sent until its exact encoded bytes pass the limit.

If a dead socket triggers the existing single recovery attempt, the helper will
ensure the daemon again and read the replacement nonce. It will re-plan the
failed and remaining texts with that nonce. It will keep vectors from batches
that completed before the disconnect, but it will return no vectors unless every
remaining batch also succeeds. A single text that cannot fit will raise a daemon
request-size error before that embed frame opens a socket.

### Each batch keeps existing recovery behavior

The document request helper will reuse the current daemon request path for every
batch. Each call will keep connect-only refusal, socket ownership checks, peer
UID verification, one restart attempt for a dead owner socket, and busy-daemon
error classification. Results will be concatenated in request order and
validated against the original input count by `embed.py`.

The helper will not spawn work in a connect-only client. `ensure_daemon()` keeps
that existing restriction.

### Oversized frames are drained within bounds

The server will stop storing bytes after a request exceeds
`MAX_REQUEST_BYTES`. It will continue discarding within the original
`SERVER_READ_TIMEOUT_SEC` deadline until it sees the newline or has read another
`MAX_REQUEST_BYTES`. The overflow byte will count toward that second allowance.
The server will therefore read at most `2 * MAX_REQUEST_BYTES` bytes from one
frame. If it reaches the newline, it will send the existing JSON `message too
large` response after consuming the whole frame. The clean close will prevent
Linux from replacing that response with a reset.

The discard path will not buffer discarded bytes. A sender that exceeds the
discard allowance or deadline still gets disconnected. This keeps memory, time,
and total accepted input bounded.

## Error handling

One individually oversized text will fail before its embed frame is sent. Its
error will include its zero-based input position and encoded request size.
The `SemanticDaemonError` raised in forced daemon mode must retain both values.
The automatic-mode fallback record must also retain both values before it degrades under the existing policy.

If any batch returns no result or malformed vectors, the complete document
embedding call will fail. Partial vectors will never be returned to the indexer,
so it cannot write an incomplete semantic index.

A raw oversized frame that ends within the discard allowance will receive the
existing JSON error. A frame that never ends, exceeds the allowance, or misses
the deadline will be closed without further work.

## Testing

- A low request limit splits an aggregate request into multiple real daemon
  requests and preserves vector order.
- UTF-8 and JSON escaping are counted from encoded bytes, not characters.
- One text larger than the limit fails before sending an embed frame.
- A failed later batch returns no partial result.
- A connect-only cross-container client batches without spawning another owner.
- A large hybrid rebuild produces `HybridBackend` with every chunk vector stored.
- The existing raw oversized-request test becomes deterministic and still checks
  the JSON error.
- A sender that exceeds the discard allowance remains bounded.

## Adversarial Review

Counting only text bytes would miss JSON syntax, escaping, Unicode encoding, the
operation name, nonce, and newline. The design therefore sizes the exact outbound
frame.

Batching by a fixed document count would fail on repositories with fewer but
larger chunks. The design batches by bytes instead.

Returning vectors from completed batches after a later failure would let the
indexer associate incomplete data with the full chunk list. The design fails the
whole call and returns no partial result.

Draining without a byte and time bound would replace one denial-of-service path
with another. The design bounds both and discards without storing.

Changing protocol version would split new clients from the deployed owner even
though repeated protocol-v3 operations already express the required behavior.
The design keeps protocol v3.

## Resolution

Accepted by the owner on 2026-08-12. Keep the 1 MiB server boundary, batch exact
encoded client frames below it, preserve protocol v3, and drain rejected frames
only within fixed byte and time bounds.

The implementation completed on 2026-08-12. `embed_daemon.py` now owns exact
encoding, byte-aware document batching, one-call recovery, and bounded server
draining. `embed.py` routes document indexing through that transport and keeps
the complete-result validation contract.

Focused socket and hybrid tests pass. The full serial suite passes with 1,158
tests and 3 expected semantic skips. Ruff and BasedPyright are clean.

Version 0.9.4 was released from commit
`6dd9e1d285ff8817863b796a0d67555cd4ab57fb`. The live household MCP proof rebuilt
113 documents into 1,502 chunks and stored all 1,502 vectors. The MCP server
reported `HybridBackend` with semantic data available. The shared owner answered
on `cuda:0`. Its embed activity age reset after the build.

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/specs/2026-08-12-embed-daemon-request-framing.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
evidence: docs/architecture/retrieval-semantic.md
-->
