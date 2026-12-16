---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: decision
Level: I1
---

# Retain bge-m3 CPU retrieval after the candidate trials

The measurements below apply to the tested October CPU setup. The current daemon also supports a [remote endpoint](../user-manual.md#remote-embedding-daemon-with-automatic-local-fallback). The default model remains `BAAI/bge-m3`.

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** decision-record
- **Read when:** choosing whether the measured embedding, reranking or torch-free candidates should replace production retrieval.
- **Search terms:** bge-m3, Qwen, EmbeddingGemma, reranker, CPU, CUDA, GGUF, measured decision
- **Relates to:** [retrieval baseline](../research/2026-10-16-real-corpus-retrieval-baseline.md), [candidate research](../research/2026-10-04-retrieval-stack-alternatives.md), [roadmap](../plans/2026-10-16-roadmap-completion.md)

## Context

The named candidates have now run against the frozen 37-document corpus and 40 reviewed pooled queries. The judgments remain provisional AI review, with 64 positive judgments. They are neither human gold labels nor exhaustive relevance judgments. Public-search scores include lifecycle presentation; backend-control results remain separate in the reports.

The baseline uses the installed shared CPU bge-m3 owner. Its public nDCG@10 is 0.427894, Recall@1 is 0.095833 and Recall@10 is 0.925000. The following rows use the same reviewed query set. Added time measures only reranking per query, excluding embedding and other retrieval work.

| Candidate | Public nDCG@10 | Recall@1 | Recall@10 | Mean added reranking time |
|---|---:|---:|---:|---:|
| [BGE + Qwen reranker, CPU](../research/data/2026-10-16-bge-qwen-rerank-cpu-reviewed-pooled-6be18c0.json) | 0.416960 | 0.033333 | 0.954167 | 645627.802 ms |
| [BGE + Qwen reranker, CUDA](../research/data/2026-10-16-bge-qwen-rerank-cuda-reviewed-pooled-6be18c0.json) | 0.422771 | 0.033333 | 0.962500 | 3358.006 ms |
| [BGE + original BGE reranker, CUDA](../research/data/2026-10-16-bge-original-windowed-cuda-rerank-reviewed-pooled-6be18c0.json) | 0.453894 | 0.083333 | 1.000000 | 9885.963 ms |
| [Qwen embedding, CUDA](../research/data/2026-10-16-qwen-embedding-cuda-none-reviewed-pooled-6be18c0.json) | 0.413314 | 0.108333 | 0.887500 | No reranker |
| [Qwen embedding + Qwen reranker, CUDA](../research/data/2026-10-16-qwen-embedding-cuda-qwen-rerank-reviewed-pooled-6be18c0.json) | 0.416701 | 0.033333 | 0.962500 | 3272.376 ms |
| [Gemma BF16 dense embedding, CUDA](../research/data/2026-10-16-embeddinggemma-bf16-dense-cuda-none-reviewed-pooled-6be18c0.json) | 0.428777 | 0.095833 | 0.900000 | No reranker |
| [Gemma BF16 dense + Qwen reranker, CUDA](../research/data/2026-10-16-embeddinggemma-bf16-dense-cuda-qwen-rerank-reviewed-pooled-6be18c0.json) | 0.429863 | 0.033333 | 0.962500 | 3304.837 ms |

These are active-host observations, not controlled CPU/GPU speed comparisons. Qwen CPU and CUDA quality differ slightly despite using the same artifact and baseline. The original BGE reranker covers full documents using 8,192-token pairs, 256-token overlap and maximum window logits. Qwen uses a different full-context policy. Candidate embedding runs with reranking reused their exact encoding caches; their null encoding timings are not new latency measurements.

The torch-free prototype uses the regular daemon lifecycle under a separate experimental protocol and socket partition.

The [Qwen embedding trial](../research/data/2026-10-16-qwen-embedding-cpu-daemon-result.json) passed its one-pair numerical check without Torch or SentenceTransformers. Its owner startup took 0.051 seconds, model load took 2.920 seconds, and observed llama-server high-water memory was 4,913,364 kB.

Those values cover one CPU trial. They do not establish cold disk-cache behavior.

The [BGE reranker trial](../research/data/2026-10-16-bge-reranker-cpu-daemon-result.json) also served two invented pairs through the experimental daemon without either Python package. Its conversion failed the fixed 0.001 logit tolerance, with maximum error about 0.027403.

Successful transport does not resolve that failure.

The [original Gemma calibration](../research/data/2026-10-16-embeddinggemma-original-cuda-calibration.json) passed the fixed 0.001 cosine tolerance against the BF16 dense GGUF on four published examples. Peak allocated CUDA memory was 1,270,470,656 bytes for that five-input probe. All 16 required source files matched the official pinned metadata through a public mirror. This establishes neither full-corpus numerical parity nor authenticated Google download access. The [Q8 comparison against the original](../research/data/2026-10-16-embeddinggemma-q8-original-comparison.json) still fails the same tolerance, with maximum error about 0.001776.

The [installation footprint](../research/data/2026-10-16-runtime-installation-footprint.json) records the existing files without installing anything. CPU llama.cpp build binaries and libraries occupy 24,316,455 apparent bytes. The private 40-package base environment occupies 46,061,503 apparent bytes and contains neither Torch nor SentenceTransformers. The CUDA-enabled development environment's Torch package alone has 1,131,037,917 apparent bytes. These are payload measurements, not comparable clean installation totals or incremental disk savings. They exclude model weights and omit system-library costs; shared caches, hard links, reflinks and compression affect physical storage. No controlled installation-time comparison was performed.

A later [paired CPU installation](../research/data/2026-10-16-paired-cpu-installation-footprint.json) uses two fresh environments with the same candidate wheel, Python, and constraints.

The 40-package base has 40,345,970 apparent bytes. The 65-package semantic environment has 1,083,549,266 apparent bytes.

Both pass dependency validation, all common package versions match, and all 56 Agent Practice Docs Python modules are identical. The semantic environment uses CPU-only Torch.

These totals exclude model weights, the shared interpreter, and system libraries. The base still needs the separately measured llama.cpp runtime for local inference.

Installation largely reused cached packages. This is an installed-payload comparison rather than a cold-download timing benchmark.

## Decision

Keep the shared bge-m3 CPU owner and current retrieval defaults. Do not add a default reranking stage or deploy an embedding or runtime replacement from these trials.

The main agent makes this measured deployment decision under the owner's roadmap-completion request. It is not a new owner approval.

Qwen reranking adds substantial measured latency and lowers public nDCG on the BGE baseline. Qwen embedding raises Recall@1 but lowers both nDCG and Recall@10. Gemma's small nDCG increase comes with lower Recall@10; adding Qwen reranking lowers Recall@1. The original BGE reranker improves nDCG and Recall@10, but costs about 9.9 seconds per query on this CUDA run and reduces Recall@1. This provisional pool supplies insufficient evidence to accept those trade-offs for default interactive retrieval.

Retain the torch-free prototype as an experiment. Its working embedding and reranking interfaces do not establish an accepted production replacement. The BGE conversion fails numerical calibration, and the measured size advantages do not remove the quality, preprocessing and operational differences.

## Consequences

The roadmap's conditional replacement deployment is declined for this run.

Task 4 and the roadmap remain active. This decision does not close their remaining comparison and verification requirements.

The comparison reports, negative calibration results, and CPU/GPU benchmark options remain available.

Existing production indexes, model identity, and CPU policy stay in place. The separate source release and consumer verification obligations remain open.

Reopen replacement work when an explicit product decision accepts a latency/quality trade-off or stronger relevance evidence supports one. A future candidate still needs numerical checks, full input coverage, a controlled cost comparison and consumer acceptance before deployment. This decision makes no claim about unmeasured original-model CPU corpus runs, all-corpus numerical parity or production readiness of the experimental backend.

## Supersedes / Superseded-by

None. This records the outcome of the current candidate trials and preserves the earlier research and its evidence.
