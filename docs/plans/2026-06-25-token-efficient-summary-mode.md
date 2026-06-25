---
Status: active
Owner: CT
Created: 2026-06-25
Last verified: 2026-06-25
Kind: plan
Level: I2
Supersedes: N/A
Promotes to: N/A
Disposition: TDD implementation plan for docgraph token-efficient summary mode (compact search views, get_doc body modes, parser heading substrate, CLI parity, skill guidance).
---

# Token-Efficient Docgraph Summary Mode - Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Use
> superpowers:test-driven-development for every task: write failing tests first,
> confirm failure, implement, confirm green. Steps use checkbox (`- [ ]`) syntax
> for tracking.

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I2
- **Read when:** implementing summary mode for docgraph retrieval payloads -
  parser heading spans, `find_docs` views, `get_doc` body modes, CLI parity,
  or the skill context-budget guidance.
- **Do not read when:** working on the semantic backend, embeddings/daemon, or
  doc lifecycle/retirement features unrelated to retrieval payload shape.
- **Search terms:** summary mode plan, body_mode, view, compact search,
  ParsedHeading, section read, truncation metadata, CLI show body, MCP CLI
  parity, max_snippet_chars.

**Design source:** `docs/specs/2026-06-24-token-efficient-summary-mode-design.md`
(decisions D1-D4, Section 4 schemas, Section 4.5 parity table).

**Goal:** Ship compact docgraph retrieval - `find_docs` views, `get_doc` body
modes with truncation metadata, a parser heading substrate, full CLI parity
(including closing the CLI `show` no-body gap), and skill guidance - without
weakening node-gating, `resolve_within`, MCP-to-CLI parity, or `docgraph check`.

**Tech stack:** Python 3.12, markdown-it-py, Typer, FastMCP, pytest, ruff,
basedpyright, `docgraph check --strict`.

---

## Global Constraints

These hold for every task. A task that violates one is not done.

- **Preserve MCP <-> CLI parity.** Every capability added to a tool gets a
  matching CLI flag in the same change wave (Section 4.5 of the spec is the
  contract). Tasks 3-5 land MCP and CLI for the same capability; do not ship one
  side only.
- **Preserve `get_doc` node-gating + `resolve_within` safety.** `resolve_within`
  runs first on every `get_doc` call. Any body-bearing key is populated only when
  the path resolves to an indexed doc node; a non-node path returns
  `node: null` and no body in every `body_mode`.
- **Preserve `docgraph check` semantics.** Snippets feed only `find_docs`
  output. No check reads snippet/view/body-mode data. Changing snippet shape or
  adding views must not change `docgraph check` results. After every task,
  `uv run docgraph check --strict --repo .` stays green.
- **Preserve `heading_slugs`.** `ParsedDoc.heading_slugs` keeps its exact current
  value (now derived from the new `headings` list) so `Node.headings`, the
  indexer `heading_index`, and link/anchor resolution are byte-for-byte
  unchanged.
- **Do not persist the Agent Index on `Node`.** `view=agent_index` /
  `body_mode=agent_index` re-parse `index.bodies[path]` on demand (D3).
- **Backward compatibility.** Default `find_docs` view stays `snippet`;
  `get_doc(include_body=true)` keeps returning the full body unchanged.
- **Serialize server-touching work.** ALL edits to `src/docgraph/server.py`,
  `src/docgraph/cli.py`, and `Tools.get_doc` must be serialized against any
  other branch touching those files (single-writer per file; rebase before
  merge). Tasks 3, 4, and 5 are sequential, not parallel, for this reason.

**Per-task gate** (run before commit):

```bash
uv run pytest -q <task-specific-tests>
make format-check
make typecheck
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph check --strict --repo .
```

---

## Task 1: Parser heading substrate

**Size:** S (one module + tests; no API surface change).

**Files:**

- Modify: `src/docgraph/parse.py`
- Modify/Test: `tests/test_parse.py`

**Behavior:**

- Add `ParsedHeading` dataclass: `text: str`, `slug: str`, `level: int` (1..6),
  `line: int` (1-indexed, `token.map[0] + 1`), `end_line: int` (1-indexed,
  exclusive).
- Add `headings: list[ParsedHeading]` to `ParsedDoc`.
- Derive `heading_slugs = [h.slug for h in headings]` so its value is unchanged.
- Compute `level` from the `heading_open` token tag (`h1`..`h6`).
- Section span rule: `end_line` = start line of the next heading whose
  `level <= this.level`, else `line_count + 1`.
- Reuse the existing token walk; `SlugCounter` and slug values are unchanged.

**Key test assertions:**

