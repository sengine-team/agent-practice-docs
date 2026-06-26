---
Status: implemented
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: C1
---

# Semantic Serving Diagnosability & Backend-Truth Fix — Design

## Agent Index

- **Kind:** spec
- **Status:** implemented
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** fixing `docgraph_status` reporting `embeddings_available:false`
  while vectors exist on disk, semantic search falling back to lexical, the
  status tool tearing down the hybrid backend, swallowed semantic errors, or the
  leaked embed-daemon zombie.
- **Search terms:** semantic fallback, embeddings_available false, hardcoded
  lexical status, ensure_lexical_fresh teardown, degenerate fusion, flat 0.5
  score, semantic_error null, zombie daemon reap, hybrid backend truth.
- **Relates to:** [semantic-search-falls-back-to-lexical issue](../issues/2026-06-26-semantic-search-falls-back-to-lexical.md);
  [docgraph engine architecture](../architecture/docgraph-engine.md) § Retrieval
  & semantic stack.
- **Evidence:** src/docgraph/server.py; src/docgraph/indexer.py;
  src/docgraph/hybrid.py; src/docgraph/embed.py; src/docgraph/embed_daemon.py.

## Problem

The [issue](../issues/2026-06-26-semantic-search-falls-back-to-lexical.md) reports
that semantic search silently falls back to lexical despite 283 valid `bge-m3`
vectors on disk: `docgraph_status` shows `backend:"lexical"`,
`embeddings_available:false`, `semantic_error:null`, and a zero-lexical-overlap
query returns five hits all tied at `≈0.49999999891932745`.

Static investigation of the serving path establishes that **the issue's headline
diagnosis is partly an artifact of a blind health surface**, and uncovers two
defects the issue did not name. The corrected root-cause picture:

### A. `docgraph_status` is hardcoded blind (CERTAIN)

`Tools.status()` (`src/docgraph/server.py:241-264`) returns **literal constants**:

```python
"backend": "lexical",
"embeddings_available": False,
"device": None,
"semantic_error": semantic_error,   # only this is read (from a marker file)
```

These three fields never reflect the live backend (`self.index.backend`, which may
be a `HybridBackend`). So `embeddings_available:false` is **not evidence the
vectors are unused** — it is a constant. The issue's "core contradiction" table
(status says no embeddings; disk has 283) is substantially this reporting bug. The
only health surface is blind by construction, which is also *why the failure was
invisible* until a discrimination query was run by hand.

### B. `docgraph_status` actively tears the hybrid backend down (CERTAIN)

`status()` calls `self._ensure_lexical_fresh()` (`server.py:150-156`) before
returning:

```python
def _ensure_lexical_fresh(self) -> None:
    if not self.semantic and current_mtimes(...) == self.index.mtimes:
        return
    with self._lock:
        if self.semantic or current_mtimes(...) != self.index.mtimes:
            self.index = build_index(self.repo, ..., semantic=False)   # downgrade
            self.semantic = False
```

