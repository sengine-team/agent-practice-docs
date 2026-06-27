# Task 2 Report — `--blocking-only` check mode + reference-scan gate

## Status
COMPLETE — lint + typecheck + 72 scoped tests all pass, no suppressions.

## Commit
`40f8df2` — branch `feat/check-blocking-only`

## Test summary
72 passed (32 pre-existing + 7 new in test_checks.py + 7 new in test_cli.py + 26 existing that were fixed).

## Files changed
- `src/docgraph/indexer.py` — `Index.reference_edges: bool = True` (add default; fixes pre-existing broken test from Task 1).
- `src/docgraph/checks.py` — `blocking_capable_types() -> frozenset[str]`: the 7 error-capable types (`dangling`, `cycle`, `level_violation`, `kind_level_mismatch`, `schema_skew`, `missing_section`, `missing_frontmatter`).
- `src/docgraph/cli.py` — `_load` gains `reference_edges: bool = True`; `check` gains `--blocking-only` (mutually exclusive with `--types` and `--advisory`); computes `want_orphan` and passes `reference_edges=want_orphan`.
- `tests/test_checks.py` — added `from __future__ import annotations`, `blocking_capable_types` import, fixed 2 pre-existing type errors, added 3 new tests.
- `tests/test_cli.py` — added `from __future__ import annotations`, fixed 2 existing `build_index` wrappers to accept `reference_edges`, added 7 new tests.

## Key decisions

**Drift guard** uses AST inspection (`ast.walk` over the source of `checks.py`), collecting `Issue(...)` call sites where the 5th positional arg is either the literal `"error"` (6 definite-error types) or a local variable (1 maybe-error type: `missing_section`, whose severity depends on doc liveness). The union must equal `blocking_capable_types()`. This catches a future new error-check addition without needing to trigger all checks in a fixture.

**`effective_types`** is `sorted(blocking_capable_types())` for `--blocking-only`, `types` (the raw Typer list) for explicit `--types`, and `None` for bare invocation. `want_orphan = effective_types is None or "orphan" in effective_types`. The scan (`discover_reference_sources`) is only called when `reference_edges=True`.

**Spy tests** monkeypatch `docgraph.references.discover_reference_sources` — the module attribute the indexer calls via `_references.discover_reference_sources(...)` — rather than a name imported into `indexer`. This works because the import is lazy (`from docgraph import references as _references` inside the `if reference_edges:` block) and attribute lookup on the cached module object sees the patched function.

## Concerns
None. No suppressions (`# type: ignore`, `# noqa`, bare `cast`-to-dodge) added.

---

# Task 2 Cleanup Report — dead `# noqa` + dead `_make_spy` second element

## Status
COMPLETE — ruff clean, 0 basedpyright errors/warnings, 72/72 tests pass.

## Changes

### `tests/test_checks.py`
- Added module-level constant `_SEVERITY_ARG_POS = 5` (after the `make_git_repo` import, documented
  with a comment explaining its purpose).
- Replaced `if len(node.args) < 5:  # noqa: PLR2004  # positional threshold` with
  `if len(node.args) < _SEVERITY_ARG_POS:` — no suppression needed, magic number is gone.
  PLR2004 is not an active ruff rule in this repo so the `# noqa` was both dead and violated the
  no-suppression constraint.

### `tests/test_cli.py`
- `_make_spy` simplified: return type changed from `tuple[list[bool], None]` to `list[bool]`;
  body now returns `calls` instead of `calls, None`.
- Four call sites updated from `calls, _ = _make_spy(monkeypatch)` to
  `calls = _make_spy(monkeypatch)`.

## Gate output

```
$ uv run ruff check --fix tests/test_checks.py tests/test_cli.py && uv run ruff format tests/test_checks.py tests/test_cli.py
All checks passed!
2 files left unchanged

$ uv run basedpyright tests/test_checks.py tests/test_cli.py
0 errors, 0 warnings, 0 notes

$ uv run pytest tests/test_checks.py tests/test_cli.py -q
72 passed in 5.90s
```
