# Task E Working Notes

**Status:** DONE

## Steps executed

1. Created `tests/fixtures/eval_corpus/` with 10 markdown docs per spec.
2. Created `tests/fixtures/eval_queries.jsonl` with 13 queries (6 exact, 7 paraphrase).
3. Created `tests/test_eval.py` — reporting harness, skip when EMBED_AVAILABLE=False.
4. Fixed 3 unused imports (SqliteFtsBackend, Node, Status) flagged by ruff — these were in the spec template but not needed at runtime.
5. Ran eval: lexical 0.462 / hybrid 0.962 / Δ=+0.500.
6. Full suite: 74 passed. ruff: clean. basedpyright: 0 errors.
7. Added "Hybrid Search (optional)" section to README.md after Usage section.
8. Created `.superpowers/sdd/hybrid-report.md` with all real data.

## Key finding

Hybrid dominates on all 7 paraphrase queries. Lexical gets 0.00 on every
paraphrase (expected — BM25 can't bridge vocabulary gap). Query 8 ("how old
are the specs") gets 0.50 hybrid recall because the k=5 window only surfaces
one of the two expected docs; still a win vs lexical 0.00.