When `self.semantic` is `True`, **every `docgraph_status` call rebuilds the index
with `semantic=False`**, replacing the live `HybridBackend` with
`SqliteFtsBackend` and latching `self.semantic=False`. The next `find_docs`
(`server.py:171`, `_ensure_fresh(semantic=True)`) rebuilds hybrid again. The
status tool is not a passive reader — it is actively anti-semantic, and it
thrashes the backend on every health check. The intent (a "lexical health summary
without importing semantic dependencies") is sound, but the implementation
achieves it by *destroying* semantic state rather than *reporting* it.

### C. Server-side semantic errors are swallowed, never surfaced (CERTAIN)

The fallbacks in `HybridBackend._search_locked` (`hybrid.py:329-354`) and `embed`
(`embed.py`) `logger.warning(...)` then silently return BM25 results.
`docgraph_status.semantic_error` only echoes the **daemon's** persisted marker
(`embed_daemon.read_semantic_error()`), written by the daemon process — it never
captures a fallback raised in the **server** process. `reindex`'s `warnings` count
is `sum(len(n.parse_warnings) ...)` (`server.py:368`) — purely doc-parse warnings,
never semantic. So a serving-path failure reads as perfectly healthy. (Issue
defect #2.)

### D. The flat `≈0.5` score is the hybrid-fusion degenerate signature, NOT lexical (HYPOTHESIS — runtime-confirmed in Stage 2)

A zero-lexical-overlap query through `SqliteFtsBackend.search` (`backend.py:76-89`)
returns **zero** rows (`docs MATCH` with no term hit) — pure-lexical could not
produce five hits. Five hits can only come from `HybridBackend._search_locked`'s
fusion path with BM25 empty. With `bm25_dict` empty, every `bm25_norm = 0`; the
score reduces to `score = 0.5 · vec_norm` (`hybrid.py:412-416`). For all five to
print the **identical 17-digit float** `0.49999999891932745`, every `vec_norm`
must be exactly equal — which, with `vec_norm = (s − vec_min)/(vec_max − vec_min +
_EPS)` and `_EPS = 1e-9`, requires all five raw cosine similarities `s` to be
**exactly equal**. Solving `0.49999999891932745 = 0.5 · s/(s + 1e-9)` pins the
shared similarity at **s ≈ 0.463** (the spec's earlier "vec_norm ≈ 1" is the
*normalized* value, not the raw sim). An *exactly* uniform cosine similarity
across semantically-varied documents is the fingerprint of a **constant /
degenerate query embedding** (or identical stored vectors) — **the vector path is
RUNNING but `embed_query` is returning a degenerate vector.** This is materially
different from "served lexically." It must be confirmed at runtime (Stage 2) by
inspecting the actual `embed_query` output before any ranking fix; it is
explicitly a hypothesis, not a settled cause.

**Severity note (do not under-rate the serving defect):** whether retrieval is
degenerate-hybrid (D) or a true lexical fallback, semantic ranking is *dead either
way* — the same user-visible severity. The reframing does **not** downgrade the
serving defect to "mere diagnosability." Observability (A/B/C) and the confirmed
serving fix (D) are **co-primary**. Observability is sequenced first only because
it is the prerequisite to *correctly diagnose and target* the serving fix.

### E. Embed daemon is never reaped → zombie (CERTAIN)

`embed_daemon.ensure_daemon` spawns the daemon with `subprocess.Popen(...)`
(`embed_daemon.py:222-229`) as a discarded local; the server keeps no handle,
installs no `SIGCHLD` handler, and `os.waitpid` runs only inside explicit
stop/kill (`_pid_has_exited`, `embed_daemon.py:1006-1021`). On idle-TTL self-exit
nothing reaps it → `State: Z`. (Issue defect #5.)

### F. `reindex(semantic=true)`'s 258 ms is inconclusive, not proof of a no-op (REFRAME)

`HybridBackend._index_locked` (`hybrid.py:161-294`) re-embeds only **changed**
chunks (body-hash diff). With nothing changed, an incremental hybrid rebuild does
zero embedding work — so 258 ms / `warnings:0` is consistent with the *correct*
incremental hybrid fast path. **But it is equally consistent with the
lexical-fallback build**: if `is_available(load=True)` returns `False` at reindex
time, `build_index` selects `SqliteFtsBackend` (`indexer.py:404`) — also fast,
also `warnings:0`, embeddings genuinely untouched. **Timing alone cannot
distinguish the two**; both the issue's "no-op" and a naive "expected fast path"
claim are unprovable without backend introspection the system currently lacks.
That introspection is exactly what D1/D3 add: the reindex result must report which
backend was selected. (Issue defect #4, reframed.)

### Root cause, stated plainly

There are **two co-primary defects**. (1) A **diagnosability hole**: the health
surface is hardcoded-blind (A), actively destructive (B), and error-swallowing
(C), which made the real serving issue invisible *and* led the issue to
over-conclude "served lexically." (2) A **degenerate serving path** (D): the
vector path most likely runs but `embed_query` returns a degenerate vector, so
ranking is dead. The serving defect is not subordinate to observability — it is
just not *diagnosable* until observability exists.

**Important caveat (not all of the contradiction is a bug):** the server is
constructed lexical (`build_tools(...)` defaults `semantic=False`,
`server.py:388-392,410`) and only becomes hybrid on the first *search*. So the
issue's step-1 `docgraph_status` ran on a legitimately-lexical cold server — a
truthful status would *still* say `backend:"lexical"` there. What is wrong is that
it also says `embeddings_available:false` while 283 vectors sit on disk. The fix
therefore reports two distinct truths: the **bound backend** (honestly "lexical"
on a cold server) and **embeddings-on-disk** (true whenever vectors exist),
derived from the DB, not from the backend object.

The fix is **observability-first**: make the truth visible (from the DB, not the
backend type) and non-destructive (no torch import, no daemon spawn, no teardown
in status), use it to confirm D vs a real lexical fallback, then fix the confirmed
serving defect; reap the zombie throughout.

## Goals

1. **Truthful status (co-primary).** `docgraph_status` reports the bound
   `backend` (`"hybrid"` | `"lexical"`, honest — may be lexical on a cold server)
   **and** `embeddings_available` / `vector_count` / `model_id` / `revision`
   derived from the **on-disk index DB** (`vec_meta` + `chunk_meta`, both regular
   tables — readable without the `sqlite_vec` extension and without torch), plus a
   best-effort torch-free `device` (may be `None`).
2. **Inert status.** `docgraph_status` must never import torch, never spawn or
   poll the daemon, and never rebuild or downgrade the semantic backend on an
   unchanged corpus. Reading health must not mutate serving state.
3. **No silent semantic failure.** A server-process serving fallback to lexical
   populates `docgraph_status.semantic_error` (reusing/extending the existing
   `embed.last_semantic_error()` channel) and surfaces a `semantic_warning` +
   selected `semantic_backend` in the `reindex` result. Health can never again
   read green while serving is degraded.
4. **Confirm then fix the serving defect (D, co-primary).** Use the new
   observability to determine whether retrieval is degenerate-hybrid (degenerate
   `embed_query` output) or a true lexical fallback, then fix the confirmed cause.
   No ranking change ships before runtime evidence.
5. **Reap the daemon.** No zombie after idle-TTL exit, without racing asyncio's
   own child watcher.

## Non-goals

- Changing fusion weights/`_ALPHA` or the retrieval algorithm beyond the specific
  confirmed defect in Goal 4 (no speculative ranking rewrite).
- Importing torch into the status path, or otherwise weakening the
  no-ML-dependency invariant of the lexical/health surface.
- Forcing `DOCGRAPH_SEMANTIC_MODE=daemon` as a workaround. The fix must work in
  the default (unset) mode the issue ran under.
- Changing the install-time prewarm or dependency resolution (issue confirms both
  work).

## Design

### D1 — DB-derived semantic-index health (NOT backend-object-derived)

The truth source must be the **on-disk index DB**, independent of which backend
object happens to be bound — otherwise a cold/lexical-bound server (the common
case at status time) would delegate to `SqliteFtsBackend`'s hardcoded
"no embeddings" answer and **reproduce the exact contradiction** (283 vectors on
disk, status says `false`). `chunk_meta` and `vec_meta` are **regular SQLite
tables** (not the `vec0` virtual table — `hybrid.py:86-96`), so they are readable
from a plain, short-lived read-only `sqlite3` connection — **no `sqlite_vec`
extension, no torch**.

```
# new module-level helper (e.g. src/docgraph/db_health.py)
@dataclass(frozen=True)
class SemanticHealth:
    embeddings_available: bool   # vec_meta row present AND chunk_meta count > 0
    vector_count: int            # SELECT COUNT(*) FROM chunk_meta (regular table)
    model_id: str | None         # from vec_meta
    revision: str | None         # from vec_meta

def read_semantic_index_health(db_path: Path) -> SemanticHealth: ...
```

- Opens `db_path` read-only; if `vec_meta`/`chunk_meta` are absent or empty →
  `(False, 0, None, None)`. Any sqlite error → same degraded tuple (exception-safe;
  never raises into status).
- `embeddings_available = vec_meta row exists AND vector_count > 0`, additionally
  gated on `vec_meta.model_id == embed.MODEL_ID` (a module constant — no torch) so
  a stale-model index reads unavailable.
- **Backend-object-independent**: reports the same truth whether the live backend
  is `HybridBackend` or `SqliteFtsBackend`. This is the single most important
  correction from adversarial review — the contradiction is fixed only by reading
  the DB, never by asking the bound backend.

### D2 — `status()` reports truth and stays inert

- `backend`: report the **bound** backend honestly via
  `type(self.index.backend).__name__` → `"hybrid"` | `"lexical"`. On a cold server
  this is truthfully `"lexical"` — not a lie, and exactly the signal an operator
  needs ("vectors exist on disk but the live backend hasn't loaded them yet").
- `embeddings_available` / `vector_count` / `model_id` / `revision`: from
  `read_semantic_index_health(self.db)` (D1) — DB-derived, torch-free,
  extension-free.
- `device`: best-effort only. `embed.model_device()` returns `_STATE.daemon_device`,
  populated **only** by a prior `is_available(load=True)`, so it is often `None` or
  stale; report it as-is and treat it as non-load-bearing. Status must **never**
  call `is_available(load=True)`.
- **Fix the teardown (B)** — replace `_ensure_lexical_fresh` with
  `_ensure_graph_fresh`, removing the destructive `self.semantic or …` clause:

  ```python
  def _ensure_graph_fresh(self) -> None:
      # Unchanged corpus → DO NOT touch the backend (preserves a live HybridBackend,
      # stays torch-free, never spawns). A real edit rebuilds lexical — identical to
      # the existing _ensure_fresh(semantic=False) that show/graph/check already use
      # (torch-free; a doc edit downgrades to lexical only until the next search).
      if current_mtimes(self.repo, self.index.config) == self.index.mtimes:
          return
      with self._lock:
          if current_mtimes(self.repo, self.index.config) != self.index.mtimes:
              self.index = build_index(self.repo, self.index.config, self.db, semantic=False)
              self.semantic = False
  ```

  Removing the `self.semantic or …` clause is the whole fix for B: an unchanged
  corpus no longer rebuilds, so a live hybrid backend survives a status call, and
  status never imports torch or spawns the daemon. `embeddings_available` stays
  *true* even after an edit-driven lexical refresh because it is read from disk.
  `_ensure_lexical_fresh` is removed; it has no other caller (only `status` at
  `server.py:252`).
- `semantic_error`: prefer the in-process serving fallback (D3) over the daemon
  marker, because `embed_daemon.read_semantic_error` **self-heals stale markers to
  `None`** after the idle-TTL (`embed_daemon.py:162-163`) — a marker-only status
  would go green again 300 s after a real failure.

### D3 — Capture server-side fallback, surface it

- **Reuse the existing channel, don't reinvent it.** `embed.last_semantic_error()`
  / `_set_last_semantic_error()` already exist (`embed.py:191-198`) but capture only
  *load* errors. Add a sibling pair `record_serving_fallback(msg)` /
  `last_serving_fallback()` (process-local). **Clear at entry, set on exception:**
  `_search_locked` calls `record_serving_fallback(None)` once at the top, so every
  clean path (including the `qvec is None`, empty-knn, and empty-`all_paths` early
  returns at `hybrid.py:339,359,398`) leaves the latch `None`; only the swallowed
  exception branches (`hybrid.py:332,335,344,353`, and `_index_locked` ~225) set a
  reason. This guarantees a recovered server stops reporting a stale error.
- `status().semantic_error` = first non-null of {server-side serving fallback,
  daemon marker}.
- `reindex()` result gains `semantic_backend` (`type(...).__name__` of the selected
  backend) and `semantic_warning` (the recorded fallback reason, or `null`), so a
  degraded build is visible in the reindex payload itself — distinguishing the
  incremental-hybrid fast path from a silent lexical fallback (fixes the F
  ambiguity).

### D4 — Confirm D at runtime (gated, before any ranking change)

With D1–D3 shipped, run on the live server in the default mode. The decisive
instrument is **the `embed_query` output itself**, because the *exactly*-equal
sims (D) point at a degenerate query vector, not merely "uniform-ish" ranking.
Temporarily instrument `hybrid.py:347-351` to log, for the discrimination query:
`len(knn_rows)`, the set of `distance` values, and `embed_query(query)`'s vector
norm / first few components. Then run `docgraph_status` (expect `backend:"hybrid"`
once a search has bound it, `embeddings_available:true`, `vector_count:283`) and
the discrimination query. Decide:

- **D-confirmed (`knn_rows` non-empty, distances exactly equal):** inspect the
  logged `embed_query` vector. A constant/zero/NaN vector or a wrong-norm vector
  ⇒ the bug is in query embedding — trace `embed.embed_query` → daemon
  `embed_query` op for that text (fp16 collapse, normalization, a stubbed/degenerate
  daemon response); fix at source.
- **D-refuted (`knn_rows` empty, or `is_available()` False, or an exception caught
  at `_search_locked:323-353`):** hybrid is genuinely not serving — trace
  `build_index` backend selection (`indexer.py:387-408`) and the
  `_ensure_fresh(semantic=True)` latch; fix the selection. (Note: with D3 in place,
  this case now *also* surfaces a `semantic_error`, so it is no longer silent.)

The fix in this stage is written only after the branch is decided by evidence
(systematic-debugging Phase 3). The plan encodes this as a hard gate, and the
temporary instrumentation is removed before the fix ships.

### D5 — Reap the daemon without racing asyncio

`start_new_session=True` only `setsid`s — it does **not** detach parentage, so the
daemon stays a child of the server and zombies on idle-TTL exit. The MCP server
runs a FastMCP **asyncio** loop, which on Unix installs its own `SIGCHLD` child
watcher; a naive server-side `SIGCHLD` handler or `waitpid(-1, WNOHANG)` loop would
**steal exit statuses asyncio is waiting on** ("Unknown child process pid…").

**Decision: scoped opportunistic reap (primary).** A best-effort
`os.waitpid(recorded_pid, WNOHANG)` for the *specific* recorded daemon pid (never
`-1`, so it cannot steal asyncio's other children), invoked from `ensure_daemon`
(socket-dead branch), `daemon_status`, and `status`. No-op on non-POSIX, on a
living pid, and under forced-daemon external ownership. Limitation (stated): a
zombie persists briefly between idle-TTL exit and the next
`status`/`daemon_status`/`ensure_daemon` — acceptable, since those are the normal
health/serve cadence and the reaper is idempotent.

**Rejected: double-fork / reparent-to-init.** Zero-window in principle, but it makes
the live daemon a grandchild with a *different* pid, breaking
`daemon_status`/`stop_daemon`/`kill_daemon`, which validate `command_matches`
against the **recorded** pid — the real daemon becomes unkillable via the recorded
path — and it would have to live in the CLI `main()` (not `serve()`, which
in-process unit tests call directly), requiring a full nonce+pid handoff redesign.
Deferred as a future enhancement only if the handoff is fully designed.

## Error handling

- `read_semantic_index_health()` must be exception-safe: a missing DB, missing
  tables, or any sqlite error degrades to `(False, 0, None, None)` — status reports
  *unavailable*, never raises. It opens its own short-lived read-only connection and
  loads no extension (queries only the regular `vec_meta`/`chunk_meta` tables).
- Status must remain importable and answerable with torch absent: `backend` is a
  type name, the health fields are plain-SQL reads, `device` is a torch-free marker.
- The reaper must swallow `ChildProcessError`/`OSError` and never raise into a
  request path; a still-living daemon is left untouched.
- D4's diagnostic instrumentation is temporary and removed before the ranking fix
  ships (no diagnostic code left in the serving path).

## Testing

- **D1 (unit):** `read_semantic_index_health` on a DB with N rows in `chunk_meta`
  + a matching `vec_meta` row → `(True, N, "BAAI/bge-m3", <rev>)`; on a DB with no
  `vec_meta`/`chunk_meta` (pure lexical) → `(False, 0, None, None)`; on a
  `vec_meta` whose `model_id` ≠ `embed.MODEL_ID` → `embeddings_available False`; on
  a missing-file / corrupt DB → `(False, 0, None, None)` (no raise). Assert it
  loads no extension (works on a connection without `sqlite_vec`). **This is the
  regression for the headline contradiction:** a lexical-bound server over a DB
  with 283 vectors must report `embeddings_available True`.
- **D2 (regression — the teardown bug):** construct `Tools` with `self.semantic
  =True`, a `HybridBackend`-typed `index.backend`, and an unchanged corpus; call
  `status()`; assert the backend instance identity is **unchanged** (no rebuild),
  `self.semantic` stays `True`, and no `build_index` is invoked (spy). This fails
  under today's `_ensure_lexical_fresh` and proves B. Assert
  `status()["backend"]=="hybrid"` and `embeddings_available is True`. Separately:
  on a lexical-bound `Tools` over a vectored DB, `status()["backend"]=="lexical"`
  **and** `embeddings_available is True` (honest two-truths reporting).
- **D3 (regression — silent failure):** force `_search_locked` to hit its
  exception fallback (monkeypatch `embed_query` to raise); assert the reason is
  recorded and surfaces in `status()["semantic_error"]` and in
  `reindex()["semantic_warning"]`; assert `reindex()["semantic_backend"]` reports
  the selected backend.
- **D4:** runtime evidence captured in the issue/plan record (not a unit test);
  the chosen fix lands with its own failing-first regression test for the
  confirmed cause.
- **D5 (regression — zombie):** spawn a short-lived fake child, let it exit,
  invoke the reaper, assert the pid is reaped (`waitpid` raises
  `ChildProcessError` afterward / `/proc/<pid>` gone), and that the reaper is a
  no-op for a living pid and on non-POSIX (skipped).
- **No-torch invariant:** a test that imports/calls `status()` with `torch`
  un-importable (monkeypatch `sys.modules`) still returns a full payload.

## Adversarial Review

- **"You're fixing the thermometer, not the fever."** Mitigation: the serving
  defect (D) is **co-primary**, not subordinate — D4 is a hard gate that forces
  the real serving fix using the new observability before close. "Hybrid ran" and
  "served lexically" have the same severity (ranking is dead either way); the
  reframing changes *where we look*, never *whether we fix it*.
- **"The flat-0.5 reframing could be wrong; it might really be lexical."**
  Mitigation: D is labelled a hypothesis and resolved by runtime evidence in
  Stage 2 with both branches pre-planned; no ranking code changes before the
  branch is decided. The *exactly*-equal tie (not merely near-equal) sharpens the
  target to a degenerate `embed_query` vector, which D4 inspects directly.
- **"A DB-derived probe still lies on a cold/lexical-bound server (the very
  contradiction)."** This was the original design's fatal flaw (delegating to the
  backend object's hardcoded tuple). Mitigation: D1 reads `vec_meta`/`chunk_meta`
  from the **DB file**, independent of the bound backend, so 283 on-disk vectors
  always read `available:true` even while `backend:"lexical"`. The unit test
  asserts exactly this case.
- **"Status now imports torch or spawns/blocks on the daemon."** Was a real risk
  in a "preserve mode → `build_index(semantic=True)`" design (torch import inproc;
  up to 300 s daemon poll). Mitigation: D2 never rebuilds semantically — unchanged
  corpus does nothing; an edit rebuilds *lexical* only; health fields are plain-SQL
  + type-name + torch-free marker. A no-torch test guards it.
- **"`device` over-promises."** Mitigation: `device` is documented best-effort,
  often `None` (only set after a prior load), and explicitly non-load-bearing;
  `embeddings_available` (DB-derived) is the field operators should trust.
- **"The reaper races asyncio's child watcher / never fires after idle-TTL."**
  Mitigation: preferred fix is double-fork so the daemon reparents to init and the
  server is never its parent (no zombie, no SIGCHLD ownership conflict); the
  fallback reaper is scoped to the *specific* recorded pid (never `-1`), so it
  cannot steal asyncio's children, with its post-idle-TTL limitation stated.
- **"`reindex` 258 ms 'expected fast path' is as unproven as the issue's 'no-op'."**
  Mitigation: spec now states timing is *inconclusive* and adds `semantic_backend`
  to the reindex payload so the two are distinguishable by evidence, not asserted.
- **"`semantic_health()` adds torch to the status path."** Mitigation: it queries
  the already-open sqlite connection and torch-free device markers only; an
  explicit no-torch test guards it; status must not call `is_available(load=True)`.
- **"Removing `_ensure_lexical_fresh` could serve a stale index from status."**
  Mitigation: the replacement still rebuilds on mtime change — it only stops the
  *forced semantic→lexical downgrade*; freshness is preserved, mode is preserved.
- **"Surfacing serving fallbacks could leak noise / false alarms."** Mitigation:
  only a swallowed exception (an actual degraded serve) is recorded; the healthy
  hybrid path records `None`, clearing any prior reason.
- **"The reaper could reap a child the test framework or forced-daemon owner
  expects."** Mitigation: best-effort `WNOHANG`, scoped to the recorded daemon pid
  when its socket is dead; `SIGCHLD` handler only when we own the process and
  signals are available; no-op otherwise.
- **"Two backends could drift on the health contract."** Mitigation: one
  `SemanticHealth` dataclass and a Protocol method both backends implement; unit
  tests assert each.

## Resolution

_Open._ Implemented via [the plan](../plans/2026-06-26-semantic-serving-diagnosability-fix.md).
On completion: record the D4 runtime verdict and the confirmed serving fix here,
set this spec `Status: implemented`, set the issue `Status: retired` with the
resolving commit, and route the issue retirement through `doc-retirer`.

### D4 runtime verdict — 2026-06-26 (evidence gate)

**Verdict: D-REFUTED.** `embed_query()` returns a **healthy, distinct, unit-norm**
vector. The flat-`0.49999999891932745` tie is **not** a degenerate query embedding
and **not** a lexical floor. Root cause is upstream of serving: the indexer embeds
**empty-body chunks**, producing a block of 27 byte-identical `embed("")` vectors
that dominate KNN top-k and, with empty BM25, drive the fusion to a constant score.

**Exact failing component:** `HybridIndex._index_locked` (`src/docgraph/hybrid.py:161`).
`chunk_doc(body)` emits heading-only sections whose `text` is `""`; the indexer
appends every section to `texts_to_embed` with **no empty/whitespace guard**, so
`embed_documents([... "", "", ...])` returns one identical unit-norm vector for
every empty chunk. 27 such chunks (across ≥6 docs) collapse to a single KNN point.

**Live numbers (default mode = daemon; reproduces production):**

- Env: `embed._semantic_mode()=daemon`, `is_available(load=True)=True`,
  `model_device()=cuda:0`, `last_semantic_error()=None`.
- `q_bad = embed_query("graveyard decommission sunset mothball discarded paperwork")`:
  len=1024, **L2norm=1.00022**, min=−0.1516, max=0.2300, mean≈−0.00072, NaN=0,
  inf=0, near-constant=**False**. → healthy & distinct.
- `q_ok = embed_query("rolling reader state design")`: len=1024, L2norm=0.99990,
  healthy. **cosine(q_bad, q_ok)=0.3441** → the two queries are distinct.
- Live KNN (`chunks_vec MATCH _pack(q_bad) k=5`): all 5 distances **identical at
  0.5373251438140869** (spread 0.0). For `q_ok`: all **0.5166756510734558**. The
  tie distance *changes per query* but is *constant across distinct chunk_ids* —
  the signature of duplicate stored vectors, not a degenerate query.
- Pure-Python cosine agrees with sqlite-vec to ~1e-6 (engine is correct). Full
  `q_bad`-to-corpus distance **distribution is well spread**: min 0.5373 / median
  0.6354 / max 0.7676 — the query *does* discriminate; only the nearest 27 tie.
- Index composition: 283 chunks, **257 distinct vectors**; one vector duplicated
  **27×**. Those 27 chunks share `body_hash=e3b0c44298fc1c14` =
  **SHA-256("")** (`hashlib.sha256(b"").hexdigest()[:16]`). Headings: "Active bets",
  "Deferred work", "Sources Used", "External Patterns", … i.e. empty heading-only
  sections. The duplicated vector itself is unit-norm (1.0003), not degenerate.
- **Fingerprint reproduced exactly:** empty BM25 ⇒ `bm25_norm=0`; tied
  `vec_sim = 1−0.5373245 = 0.4626748`; `vec_norm = S/(S+1e-9) = 0.99999999784`;
  `score = 0.5·vec_norm = 0.4999999989193274` ≈ observed `0.49999999891932745`.
  The fusion in `_search_locked` is mathematically correct **given** the
  duplicate-poisoned KNN inputs.

**This refutes both originally-stated branches.** Query/daemon path is sound
(refutes D-CONFIRMED); fusion math and backend selection are not themselves buggy
(the D-REFUTED "fusion / backend selection" component is adjacent but not precise).
The defect is **empty-chunk embedding at index-build time**. Fix direction: skip
empty/whitespace-only `chunk_doc()` sections before `texts_to_embed`, and/or dedup
identical vectors — not a fusion or query-embedding change.

**Environment caveats (not product defects; recorded for reproducibility):**

- The working-tree venv's `torch` was **fully broken on arrival**: all 11,793
  files under `.venv/.../torch/` were dangling symlinks into an **evicted**
  shared-ai uv cache archive (`/cache/shared-ai/uv/archive-v0/Vmo7wWrjvgZgwmuT`,
  now absent). `import torch` yielded a namespace package with no `cuda` API, so
  `embed_query()` returned `None` in **both** inproc and daemon modes and the live
  path was initially unexercisable. Restored with
  `uv pip install --reinstall-package torch torch==2.12.1 --offline` (relinked from
  uv's wheel cache; **no network, no product-code change**). bge-m3 weights were
  already cached at `/cache/shared-ai/huggingface/hub/models--BAAI--bge-m3`.
- A **stale working-tree `embed_daemon`** (pid 3910328) spawned earlier with the
  broken torch kept serving model-unavailable over its socket, poisoning
  default-mode runs until killed. Confirms the issue's separately-noted daemon
  zombie/leak defect is real. Reaped manually for the test.

### Implementation — 2026-06-26 (branch `fix/semantic-serving-diagnosability`)

Built subagent-driven with per-task + whole-branch adversarial review gates.
Final whole-branch review verdict: **MERGE** (no Critical/Important findings;
`make lint-check` clean, `make test` 637 passed / 2 GPU-skipped, zero new
basedpyright diagnostics — the 49 pre-existing errors are unrelated, present on
base `bb3ab2e`).

- **D1 — DB-derived health** (`src/docgraph/db_health.py`, `20c7af8`):
  `read_semantic_index_health` reads regular `vec_meta`/`chunk_meta` tables;
  torch-free, extension-free, backend-object-independent.
- **D2 — truthful, inert `status`** (`src/docgraph/server.py`, `491ac09`): reports
  the bound backend honestly + DB-derived availability; `_ensure_lexical_fresh`
  replaced by `_ensure_graph_fresh` (no teardown/downgrade on an unchanged corpus);
  contradicting test rewritten.
- **D3 — surfaced fallbacks** (`embed.py`/`hybrid.py`/`server.py`, `99d6922` +
  `1c210cf`): process-local serving-fallback channel (clear-at-entry / set-on-
  exception); `reindex` reports `semantic_backend`/`semantic_warning`; reindex
  clears the latch so a stale search error can't leak.
- **D5 — scoped daemon reaper** (`embed_daemon.py`/`server.py`, `c149f9c`):
  `_reap_recorded_daemon` waits the recorded pid only (never `-1` → no asyncio
  child-watcher race); wired into `ensure_daemon`/`daemon_status`/`status`.
- **Serving fix (the confirmed root cause)** (`src/docgraph/chunk.py`, `12cde98`):
  `chunk_doc` drops empty heading-only sections, so the indexer never embeds `""`.
  This removes the duplicate `embed("")` vectors that collapsed KNN top-k and drove
  fusion to the constant `0.4999999989…`. Reviewer-confirmed complete: no empty-text
  section can escape `chunk_doc`, and no real content is lost.
- Final-review minor: `4f8910b`.
