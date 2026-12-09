"""Eval harness: top-5 recall comparison — lexical-only vs hybrid.

This is a REPORTING test — it always passes (no assertion on recall delta).
Run with: uv run pytest tests/retrieval/test_eval.py -v -s

The numbers are printed and must be recorded in .superpowers/sdd/hybrid-report.md.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TypedDict, cast

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.index.indexer import build_index

FIXTURES = Path(__file__).parents[1] / "fixtures" / "eval_corpus"
QUERIES = Path(__file__).parents[1] / "fixtures" / "eval_queries.jsonl"

TOP_K = 5


class EvalQuery(TypedDict):
    id: int
    query: str
    expected: list[str]
    type: str


def _make_eval_repo(tmp_path: Path) -> Path:
    """Set up a git repo with the eval corpus."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    corpus_dir = tmp_path / "docs"
    corpus_dir.mkdir()
    for src in FIXTURES.glob("*.md"):
        (corpus_dir / src.name).write_text(src.read_text())
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "eval"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    return tmp_path


def _as_eval_query(value: object) -> EvalQuery:
    if not isinstance(value, Mapping):
        raise TypeError("eval query row must be a JSON object")
    row = cast("Mapping[str, object]", value)
    qid = row.get("id")
    query = row.get("query")
    expected = row.get("expected")
    qtype = row.get("type")
    if not isinstance(qid, int):
        raise TypeError("eval query id must be an int")
    if not isinstance(query, str):
        raise TypeError("eval query query must be a string")
    if not isinstance(expected, list):
        raise TypeError("eval query expected must be a list of strings")
    expected_items = cast("list[object]", expected)
    if not all(isinstance(item, str) for item in expected_items):
        raise TypeError("eval query expected must be a list of strings")
    if not isinstance(qtype, str):
        raise TypeError("eval query type must be a string")
    return {"id": qid, "query": query, "expected": cast("list[str]", expected_items), "type": qtype}


def _load_queries() -> list[EvalQuery]:
    queries: list[EvalQuery] = []
    with QUERIES.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                queries.append(_as_eval_query(json.loads(line)))
    return queries


def _stable_sort(results: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Sort by score descending, breaking ties by path ascending (deterministic)."""
    return sorted(results, key=lambda x: (-x[1], x[0]))


def _top5_paths(results: list[tuple[str, float]], k: int = TOP_K) -> list[str]:
    """Extract just the filename (not full path) from top-k results (stable sort)."""
    return [Path(p).name for p, _ in _stable_sort(results)[:k]]


def _recall_at_k(top_k_paths: list[str], expected: list[str]) -> float:
    hits = sum(1 for e in expected if e in top_k_paths)
    return hits / len(expected) if expected else 0.0


@pytest.mark.skipif(
    not __import__(
        "agent_practice_docs.semantic.embedding.embed", fromlist=["is_available"]
    ).is_available(),
    reason="semantic extra not installed — eval requires hybrid",
)
def test_eval_recall_hybrid_vs_lexical(tmp_path: Path) -> None:
    """Compute and print top-5 recall for lexical-only vs hybrid."""
    repo = _make_eval_repo(tmp_path)
    queries = _load_queries()

    # Build hybrid index
    t0 = time.perf_counter()
    hybrid_idx = build_index(repo, Config(roots=["docs"]), tmp_path / "hybrid.db")
    hybrid_build_time = time.perf_counter() - t0
    print(f"\n[eval] Hybrid index built in {hybrid_build_time:.2f}s")

    # Build lexical-only index (forced)
    import unittest.mock as mock

    from agent_practice_docs.semantic.embedding import embed as _embed

    with mock.patch.object(_embed, "is_available", return_value=False):
        lex_idx = build_index(repo, Config(roots=["docs"]), tmp_path / "lex.db")

    # Run queries
    lex_recalls: list[float] = []
    hybrid_recalls: list[float] = []

    print(f"\n{'ID':>3} {'Type':>10} {'Query':<40} {'Lex':>5} {'Hybrid':>6}")
    print("-" * 72)

    for q in queries:
        qid = q["id"]
        query_text = q["query"]
        expected = q["expected"]
        qtype = q["type"]

        # Lexical
        try:
            lex_raw = lex_idx.backend.search(query_text, statuses=None, limit=TOP_K * 2)
            lex_top = _top5_paths(lex_raw)
        except Exception:
            lex_top = []
        lex_r = _recall_at_k(lex_top, expected)
        lex_recalls.append(lex_r)

        # Hybrid
        hybrid_raw = hybrid_idx.backend.search(query_text, statuses=None, limit=TOP_K * 2)
        hybrid_top = _top5_paths(hybrid_raw)
        hybrid_r = _recall_at_k(hybrid_top, expected)
        hybrid_recalls.append(hybrid_r)

        mark = "✓" if hybrid_r > lex_r else ("=" if hybrid_r == lex_r else "✗")
        print(f"{qid:>3} {qtype:>10} {query_text:<40} {lex_r:>5.2f} {hybrid_r:>6.2f} {mark}")

    lex_mean = sum(lex_recalls) / len(lex_recalls)
    hybrid_mean = sum(hybrid_recalls) / len(hybrid_recalls)
    delta = hybrid_mean - lex_mean

    print(f"\n{'MEAN':>14}{' ':>40} {lex_mean:>5.2f} {hybrid_mean:>6.2f}  Δ={delta:+.2f}")
    print(f"\n[eval] Hybrid build time: {hybrid_build_time:.2f}s")
    print(f"[eval] Lexical top-5 recall@{TOP_K}: {lex_mean:.3f}")
    print(f"[eval] Hybrid  top-5 recall@{TOP_K}: {hybrid_mean:.3f}")
    print(f"[eval] Delta (honest, fixed lexical baseline): {delta:+.3f}")
    print(
        "[eval] NOTE: Earlier report showed Δ=+0.50 vs lexical, but that baseline was inflated "
        "by an AND-crippled FTS5 query (multi-word queries matched 0 docs). "
        "With fts_query() OR tokenization the lexical baseline is now fair."
    )
    if delta > 0:
        print(f"[eval] HYBRID WINS by {delta:+.3f}")
    elif delta == 0:
        print("[eval] TIE — lexical and hybrid recall are equal on this corpus")
    else:
        print(f"[eval] LEXICAL WINS by {-delta:.3f} — hybrid regressed")

    # No hard assertion on delta — this is reporting
    # But we do assert hybrid doesn't catastrophically regress vs the FIXED lexical baseline
    assert hybrid_mean >= lex_mean - 0.1, (
        f"Hybrid recall {hybrid_mean:.3f} regressed badly vs fixed-lexical {lex_mean:.3f} (>{0.1} drop)"
    )
