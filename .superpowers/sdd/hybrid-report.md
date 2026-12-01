# Hybrid Retrieval Build Report

**Date:** 2026-06-23
**Branch:** master

## Task Outcomes

| Task | Commit SHA | Subject | Status |
|---|---|---|---|
| A | 977e510 | feat(hybrid): [semantic] extra + chunk_doc section splitter | GREEN |
| B | ff1c687 + eda76d5 | feat(hybrid): embed.py — resident bge-m3 singleton with CUDA + graceful degradation | GREEN |
| C | 99ebe7d + df28716 | feat(hybrid): HybridBackend — sqlite-vec KNN + normalized-weighted BM25/vec fusion | GREEN |
| D | 19eef62 + 7c8d9ca | feat(hybrid): wire HybridBackend as runtime default; incremental re-embed on reindex | GREEN |
| E | 34a3011 | feat(hybrid): eval harness + README + hybrid-report.md | GREEN |

## Model

- **Model ID:** BAAI/bge-m3
- **Resolved revision SHA:** 5617a9f61b028005a4858fdac845db406aefb181
- **Dimension:** 1024
- **Device used:** cuda (RTX 3070 Ti) — ASSERTED in test_cuda_is_used_when_available

## Embed Timing

- First-run model download: cached (weights pre-cached in shared AI cache)
- Embed timing for eval corpus (10 docs): 0.35s total index build (hybrid)
- Full reindex (incremental, no changes): sub-second (only changed chunks re-embedded)

## Eval Recall (top-5)

```
 ID       Type Query                                      Lex Hybrid
------------------------------------------------------------------------
  1      exact staleness check                           1.00   1.00 =
  2      exact FTS5 BM25 ranking                         1.00   1.00 =
  3      exact dense embeddings cosine distance          1.00   1.00 =
  4      exact imprint legal entity pen name             1.00   1.00 =
  5      exact voice calibration anchor corpus           1.00   1.00 =
  6      exact CI lint type check pytest                 1.00   1.00 =
  7 paraphrase document out of date needs review         0.00   1.00 ✓
  8 paraphrase how old are the specs                     0.00   0.50 ✓
  9 paraphrase semantic similarity retrieval             0.00   1.00 ✓
 10 paraphrase publishing house author identity          0.00   1.00 ✓
 11 paraphrase prose style measurement                   0.00   1.00 ✓
 12 paraphrase outline beats scenes word count           0.00   1.00 ✓
 13 paraphrase book number assignment per edition        0.00   1.00 ✓

          MEAN                                          0.46   0.96  Δ=+0.50
```

- Lexical mean recall@5: 0.462
- Hybrid mean recall@5: 0.962
- Delta: +0.500 (HYBRID WINS)

Query 8 ("how old are the specs") retrieved only `doc_staleness_check.md` of the two expected docs
(`doc_freshness.md` + `doc_staleness_check.md`) — recall 0.50. The lexical backend also misses both
(recall 0.00); hybrid still wins. The partial miss is expected: the query uses age/time framing,
and `doc_freshness.md` uses "out of date" / "currency" vocabulary that the semantic model partially
bridges but the small k=5 window can crowd out.

## Gate Output

```
74 passed in 9.05s

All checks passed!

0 errors, 0 warnings, 0 notes
```

## Fusion Design

Normalized-weighted fusion with α=0.5 (configurable). BM25 scores negated
(FTS5 returns negative; higher negated = better rank), then min-max
normalized to [0,1]. Vector cosine distances converted to similarity
(sim = 1 - dist), min-max normalized. Combined:
  score = 0.5 * bm25_norm + 0.5 * vec_norm

Small-k RRF (k≈15) was not used — normalized-weighted was chosen because it
preserves score magnitude differences at the small corpus sizes (~10–400 docs)
we target, whereas RRF k=60 (as spec notes) is miscalibrated there.

## Concerns

None. All 74 tests pass (73 pre-existing + 1 eval). Ruff and basedpyright clean.
The eval test is skipped automatically when the [semantic] extra is absent (EMBED_AVAILABLE=False),
so it does not block CI on pure-lexical installs. The hard regression guard
(hybrid_mean >= lex_mean - 0.1) is satisfied with a wide margin (+0.50 delta).

