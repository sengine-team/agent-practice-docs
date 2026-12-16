---
Status: active
Owner: NW
Created: 2026-10-04
Last verified: 2026-12-15
Kind: research
Level: I1
---

# Retrieval Stack Alternatives: Rerankers, Embedders, Serving, Peer Tools

The comparisons below represent the October candidate set. See the [measured CPU decision](../decisions/2026-10-16-retain-bge-cpu-retrieval.md) for the follow-up and the [retrieval reference](../architecture/retrieval-semantic.md) for current serving behavior.

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** investigation
- **Read when:** deciding whether to change agent-practice-docs's embedding model, add a
  reranking stage, replace or re-back the shared embedding daemon, drop the
  torch dependency, or compare agent-practice-docs with other local doc-search MCP servers.
- **Search terms:** reranker, cross-encoder, Qwen3-Reranker, bge-reranker-v2-m3,
  Qwen3-Embedding, EmbeddingGemma, bge-m3, text-embeddings-inference, TEI,
  llama.cpp, GGUF, torch-free, qmd, ragdocs, docs-mcp, claude-context, LanceDB,
  sqlite-vec, query expansion, retrieval eval.
- **Relates to:** [Retrieval & Semantic Stack](../architecture/retrieval-semantic.md)

## Goal

Find out whether better libraries or models now exist for agent-practice-docs's retrieval
job: local, hybrid (lexical + vector) search over a repo's markdown, served to
agents over MCP and a CLI, working the same on the host and inside dev
containers that share one GPU. The answer decides whether to replace agent-practice-docs,
replace parts of its stack, or leave it alone, and which change to try first.

## Method

- Read agent-practice-docs's current design: `README.md`, `pyproject.toml`,
  [retrieval-semantic.md](../architecture/retrieval-semantic.md) and the
  earlier [agent-memory-systems research](2026-06-25-agent-memory-systems-and-agent-practice-docs-extension.md),
  which covered memory systems, not the retrieval stack.
- Web search (2026-10-04) across four areas: local markdown-search MCP servers,
  embedding servers, open embedding and reranker models, and embedded vector
  stores. Sources are listed under each finding.
- **Limitation:** most rankings come from vendor and aggregator blogs, not
  independent benchmarks, and none were measured on agent-practice-docs's corpus. Treat
  benchmark numbers as indicative only. Nothing here was installed or run.

Baseline, for comparison: SQLite FTS5 (BM25) plus sqlite-vec chunk vectors from
BAAI/bge-m3 (1024-dim, dense only, via sentence-transformers and torch),
combined by normalized-weighted fusion; **no reranking stage** (no rerank code
in `src/`); a per-user Unix-socket embedding daemon so several containers share
one model copy in GPU memory, with lazy model residency.

## Evidence

### 1. No peer tool covers agent-practice-docs's scope; the closest ones cover retrieval only

| Tool | What it does | Relative to agent-practice-docs |
|---|---|---|
| **qmd** (Tobi Lütke) | BM25 + vectors + LLM reranking + query expansion over local markdown; CLI and MCP server; three small GGUF models via node-llama-cpp (EmbeddingGemma-300M, Qwen3-Reranker-0.6B, a query-expansion model) | Closest match and the best reference design. No link graph, no governance metadata. Runs without torch. |
| mcp-markdown-ragdocs | FAISS + Whoosh + graph traversal, optional cross-encoder | Similar idea, less mature |
| rag-mcp-server | Dense + BM25 with RRF; separate `rerank_results` tool (cross-encoder); embedded Qdrant | Reranking exposed as its own tool |
| docs-mcp | Bun/TypeScript; FTS5 + sqlite-vec fused by RRF | Almost agent-practice-docs's storage design |
| claude-context (Zilliz) | Code search: AST chunking, Merkle-tree incremental index, Milvus | Code rather than docs; needs a Milvus server |

None combines a markdown link graph, governed-doc lifecycle metadata, MCP/CLI
parity and a cross-container shared model.

