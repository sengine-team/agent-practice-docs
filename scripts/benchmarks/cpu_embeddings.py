"""Measure shared-daemon embedding calls with synthetic workflow text.

Warm the daemon before running this script. Timing excludes process startup and model loading.
Run with the client's connect-only environment and AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE=4.
Sample daemon cgroup memory externally after execution; client RSS is not model memory.
"""

from __future__ import annotations

import json
import statistics
import time
from typing import TypedDict

from agent_practice_docs.semantic.embedding import embed


class QueryResult(TypedDict):
    query_ms: list[float]
    query_median_ms: float
    query_max_ms: float


class BatchResult(TypedDict):
    words_per_document: int
    documents: int
    seconds: float
    documents_per_second: float


def benchmark_queries() -> QueryResult:
    queries = [
        "ComfyUI workflow submission timeout and duplicate jobs",
        "shared CPU embedding daemon without GPU memory use",
        "artifact downloads with subfolders and incomplete images",
        "ComfyUI service locking and safe cleanup",
        "workflow parameters and missing model validation",
    ] * 2
    durations: list[float] = []
    for query in queries:
        started = time.perf_counter()
        vector = embed.embed_query(query)
        durations.append((time.perf_counter() - started) * 1000)
        if vector is None or len(vector) != embed.DIM:
            raise RuntimeError("query embedding returned no valid vector")
    return {
        "query_ms": [round(duration, 3) for duration in durations],
        "query_median_ms": round(statistics.median(durations), 3),
        "query_max_ms": round(max(durations), 3),
    }


def benchmark_batch(words: int, count: int) -> BatchResult:
    sentence = (
        "The ComfyUI runner submits a workflow, records the prompt identifier, polls history, "
        "validates execution status, and retrieves complete output artifacts. "
    )
    text = " ".join((sentence * 100).split()[:words])
    documents = [text + f" Document {index}." for index in range(count)]
    started = time.perf_counter()
    vectors = embed.embed_documents(documents)
    elapsed = time.perf_counter() - started
    if (
        vectors is None
        or len(vectors) != count
        or any(len(vector) != embed.DIM for vector in vectors)
    ):
        raise RuntimeError("document embedding returned no complete valid batch")
    return {
        "words_per_document": words,
        "documents": count,
        "seconds": round(elapsed, 3),
        "documents_per_second": round(count / elapsed, 3),
    }


def main() -> None:
    print(json.dumps(benchmark_queries()), flush=True)
    for words, count in [(128, 8), (400, 8), (400, 16)]:
        print(json.dumps(benchmark_batch(words, count)), flush=True)


if __name__ == "__main__":
    main()
