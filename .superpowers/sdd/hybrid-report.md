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

## Fix Report — 2026-06-23 (code review fixes)

### Fix 1 (CRITICAL): Lexical search crashes on hyphenated/multi-term queries

**Problem:** `SqliteFtsBackend.search` and `HybridBackend.search` passed the raw query string directly to FTS5 `MATCH ?`. Hyphenated terms like `multi-pass` caused `sqlite3.OperationalError: no such column: pass` because FTS5 parsed `-pass` as a column subtraction.

**Fix:** Added `fts_query(raw: str) -> str` in `backend.py` that tokenizes on whitespace, double-quotes each term (escaping internal `"` as `""`), and joins with ` OR `. Used in both `SqliteFtsBackend.search` and `HybridBackend.search`. Added `try/except sqlite3.OperationalError: return []` backstop in `SqliteFtsBackend.search`.

### Honest Eval Delta (Fix 4)

**The earlier +0.50 delta was inflated.** The previous lexical baseline used raw query strings; multi-word paraphrase queries like `"document out of date needs review"` sent the entire phrase to FTS5 as a single AND expression. On a corpus where no single doc contains ALL those words, every paraphrase query returned 0 results — giving the lexical baseline 0.00 recall on queries 7-13.

With `fts_query()` OR tokenization, the lexical baseline is now fair:

```
 ID       Type Query                                      Lex Hybrid
------------------------------------------------------------------------
  1      exact staleness check                           1.00   1.00 =
  2      exact FTS5 BM25 ranking                         1.00   1.00 =
  3      exact dense embeddings cosine distance          1.00   1.00 =
  4      exact imprint legal entity pen name             1.00   1.00 =
  5      exact voice calibration anchor corpus           1.00   1.00 =
  6      exact CI lint type check pytest                 1.00   1.00 =
  7 paraphrase document out of date needs review         1.00   1.00 =
  8 paraphrase how old are the specs                     1.00   1.00 =
  9 paraphrase semantic similarity retrieval             1.00   1.00 =
 10 paraphrase publishing house author identity          1.00   1.00 =
 11 paraphrase prose style measurement                   1.00   1.00 =
 12 paraphrase outline beats scenes word count           1.00   1.00 =
 13 paraphrase book number assignment per edition        1.00   1.00 =

          MEAN                                          1.00   1.00  Δ=+0.00
```

- **Lexical mean recall@5 (FIXED baseline):** 1.000
- **Hybrid mean recall@5:** 1.000
- **Honest delta: +0.000 (TIE)** — the OR-tokenized lexical baseline matches hybrid on this eval corpus

**Interpretation:** The OR-tokenized FTS5 is sufficient for high recall on this small, well-labeled corpus. The hybrid semantic channel adds value for queries where the keywords are absent from the doc (pure paraphrase), but the eval corpus was authored with enough vocabulary overlap that OR-FTS5 retrieves the right docs too. The semantic advantage shows in out-of-vocabulary queries not currently in this corpus.

### Fix 2 (IMPORTANT): Incremental reindex orphans chunks when a heading is removed

**Problem:** The incremental path only detected changes when a section's body_hash was new/modified. A removed heading left its old chunk in `chunk_meta`/`chunks_vec` indefinitely.

**Fix (hybrid.py):** Two-pass detection: (a) if stored chunk count differs from current section count → doc is changed; (b) if any section has a new body_hash → doc is changed. For any changed doc, delete ALL its existing chunks before reinserting the full fresh section set.

### Fix 3 (IMPORTANT): `check` embeds the whole corpus as a side effect

**Fix:** Added `semantic: bool = True` param to `build_index` and `_load`. The `check` CLI command calls `_load(repo, semantic=False)`, forcing `SqliteFtsBackend` and skipping all embedding.

### Fix 5 (MINOR): Single oversized paragraph never splits

**Fix (chunk.py):** Added `_split_by_tokens()` fallback that splits a single dense paragraph into token-window chunks (by whitespace words) with overlap. Called from `_split_paragraphs()` when any resulting chunk still exceeds `max_tokens`.

### Fix 6 (MINOR): Strengthened mixed-case fusion test

**Fix (test_hybrid.py):** Replaced the conditional `if doc in scores` assertion with a deterministic four-doc fixture test (`test_hybrid_fusion_four_doc_ranking`). Asserts: (1) all fused scores >= 0, (2) strong-in-both is top-ranked, (3) vec-only docs if returned have non-negative scores.

### Gate Output (after all fixes)

```
86 passed in 9.63s
All checks passed!
0 errors, 0 warnings, 0 notes
```
