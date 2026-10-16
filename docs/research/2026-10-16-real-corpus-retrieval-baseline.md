---
Status: active
Owner: docgraph
Created: 2026-10-16
Last verified: 2026-10-16
Kind: research
Level: C1
---

# Real-corpus retrieval baseline and stale-target ordering

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-10-16
- **Audience:** investigation
- **Read when:** interpreting retrieval measurements or planning model trials against a fixed corpus.
- **Search terms:** retrieval eval, recall, nDCG, draft labels, stale targets, lifecycle ordering, shared CPU, 508 vectors.
- **Relates to:** [retrieval alternatives](2026-10-04-retrieval-stack-alternatives.md), [remaining roadmap](../plans/2026-10-16-roadmap-completion.md).

## Goal

Measure lexical and hybrid retrieval on this repository before testing model replacements. The first run shows that stale metadata changes target ordering substantially. Its draft labels cannot yet support a replacement decision.

## Method

The runner evaluated 40 hand-authored task queries against 37 indexed documents at commit `6be18c095013fbd421154806dea6d1c88498fe9c`. Each query in that run named one primary target with relevance grade three. Those were sparse draft judgments, not exhaustive relevance labels or observed usage logs. Other documents that answer a query remained unjudged. The follow-up below records a revised dataset; the saved baseline metrics still use the original labels.

Both modes used the same config and corpus. The lexical mode used SQLite FTS5. Hybrid used the existing shared-CPU daemon with BAAI/bge-m3, revision `5617a9f61b028005a4858fdac845db406aefb181`, and 1,024-dimensional vectors. Connect-only mode and offline settings prevented a private owner or model download. The production service and packages were unchanged.

The public comparison used `search_docs_with_report` and retained its lifecycle ordering. A separate control scored the same backend candidate limit of 30 before that presentation step. Replaying the public sort reproduced the saved top ten paths for all 40 queries in each mode. Both measured recall@1, recall@5, recall@10 and graded nDCG@10. The nDCG gain is `2^grade - 1`, discounted by `log2(rank + 1)`.

Index databases were isolated from the live `.docgraph` database. The corpus, dataset and config were fingerprinted before and after evaluation. All 508 expected chunk identities matched stored metadata and vectors. The coverage audit used the engine's 16-character SHA-256 prefix. The live-index fingerprint was unchanged after the comparison.

The model owner was already resident. Build timing measures a fresh scratch index, including document encoding, rather than cold model startup. Latencies are single-run measurements on an active machine. The frozen corpus remains available in a detached worktree. Its commit, clean state, 37 paths and content hash match the measured corpus.

## Evidence

The [raw comparison](data/2026-10-16-retrieval-baseline-6be18c0.json) preserves per-query rankings, labels, response health, latency and provenance. The [diagnostic control](data/2026-10-16-retrieval-diagnostics-6be18c0.json) records complete vector coverage, the pinned control procedure and per-query candidates with scores and exclusion reasons. It also preserves the original and replayed public paths, their equality checks, and public and control metrics for each query.

- Corpus SHA-256: `7f2b5b59bcddd5d314fbe27f72a04862706e069c92c6a0536deca4dda62df3b6`.
- Dataset SHA-256: `e457202b0b1e962079229e82e64e65ddb77f5f83adf6b305bcaed7f13a5bdc03`.
- Raw report SHA-256: `c94812db58e69640c26426b6706cae1b3a353d18ef4fb2f0408435c48e8f3ef4`.
- Serving health: all 40 hybrid queries used hybrid ranking; neither mode reported degraded queries.
- Verification: runner lint, formatting, types, independent review and 19 scoped tests passed. The final serial suite passed 1,303 tests with three semantic-environment skips.

| Surface | Mode | Recall@1 | Recall@5 | Recall@10 | nDCG@10 |
|---|---|---:|---:|---:|---:|
| Public search | Lexical | 0.000 | 0.275 | 0.825 | 0.296 |
| Public search | Hybrid | 0.000 | 0.375 | 0.925 | 0.333 |
| Backend control | Lexical | 0.475 | 0.800 | 0.875 | 0.664 |
| Backend control | Hybrid | 0.550 | 0.875 | 0.975 | 0.748 |