- For a fixture with `# A`, `## B`, `### C`, `## D`: lines and levels are
  correct; `B.end_line` is `D.line` (B's section includes C); `D.end_line` is
  `line_count + 1`.
- `heading_slugs` equals the pre-change output for several existing fixtures
  (regression guard on the derived field).
- A doc with no headings yields `headings == []` and `heading_slugs == []`.
- Heading text preserves inline content (e.g. `1. Problem`), slug uses
  `github_slug`.

---

## Task 2: `search.py` compact / agent_index views + `max_snippet_chars`

**Size:** S-M (pure function + tests; no MCP/CLI surface yet).

**Files:**

- Modify: `src/docgraph/search.py`
- Modify/Test: `tests/test_search.py`

**Behavior:**

- Add `view: str = "snippet"` and `max_snippet_chars: int = 160` to
  `search_docs(...)`.
- `snippet`: current behavior, but cap the snippet at `max_snippet_chars`
  (`0` = unlimited).
- `compact`: do not compute a snippet; rows carry no snippet text.
- `agent_index`: attach the re-parsed Agent Index map and the heading list
  (slug + text + line) for each hit, sourced from `index.bodies[path]` via
  `parse_markdown` (D3); no prose body.
- Unknown `view` raises `ValueError`.
- Ranking, lifecycle filtering, and `limit` are unchanged.
- Implementation note: either extend `SearchHit` with optional
  `agent_index`/`headings` fields left `None` for non-`agent_index` views and an
  empty/omitted snippet for `compact`, or return shaped rows. Keep the public
  ordering/filtering path identical.

**Key test assertions:**

- `view="compact"` rows have no snippet content and no body text.
- `view="agent_index"` rows include parsed Agent Index keys and headings with
  line numbers; still no prose body.
- `max_snippet_chars=20` truncates the snippet to <=20 chars; `0` leaves it
  uncapped; default `160` matches today's length.
- Unknown view raises `ValueError`.
- Same hits/order as the default path for a fixed query across views.

---

## Task 3: `server.py` `Tools.find_docs` / `docgraph_search` wiring

**Size:** S-M. **Serialize against other `server.py` work.**

**Files:**

- Modify: `src/docgraph/server.py`
- Modify/Test: `tests/test_server.py`

**Behavior:**

- Thread `view` and `max_snippet_chars` through `Tools.find_docs(...)` into
  `search_docs(...)`.
- Add `view: str = "snippet"` and `max_snippet_chars: int = 160` params to the
  `docgraph_search` MCP tool; default behavior is byte-for-byte today's output.
- For `compact`, drop the `snippet` key from the row dict; keep
  `reindexed_at`. For `agent_index`, include `agent_index` and `headings` keys.
- Keep `_ensure_fresh(semantic=True)` and the existing lock discipline.

**Key test assertions:**

- `docgraph_search(view="compact")` rows contain none of `snippet` and carry
  compact fields + `reindexed_at`.
- `docgraph_search(view="agent_index")` rows carry `agent_index` + `headings`.
- Default call (no `view`) is identical to current output (regression).
- Unknown view surfaces a validation error through the tool.
- Repo resolution (explicit/env/none) still works for the tool.

---

## Task 4: `server.py` `Tools.get_doc` / `docgraph_show` body modes

**Size:** M (the core feature). **Serialize against other `server.py` work.**

**Files:**

- Modify: `src/docgraph/server.py`
- Modify/Test: `tests/test_server.py`

**Behavior:**

- Add `body_mode`, `heading`, `start_line`, `end_line`, `max_chars`, keep
  `include_body`, to `Tools.get_doc` and the `docgraph_show` tool.
- Modes: `none`, `agent_index`, `headings`, `agent_index+headings`, `section`,
  `range`, `full` (spec Section 4.2 schemas).
- Precedence: effective mode = `body_mode` if `!= "none"`, else
  (`full` if `include_body` else `none`). Preserves `include_body=true` => full.
- `resolve_within` runs first (unchanged). Body-bearing keys populated only when
  `node is not None` (node-gating).
- `agent_index` / `headings` re-parse `index.bodies[rel]` via `parse_markdown`
  (D3); `headings` also returns `line_count`, `word_count`, `parse_warnings`.
- `section`: slug-match `heading` via `github_slug`; return
  `heading`, `heading_text`, `start_line`, `end_line`, `body`, and truncation
  metadata. Missing heading returns `error="heading_not_found"` +
  `available_headings` (no body).
- `range`: 1-indexed inclusive slice; validate (`>=1`, `start<=end`, within
  EOF) else `ValueError`.
- `max_chars` (`0` = unlimited): when a positive cap cuts a `section`/`range`
  body, set `truncated=true`, `returned_chars`, `total_chars`; `start_line`/
  `end_line` of the slice remain so the caller can request a narrower range.
- `full` returns the whole body, `truncated=false`, ignoring `max_chars`.
- Unknown `body_mode` raises `ValueError`.

**Key test assertions:**

- `body_mode="agent_index+headings"` returns Agent Index + headings and NO prose
  body.
- `body_mode="section", heading="Open Questions"` returns only that section;
  case-insensitive slug match; missing heading returns `available_headings`.
- `body_mode="range", start_line, end_line` returns the exact slice; invalid
  range raises.
- `max_chars=N` cutting output sets `truncated/returned_chars/total_chars`.
- Node-gating: a valid-but-non-node path returns `node: null` and no body for
  every `body_mode`; a path escaping roots raises via `resolve_within`.
- `include_body=true` (no `body_mode`) still returns the full body unchanged.
- `body_mode="full"` equals `include_body=true` output (plus truncation
  envelope keys).

---

## Task 5: `cli.py` parity (close the no-body gap)

**Size:** M. **Serialize against other `cli.py` work.**

**Files:**

- Modify: `src/docgraph/cli.py`
- Modify/Test: `tests/test_cli.py`

**Behavior:**

- `search`: add `--view {snippet,compact,agent_index}`,
  `--max-snippet-chars N`, and `--format {text,json}`. Human text default
  unchanged; JSON mode emits the same row shape as `docgraph_search`.
- `show`: today emits node JSON and **no body**. Add `--body-mode`,
  `--section NAME` (=> section + heading), `--range A:B` (=> range +
  start_line/end_line), `--max-chars N`, `--format {text,json}`. `--body-mode
  full` (or `--section`/`--range`) now emits a body - this closes the gap.
- CLI maps flags onto the same code path the MCP tool uses, so JSON output
  matches field-for-field.
- Reject conflicting flags (e.g. `--section` with `--range`) with a usage error.

**Key test assertions:**

- `docgraph search --view compact --format json` matches `docgraph_search(view=
  "compact")` field-for-field.
- `docgraph show PATH --body-mode full` emits a body (previously absent) -
  explicit regression for the gap.
- `docgraph show PATH --section NAME --format json` matches the MCP `section`
  payload; missing section lists `available_headings`.
- `docgraph show PATH --range 2:4 --max-chars N` returns the slice with
  truncation metadata in JSON.
- Invalid range / unknown view / unknown body-mode exit non-zero with an error.

---

## Task 6: Skill guidance + plugin artifacts

**Size:** S-M (docs + packaging; no Python logic).

**Files:**

- Modify: `skills/superpowers-adapter/SKILL.md`
- Modify: `skills/using-docgraph/SKILL.md`
- Review/Modify as needed: `skills/context-curator/SKILL.md`,
  `skills/doc-migrator/SKILL.md`, `skills/doc-retirer/SKILL.md`
- Modify if it documents the retrieval ladder: `DOCGRAPH.md`,
  `src/docgraph/scaffold.py`
- Modify/Test: `tests/test_skills_present.py`,
  `tests/test_plugin_packaging.py`, `tests/test_install_packaging.py`
- Run: `scripts/validate_plugin_artifacts.py`

**Behavior:**

- Add a "context budget discipline" section: `find_docs(limit=3,
  view="compact")` first, then `get_doc(body_mode="agent_index+headings")`, then
  `body_mode="section"` with a `max_chars` cap, then `full` only when needed;
  reindex same-turn after edits.
- State the shared `limit=3` default and that a skill MAY widen for broad sweeps
  (D4); keep mandatory governance reads intact.
- Regenerate/validate plugin artifacts so guidance actually ships.

**Key test assertions:**

- Packaging/skill-present tests still pass after edits.
- `scripts/validate_plugin_artifacts.py` passes.
- Any DOCGRAPH.md retrieval-ladder edits keep `docgraph check --strict` green.

---

## Execution Order and Parallelism

- Task 1 -> Task 2 are independent of the server and can land first.
- Task 3 -> Task 4 -> Task 5 are **sequential** (shared `server.py`/`cli.py`;
  Global Constraint: serialize server-touching work).
- Task 6 can be drafted in parallel but final tool/flag names must match the
  landed Tasks 3-5; rebase before merge.

## Final Verification

```bash
uv run pytest -q tests/test_parse.py tests/test_search.py \
  tests/test_server.py tests/test_cli.py \
  tests/test_skills_present.py tests/test_plugin_packaging.py
make format-check
make typecheck
uv run python scripts/validate_plugin_artifacts.py
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph check --strict --repo .
```

Report: per-task status, exact commands + results, any node-gating/parity/check
regressions first, advisory-only docgraph findings separately, final commit SHA,
and confirmation that nothing was pushed.