Sources: [qmd architecture](https://mintlify.com/tobi/qmd/architecture/overview),
[qmd overview](https://www.heyuan110.com/posts/ai/2026-03-25-qmd-local-search-ai-agent-memory),
[ragdocs](https://glama.ai/mcp/servers/@andnp/ragdocs-mcp),
[rag-mcp-server](https://glama.ai/mcp/servers/gndwsxlzdy),
[docs-mcp](https://glama.ai/mcp/servers/qz0vqameuk),
[claude-context](https://glama.ai/mcp/servers/zilliztech/claude-context).

### 2. A reranking stage is the clearest gap

Every mature peer reranks the fused candidates with a cross-encoder or small
LLM; agent-practice-docs does not. Open options reported:

- **Qwen3-Reranker** (0.6B/4B/8B, Apache-2.0): reported top of the open-weight
  rerankers (about 77 average nDCG@10 on BEIR, per a blog leaderboard). The
  0.6B size is what qmd ships.
- **bge-reranker-v2-m3**: the most widely deployed open reranker and the usual
  baseline in LlamaIndex/Haystack/LangChain templates; same family as bge-m3.

Sources: [best rerankers 2026](https://futureagi.com/blog/best-rerankers-for-rag-2026/),
[open-weight rerankers 2026](https://presenc.ai/research/best-open-weight-reranker-models-2026),
[top reranking models](https://machinelearningmastery.com/top-5-reranking-models-to-improve-rag-results/).

### 3. bge-m3 is still competitive; newer embedders are worth a measured trial

- **Qwen3-Embedding** (0.6B/4B/8B, Apache-2.0): the 8B led the MTEB multilingual
  leaderboard in mid-2025; 32k-token context; Matryoshka output dimensions. The
  0.6B is the realistic size for a docs corpus.
- **EmbeddingGemma-300M**: smaller and faster; qmd's choice.
- **bge-m3**: still described as the best all-rounder, and it can emit dense,
  sparse and multi-vector outputs in one model. agent-practice-docs uses dense only.

Sources: [premai ranking](https://blog.premai.io/best-embedding-models-for-rag-2026-ranked-by-mteb-score-cost-and-self-hosting),
[BGE-M3 vs Qwen3-Embedding vs E5](https://wz-it.com/en/blog/best-embedding-models-german/),
[fast.io](https://www.fast.io/resources/best-embedding-models-for-rag-agents.md).

### 4. Off-the-shelf embedding servers don't beat the daemon outright

- **text-embeddings-inference (TEI)**, Hugging Face: GPU container, dynamic
  batching, HTTP; supports bge-m3, Qwen3-Embedding-0.6B and BERT-style
  rerankers such as bge-reranker. **It cannot serve Qwen3-Reranker**
  (`Qwen3ForSequenceClassification` unsupported), and it keeps the model
  resident, losing agent-practice-docs's lazy residency.
- **Infinity**: similar REST server with dynamic batching.
- **Ollama**: easy local `/api/embed`, but not built around rerankers.
- **llama.cpp's server**: serves GGUF models for embeddings and reranking. This
  is the runtime qmd's approach implies. Rerank support with Qwen3 GGUFs is
  believed current but was not verified here.

agent-practice-docs's Unix-socket daemon already shares one model across host and
containers through a bind-mounted socket. That also works under rootless Podman,
which local-desktop is considering. An HTTP server would need container-to-host
networking instead.

Sources: [TEI quick tour](https://huggingface.co/docs/text-embeddings-inference/quick_tour),
[TEI Qwen3-Reranker issue](https://github.com/huggingface/text-embeddings-inference/issues/643),
[Infinity](https://github.com/michaelfeil/infinity),
[Ollama embeddings](https://techsy.io/uk/blog/run-embedding-models-locally-with-ollama-cold-vs-warm-gpu).

### 5. sqlite-vec remains the right store at docs scale

sqlite-vec is pure C, embedded, has no server, and is safe for agent-practice-docs's
multi-process use. LanceDB (Lance columnar format, now also queryable from
DuckDB) and Qdrant Edge matter for much larger or multimodal corpora. Chroma
keeps its index in RAM and suits low-concurrency prototypes.

Sources: [Actian comparison](https://www.actian.com/blog/developer/comparing-embedded-vector-databases/),
[LanceDB vs Qdrant](https://aicoolies.com/comparisons/lancedb-vs-qdrant),
[Lance in DuckDB](https://duckdb.org/2026/05/21/testing-lance).

### 6. The torch dependency is the largest avoidable cost

The semantic extra pulls torch (torch 2.12.1+cu130 on local-desktop, about 3 GB
per environment). qmd shows a full hybrid + rerank pipeline on GGUF models with
no torch. On local-desktop this cost is paid per Python version: compiled wheels
aren't shared between the host's 3.13 and Noble's 3.12 in the shared uv cache.

## Conclusions

- **Confirmed (from sources):** no surveyed tool replaces agent-practice-docs's scope; peer
  tools converge on the same FTS5/BM25 + vector design, which validates the
  storage choice; mature peers add a reranking stage, which agent-practice-docs lacks;
  TEI can't serve Qwen3-Reranker.
- **Inferred, unmeasured:** adding a reranker is likely the biggest quality gain
  available; a newer embedder may help less than a reranker; a GGUF/llama.cpp
  backend could remove torch without losing quality.
- **Answer:** keep agent-practice-docs and its daemon. Change what runs behind the daemon
  (reranker first, then possibly the embedder and runtime), after measuring on
  agent-practice-docs's own corpus.

## Next steps

1. **Build a retrieval eval set from this corpus:** 30–50 real queries, each with
   the docs it should return; report recall@k and nDCG@10. Without it, model
   swaps are guesswork.
2. **Trial a reranking stage** over the fused top-N: Qwen3-Reranker-0.6B and
   bge-reranker-v2-m3, served by the existing daemon. Measure the quality gain
   against added latency.
3. **Trial Qwen3-Embedding-0.6B and EmbeddingGemma-300M** against bge-m3 on the
   same eval (re-embedding is cheap at docs scale), with and without the reranker.
4. **Prototype a torch-free backend** (llama.cpp with GGUF embedder + reranker)
   behind the daemon protocol; compare quality, VRAM, cold start and install size.
5. If 2–4 pay off, record the decision in the Agent Practice Docs decisions log and update
   [retrieval-semantic.md](../architecture/retrieval-semantic.md).

## What this does NOT establish

- That any listed model beats bge-m3 **on agent-practice-docs's corpus**. Leaderboards are
  general-purpose and mostly blog-reported.
- That llama.cpp's server reranks Qwen3 GGUFs correctly today, or how its
  quality compares with sentence-transformers for the same model.
- Anything about **code** retrieval beyond noting claude-context. agent-practice-docs
  indexes markdown.
- Latency or VRAM figures. Nothing was run.