Public-search median latency was 1.008 ms for lexical and 52.651 ms for hybrid. Scratch builds took 0.270 seconds and 339.925 seconds, respectively. Both modes returned healthy retrieval reports. The hybrid build time includes encoding the full corpus through the existing CPU owner.

All 40 positive targets carried stale metadata. `search_docs_with_report` sorts hits with no exclusion reason before hits with an exclusion reason, including staleness. Newer overview and planning documents therefore precede older primary targets even when the backend scores favor those targets. The control isolates that ordering step; it does not change the public behavior.

## Conclusions

Hybrid improved primary-target recall on this draft set. The larger difference between public and control rows comes from lifecycle ordering. Neither observation proves that a reader received a bad answer: newer overview documents can be relevant, and the current labels may score them as zero.

Keep these results as a provisional baseline. Review the labels and report lifecycle effects separately before comparing candidate models. Verify older architecture facts before updating their dates. Blanket freshness changes would conceal the issue rather than establish current truth.

### Follow-up label review

An independent AI reviewer checked the 40 queries against the frozen corpus. The revised `tests/fixtures/docgraph_eval_queries.jsonl` adds 24 positive judgments across 22 queries, for 64 positive judgments overall. It has one grade-one, seven grade-two, and 56 grade-three judgments. Grade three means a direct substantive answer. Grade two means a significant partial answer. Grade one means relevant context or a pointer.

The review also corrected query `dg013` to ask about untracked Markdown when `index_untracked` is false. The default includes unignored untracked files. The author checked every proposed addition against its cited frozen section. The author reduced four proposed grades because the text gave only part of an answer or described the older response contract. Focused recheck found no actionable findings. The 19 evaluation-runner tests passed with the revised dataset.

The revised dataset SHA-256 is `9b4c0be0d44a98f0b28de035e121fd6f05b4c7c109a67e6c61b3b2409953173f`. The `draft-reviewed-pooled-v1` label retains provisional status. This is an AI-reviewed pool of relevant documents, not human gold labels or exhaustive judgments over every query/document pair. The original dataset remains in the frozen worktree. The raw report and diagnostic control above remain unchanged. Their metrics must not be attributed to the revised labels. A fresh baseline is required, including retrieval for the changed query.

## Next steps

1. Rerun the baseline with the reviewed pooled labels. Retain their provisional scope and review further alternatives when evidence warrants them.
2. Preserve the frozen corpus and retain both public-search and backend-control measurements for model comparisons.
3. Trial Qwen3-Reranker-0.6B and bge-reranker-v2-m3, then the named embedding alternatives and a torch-free backend. The Qwen/BGE checkpoints are cached at pinned revisions. Later CPU-only llama.cpp interface checks succeeded for both rerankers, Qwen embedding and a public Q8 EmbeddingGemma GGUF. Those checks establish interface operation, not corpus quality, controlled latency or Docgraph daemon integration.
4. Record measured quality, added latency, memory, startup and installation costs. Coordinate accepted deployment changes through the release plan.

The candidate interfaces and preprocessing must follow their primary model cards. The cards are [Qwen reranker](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B), [BGE reranker](https://huggingface.co/BAAI/bge-reranker-v2-m3), [Qwen embedder](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) and [EmbeddingGemma](https://huggingface.co/google/embeddinggemma-300m).

The original authenticated EmbeddingGemma checkpoint is not verified by this record. The public Q8 interface check is separate evidence; it does not establish original-checkpoint access or a quality conclusion.

## What this does NOT establish

- Accepted gold labels, exhaustive relevance judgments or general retrieval quality beyond these 40 draft queries.
- A model replacement decision or a reason to remove lifecycle ordering.
- Household latency, full fleet health, cold model startup or a controlled hardware benchmark.
- Candidate model quality or performance. Downloading checkpoints does not test their inference.
- Deployment of the new search or writing contracts; installed 0.10.1 remains unchanged.
