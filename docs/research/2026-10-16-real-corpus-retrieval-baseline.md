---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: research
Level: C1
---

# Real-corpus retrieval baseline and stale-target ordering

The scores below describe the recorded corpus, labels and model configuration. Keep them as a dated comparison baseline. The later [remote transport](../architecture/retrieval-semantic.md) has no scores in this experiment.

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Audience:** investigation
- **Read when:** interpreting retrieval measurements or planning model trials against a fixed corpus.
- **Search terms:** retrieval eval, recall, nDCG, draft labels, stale targets, lifecycle ordering, shared CPU, 508 vectors.
- **Relates to:** [retrieval alternatives](2026-10-04-retrieval-stack-alternatives.md), [remaining roadmap](../plans/2026-10-16-roadmap-completion.md).

## Goal

Measure lexical and hybrid retrieval on this repository before testing model replacements. The first run shows that stale metadata changes target ordering substantially. Its draft labels cannot yet support a replacement decision.

The paths in the current reports use the new project name. To reproduce these measurements or compare a file against a recorded checksum, use the [original reports, fixtures and runner](https://github.com/sengine-team/agent-practice-docs/tree/5115f3655f1967ff794d5ec4bcf763517746a8ed) with the frozen corpus commit below. From a full clone, extract the exact input bytes into an empty directory with the following commands.

```sh
mkdir evidence-5115f36
git archive 5115f3655f1967ff794d5ec4bcf763517746a8ed docs/research/data tests/fixtures | tar -x -C evidence-5115f36
```

## Method

The original runner evaluated 40 hand-authored task queries against 37 indexed documents at commit `6be18c095013fbd421154806dea6d1c88498fe9c`. Each query in that run named one primary target with relevance grade three. Those were sparse draft judgments, not exhaustive relevance labels or observed usage logs. Other documents that answer a query remained unjudged. The follow-up below records the revised dataset and its separate fresh baseline. The original saved metrics retain the original labels.

Both modes used the same config and corpus. The lexical mode used SQLite FTS5. Hybrid used the existing shared-CPU daemon with BAAI/bge-m3, revision `5617a9f61b028005a4858fdac845db406aefb181`, and 1,024-dimensional vectors. Connect-only mode and offline settings prevented a private owner or model download. The production service and packages were unchanged.

The public comparison used `search_docs_with_report` and retained its lifecycle ordering. A separate control scored the same backend candidate limit of 30 before that presentation step. Replaying the public sort reproduced the saved top ten paths for all 40 queries in each mode. Both measured recall@1, recall@5, recall@10 and graded nDCG@10. The nDCG gain is `2^grade - 1`, discounted by `log2(rank + 1)`.

Index databases were isolated from the live `.agent-practice-docs` database. The corpus, dataset and config were fingerprinted before and after evaluation. All 508 expected chunk identities matched stored metadata and vectors. The coverage audit used the engine's 16-character SHA-256 prefix. The live-index fingerprint was unchanged after the comparison.

The model owner was already resident. Build timing measures a fresh scratch index, including document encoding, rather than cold model startup. Latencies are single-run measurements on an active machine. The frozen corpus remains available in a detached worktree. Its commit, clean state, 37 paths and content hash match the measured corpus.

## Evidence

### Original single-target run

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

### Which ranking step should change first?

Suppose the task is to put the named architecture document first. Hold the
original 40 queries, target labels and corpus fixed. Read the hybrid backend
ranking, then the public ranking for the same queries. Backend Recall@1 of
0.550 means the named target came first for 22 queries. Public Recall@1 of
0.000 means it came first for none. This comparison requires a second ranking
capture, but it shows where a model-only experiment would miss the user's
failure. [Paired rankings](data/2026-10-16-retrieval-diagnostics-6be18c0.json)

Investigate lifecycle ordering first. Inspect a displaced target's exclusion
reason and verify the document against its implementation before changing its
freshness metadata. If the reader needs current instructions, moving every
stale hit higher could elevate obsolete guidance. Repeat the paired comparison
after a proposed change and inspect what moved down as well as what moved up.
Keep the original single-target labels for this comparison. The pooled run
below answers a broader question about other relevant answers.

### Reviewed pooled run

The revised 40-query dataset was evaluated against the same clean frozen commit and 37-document corpus. The [new public baseline](data/2026-10-16-retrieval-baseline-reviewed-pooled-6be18c0.json), [hybrid diagnostic](data/2026-10-16-retrieval-diagnostics-reviewed-pooled-6be18c0.json) and [saved query vectors](data/2026-10-16-retrieval-query-vectors-reviewed-pooled-6be18c0.json) are separate immutable evidence files. Both public modes served all 40 queries without degradation. The diagnostic verifies exactly 508 expected metadata/vector IDs, with none missing or unexpected. A separate process replayed all 40 raw and public hybrid rankings from those saved vectors.

| Surface | Mode | Recall@1 | Recall@5 | Recall@10 | nDCG@10 |
|---|---|---:|---:|---:|---:|
| Public search | Lexical | 0.096 | 0.333 | 0.829 | 0.392 |
| Public search | Hybrid | 0.096 | 0.421 | 0.925 | 0.428 |
| Backend control | Hybrid | 0.479 | 0.854 | 0.938 | 0.775 |

The revised run retains the provisional label scope described below. Its metrics are not an improvement claim over the original run: the judgments changed, and query `dg013` changed. The hybrid scratch build took 443.075 seconds and lexical took 0.330 seconds on the active host. These are not cold-model or controlled hardware timings. The capture records original query-encoding observations; later replay performs no inference and supplies no fresh encoding timing.

Two initial scratch attempts failed before producing a completed baseline report. The first omitted the installed launcher's four-document request limit and timed out during embedding. The next failed availability checking while the shared owner was busy. Their partial scratch indexes were preserved. After the owner returned to idle and its pinned CPU model was verified, a new scratch run completed with the four-document limit. Evaluation and capture used offline, connect-only CPU settings; they did not restart the shared owner or start a private evaluation owner.

The first diagnostic capture then exposed a missing sqlite-vec load. It stopped before inference or receipt publication. Source commit `5ed89fa` fixes that connection and adds real virtual-table regressions. Its final serial gate passed 1,394 tests with three opt-in semantic tests skipped. Lint, formatting, types and focused independent review passed. Capture then completed, and its input hashes remained unchanged.

- Revised dataset SHA-256: `9b4c0be0d44a98f0b28de035e121fd6f05b4c7c109a67e6c61b3b2409953173f`.
- New public report SHA-256: `34e43e256ed282d8f53448ead8915e1682eee18511ab64aa5c520f9cbc79a556`.
- Hybrid diagnostic SHA-256: `4e135a8337e6bb4b2c61927d7467072b215d8dc84c392ecdd32c4f5cf98212aa`.
- Query-vector receipt SHA-256: `0f712c170e63f320c9da8f10ebe2639ca7e712aa3e7a2f3e8c1225f48155383a`.
- Read-only index SHA-256: `a8323745b97640851b03f15697914c606f21dec9ae7b4aa6c4c25f446e1c6467`.

### Completed reranker runs and original Gemma calibration

Both Qwen reranker runs completed all 40 reviewed pooled queries against the same frozen BGE baseline. The original BGE checkpoint also completed all 40 queries.

The table reports public-search metrics and mean added reranking time per query. These shared-host runs do not establish a controlled CPU/GPU speed ratio.

| Reranker and device | nDCG@10 | Recall@10 | Mean added time |
|---|---:|---:|---:|
| Qwen3-Reranker-0.6B, CPU | 0.416960 | 0.954167 | 645,627.802 ms |
| Qwen3-Reranker-0.6B, CUDA | 0.422771 | 0.962500 | 3,358.006 ms |
| Original bge-reranker-v2-m3, CUDA | 0.453894 | 1.000000 | 9,885.963 ms |

The common baseline has public nDCG@10 of 0.427894 and Recall@10 of 0.925000. Qwen CPU and CUDA quality differ slightly; neither improves public nDCG on this pool. The BGE result improves those two metrics, but its Recall@1 falls from 0.095833 to 0.083333. BGE covers full documents with bounded 8,192-token pairs, 256-token overlap and maximum window logits. Qwen uses a different full-context policy, so the comparison includes preprocessing differences.

The [Qwen CPU report](data/2026-10-16-bge-qwen-rerank-cpu-reviewed-pooled-6be18c0.json), [CPU runtime](data/2026-10-16-qwen-reranker-cpu-runtime.json) and [completion observation](data/2026-10-16-qwen-original-cpu-final-observation.json) preserve the uninterrupted run. They also preserve its shutdown.

Compare this evidence with the separate [Qwen CUDA report](data/2026-10-16-bge-qwen-rerank-cuda-reviewed-pooled-6be18c0.json) and [original BGE CUDA report](data/2026-10-16-bge-original-windowed-cuda-rerank-reviewed-pooled-6be18c0.json).

Other probes, builds, tests and cache maintenance overlapped the CPU run. Its final report does not contain a full-run peak-memory measurement.

The owned CPU server exited cleanly. The production embedding owner was preserved.

The original EmbeddingGemma files are now verified through a public mirror. All 16 required files match the pinned Google checkpoint's public metadata by size and LFS SHA-256 or Git blob SHA-1. The [metadata](data/2026-10-16-embeddinggemma-original-mirror-metadata.json) and [download receipt](data/2026-10-16-embeddinggemma-original-mirror-download.json) record both pinned revisions. No token was used, and this does not verify authenticated access through the Google download endpoint.

The byte-verified original checkpoint passed the fixed 0.001 cosine tolerance against the BF16 dense GGUF on four published examples. The largest absolute difference was 0.000651624.

The [calibration](data/2026-10-16-embeddinggemma-original-cuda-calibration.json) used float32 CUDA SDPA with TF32 disabled, explicit search prefixes and normalized 768-dimensional vectors. Peak allocated CUDA memory was 1,270,470,656 bytes for this five-input probe.

The [final observation](data/2026-10-16-embeddinggemma-original-cuda-final-observation.json) records process exit.

This establishes the four-example comparison only. Original CPU inference, full-corpus numerical parity, controlled performance and deployment acceptance remain separate requirements.

## Conclusions

Hybrid improved primary-target recall on this draft set. The larger difference between public and control rows comes from lifecycle ordering. Neither observation proves that a reader received a bad answer: newer overview documents can be relevant, and the current labels may score them as zero.

Keep these results as a provisional baseline. Review the labels and report lifecycle effects separately before comparing candidate models. Verify older architecture facts before updating their dates. Blanket freshness changes would conceal the issue rather than establish current truth.

### Follow-up label review

An independent AI reviewer checked the 40 queries against the frozen corpus. The revised `tests/fixtures/agent_practice_docs_eval_queries.jsonl` adds 24 positive judgments across 22 queries, for 64 positive judgments overall. It has one grade-one, seven grade-two, and 56 grade-three judgments. Grade three means a direct substantive answer. Grade two means a significant partial answer. Grade one means relevant context or a pointer.

The review also corrected query `dg013` to ask about untracked Markdown when `index_untracked` is false. The default includes unignored untracked files. The author checked every proposed addition against its cited frozen section. The author reduced four proposed grades because the text gave only part of an answer or described the older response contract. Focused recheck found no actionable findings. The 19 evaluation-runner tests passed with the revised dataset.

The revised dataset SHA-256 is `9b4c0be0d44a98f0b28de035e121fd6f05b4c7c109a67e6c61b3b2409953173f`. The `draft-reviewed-pooled-v1` label retains provisional status. This is an AI-reviewed pool of relevant documents, not human gold labels or exhaustive judgments over every query/document pair. The original dataset remains in the frozen worktree. The original raw report and diagnostic control remain unchanged. Their metrics must not be attributed to the revised labels. The separate reviewed pooled run above supplies the required fresh baseline, including retrieval for the changed query.

## Next steps

1. Use the completed reviewed pooled baseline as the control. Retain its provisional scope and review further alternatives when evidence warrants them.
2. Preserve the frozen corpus and retain both public-search and backend-control measurements for model comparisons.
3. Reconcile the completed reranker and embedding trials into a measured decision, including the torch-free backend. Preserve the separate corpus reports, conversion failures and interface checks. A successful interface check alone does not establish corpus quality, controlled latency or Agent Practice Docs daemon integration.
4. Record measured quality, added latency, memory, startup and installation costs. Coordinate accepted deployment changes through the release plan.

The candidate interfaces and preprocessing must follow their primary model cards. The cards are [Qwen reranker](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B), [BGE reranker](https://huggingface.co/BAAI/bge-reranker-v2-m3), [Qwen embedder](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) and [EmbeddingGemma](https://huggingface.co/google/embeddinggemma-300m).

Authenticated EmbeddingGemma access through Google remains unverified. The later byte-verified mirror download and original-checkpoint calibration above resolve the source-identity and four-example numerical questions. The earlier public Q8 interface check remains separate evidence and supplies no corpus-quality conclusion.

## What this does NOT establish

- Accepted gold labels, exhaustive relevance judgments or general retrieval quality beyond these 40 draft queries.
- A model replacement decision or a reason to remove lifecycle ordering.
- Household latency, full fleet health, cold model startup or a controlled hardware benchmark.
- General candidate quality or controlled performance beyond the measured corpus and calibration scopes above. Downloading checkpoints alone does not test their inference.
- Deployment of the new search or writing contracts; installed 0.10.1 remains unchanged.