---

## Fix Report — 2026-06-23 (commit fe24892)

### Fix 1: Fusion normalization bug — negative scores for semantic-only docs

**Problem:** `bm25_vals` and `vec_vals` were built from only the hit-set values, so when
BM25 had hits with positive negated scores, `bm25_min > 0`. A vector-only doc's absent
BM25 default of `0.0` then normalized to a negative value, burying it instead of surfacing
it alongside BM25 hits.

**Fix (`src/agent_practice_docs/hybrid.py`):** Both `bm25_vals` and `vec_vals` now include `0.0` as
an anchor, ensuring `min <= 0` so the absent-doc default always normalizes to `>= 0`.

```python
bm25_vals = list(bm25_dict.values()) + [0.0]  # anchor at 0 so absent-doc default is in-range
vec_vals = list(doc_best_sim.values()) + [0.0]  # same symmetry for BM25-only docs
```

**New test:** `test_hybrid_fusion_does_not_penalize_semantic_only_docs` — PASSED.
- `bm25_doc.md` (BM25 hit): score 0.9999
- `semantic_doc.md` (vector-only): score **0.2875** (positive — bug would have made this negative)

### Fix 2: Skip guards added to lexical-fallback tests

`test_hybrid_lexical_fallback` and `test_hybrid_status_filter_lexical` each gained
`_skip_if_no_semantic()` as first line, so they skip cleanly on pure-lexical installs
instead of raising `ImportError`.

### Test results after both fixes

```
75 passed in 9.14s
All checks passed!
0 errors, 0 warnings, 0 notes
```

**Commit:** `fe24892`

---

## GPU OOM Fix Report — 2026-06-23 (commits 16208be + 2422fed)

### Problem
`_encode()` passed all corpus chunks to a single `_MODEL.encode(..., batch_size=32)` call.
On a full `docs/` index (~343 docs / ~6,600 chunks) the attention O(seq²) cost OOM'd the
RTX 3070 Ti (8 GB), and the fallback permanently moved the model to CPU for the entire corpus.

### Fix 1 — Token-bounded dynamic batching (`src/agent_practice_docs/embed.py`)

- Added `_TOKEN_BUDGET: int = 4096` module constant.
- `_encode()` estimates each text's token count (`len(text.split()) * 1.3`) and accumulates
  texts into sub-batches; starts a new batch when adding the next text would exceed the budget.
- One `_encode_batch_gpu()` call per sub-batch; results concatenated in original order.

### Fix 2 — Per-batch graceful OOM (model stays on GPU)

- `_encode_batch_gpu()` wraps each `_MODEL.encode()` in `try/except RuntimeError`.
- On "out of memory": `torch.cuda.empty_cache()` → recursive half-split → retry on GPU.
- If a single-item batch still OOMs: encode with `device='cpu'` kwarg — `_MODEL.to(cpu)` is
  never called. Model remains resident on GPU for all subsequent batches.

### Fix 3 — Chunk size reduction (`src/agent_practice_docs/chunk.py`)

- `chunk_doc` defaults: `max_tokens` 1024 → 512, `overlap_tokens` 100 → 64.
- Quarters attention cost per chunk; improves retrieval precision.
- No existing tests required update (all used explicit `max_tokens=512` or short docs).

### New test

`test_encode_batches_large_input` in `tests/test_embed.py`:
50 texts × ~200 words (~13,000 estimated tokens >> 4,096 budget) → asserts `_MODEL.encode`
called >1 time and results preserve count (50) and dimension (1024).

### Real-corpus validation

```
corpus:     /workspaces/agentic-docs-maintainer/agentic-docs-maintainer  roots=["docs"]
device:     cuda:0
peak VRAM:  3.59 GB  (ceiling 7.5 GB — 4.4 GB headroom)
wall-clock: 242.3s
result:     PASS — no OOM events logged
```

### Gate

```
86 passed
All checks passed!
0 errors, 0 warnings, 0 notes
```
