---
Status: retired
Owner: docgraph
Created: 2026-07-01
Last verified: 2026-07-01
Kind: plan
Level: I1
---

# Audience Field

## Agent Index

- **Kind:** plan
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-07-01
- **Audience:** how-to
- **Read when:** implementing the D7 optional `Audience` reader-need field, or
  auditing how it was shipped
- **Search terms:** audience field, reader need, D7, find_docs filter,
  CONFLICT_FIELDS, Diátaxis
- **Relates to:** [templates & taxonomy design](../specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md)
- **Evidence:** `src/docgraph/indexer.py` (`_first_key`, `_node_from`);
  `src/docgraph/conflicts.py` (`CONFLICT_FIELDS`); `src/docgraph/search.py`
  (`SearchHit`, `_compact_row`, `search_docs`)

## Goal

Ship spec § D7: an optional, **unvalidated** `Audience` string field
(`reference | how-to | explanation | investigation | decision-record`) parsed
from frontmatter and the Agent Index, carried on the node, advisory-only in
`CONFLICT_FIELDS`, surfaced and filterable in `find_docs`, with the five
template lines uncommented. Explicitly out of scope: any conformance finding,
any default-injection/inference, value validation, FTS indexing of the field,
tombstone retention, and Audience lines for the two templates that never had
one (`docs/issues/`, `docs/feature-requests/`).

## Architecture

`Audience` mirrors `owner` exactly — the existing optional-scalar path, no new
subsystems. Parse already captures arbitrary `- **Key:** value` /
frontmatter rows into the attrs dicts, so the field flows: `_first_key`
promotion in `indexer._node_from` → `Node.audience: str | None` (pydantic, so
`model_dump` serialization is automatic) → `SearchHit.audience` +
`_compact_row` (shared by compact and agent_index views; snippet row gets the
same key for parity) → in-Python `audiences` filter in `search_docs` mirroring
the `kinds` filter → threaded through `server.find_docs`, the MCP
`docgraph_search` tool, and a CLI `--audience` option. `conflicts.py` needs
only the tuple entry: the default `_norm_scalar` casefold compare is correct
for a scalar, and every `field_conflict` is advisory by construction.

Load-bearing invariants: no inference-map entry (spec: absence is a no-op —
`_first_key`'s inferred fallback must never see an `audience` key); no
`checks.py` logic (no finding may fire); uncommented template lines must not
carry the trailing `# optional; values: …` guidance into the parsed value —
keep guidance in a separate HTML comment.

## Tech Stack

- **Language / runtime:** Python 3.12, uv
- **Key libraries:** pydantic (Node model), Typer (CLI), FastMCP (server)
- **Test harness:** pytest via `make test`
- **Other tooling:** ruff + basedpyright (writing-python gate), docgraph
  self-check (`docgraph check --strict` must stay 0)

## Global Constraints

- C1: TDD per layer; the full suite and `docgraph check --strict` stay green
  after every task (this repo's `missing_section` severity is `error`).
- C2: Work in an isolated worktree branched from local HEAD; single writer.
- C3: No behavior beyond spec § D7 — if a touchpoint invites validation,
  inference, or a new finding, the answer is no.

---

## Task 1 — Node field + promotion (parse → model → indexer)

**Files:**
- modified: `src/docgraph/model.py`, `src/docgraph/indexer.py`
- referenced: `src/docgraph/parse.py` (no change — generic key capture),
  `tests/test_parse.py`, `tests/test_model.py`, `tests/test_indexer.py`

**Interfaces:**
- in: parsed `agent_index` / `metadata` dicts already containing a normalized
  `audience` key when authored
- out: `Node.audience: str | None = None`, populated via
  `_first_key("audience", block, metadata, inferred)`

**Steps:**
- [x] Tests: parse captures `- **Audience:** how-to` and frontmatter
      `Audience:` (normalized key `audience`); node default is `None`;
      indexer promotes agent_index over frontmatter; absent field stays `None`
      with no warning or finding.
- [x] Add `audience` to `Node`; promote in `_node_from`.

---

## Task 2 — Advisory conflict entry

**Files:**
- modified: `src/docgraph/conflicts.py`
- referenced: `tests/test_conflicts.py`

**Interfaces:**
- in: `audience` present in both sources
- out: a `FieldConflict(field="audience", …)` advisory when they disagree
  (casefold scalar compare); nothing when equal or single-sourced

**Steps:**
- [x] Tests: mismatch yields the conflict; case-only difference does not;
      `"audience" in CONFLICT_FIELDS`.
- [x] Append `"audience"` to `CONFLICT_FIELDS`.

---

## Task 3 — Surface + filter in find_docs (search, server, CLI)

**Files:**
- modified: `src/docgraph/search.py`, `src/docgraph/server.py`,
  `src/docgraph/cli.py`
- referenced: `tests/test_search.py`, `tests/test_server.py`,
  `tests/test_cli.py`

**Interfaces:**
- in: `Node.audience` from Task 1
- out: `audience` key in compact/agent_index (and snippet, for parity) rows;
  `audiences: list[str] | None` filter in `search_docs` →
  `Tools.find_docs` → MCP `docgraph_search` → CLI `--audience`

**Steps:**
- [x] Tests: compact and agent_index rows carry `audience` (null when unset);
      `audiences=[…]` filters exactly like `kinds` (docs without the field are
      excluded when the filter is set); server tool and CLI flag thread it.
- [x] Add `SearchHit.audience`, `_compact_row`/snippet-row key, filter branch,
      and the three signature threads.

---

## Task 4 — Uncomment template lines (ship switch)

**Files:**
- modified: `docs/decisions/TEMPLATE.md`, `docs/plans/TEMPLATE.md`,
  `docs/research/TEMPLATE.md`, `docs/runbooks/TEMPLATE.md`,
  `docs/specs/TEMPLATE.md`

**Interfaces:**
- in: Tasks 1–3 shipped (a live template line before the engine parses it
  would be inert but misleading)
- out: each template offers `- **Audience:** <suggested value>` with the
  allowed-values guidance preserved as an adjacent HTML comment, NOT inline
  after the value

**Steps:**
- [x] Uncomment all five lines; keep `# optional; values: …` guidance out of
      the parsed value.
- [x] Verify a doc scaffolded via `docgraph new plan tmp-probe --dry-run`-less
      run parses with `audience` set and strict check stays 0 (then remove the
      probe).

<!-- docgraph-retired
plan_id: 920e597716ba922f0b768c42b6eaa97bd80271299c0dfd14d5bfae4a3621fb7a
path: docs/plans/2026-07-01-audience-field.md
action: retire_with_decision
replacement: docs/architecture/read-surface.md
residual_intent: Audience stays provisional in use: cut the field later if corpus use shows it never diverges from Kind.
evidence: docs/architecture/read-surface.md
-->
