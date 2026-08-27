---
Status: retired
Owner: agentic-docs-maintainer
Created: 2026-07-11
Last verified: 2026-08-26
Kind: plan
Level: I1
---

# Implementation plan: native writing standard, freeze contract, and zero-config exposure

## Agent Index

- **Kind:** plan
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-08-26
- **Audience:** how-to
- **Read when:** implementing the writing-standard spec — vendoring the standard as package data, deriving frozen regions from parser config, or exposing the `communication`/`doc` scopes over CLI + MCP
- **Search terms:** writing standard, frozen regions, freeze contract, communication scope, zero-config, writing verify, package data, vendored standard, standard_version
- **Relates to:** [writing-standard spec](../specs/2026-07-11-writing-standard-integration-design.md)
- **Evidence:** `src/docgraph/parse.py`, `src/docgraph/config.py`, `src/docgraph/checks.py`, `src/docgraph/server.py`, `src/docgraph/cli.py`, `src/docgraph/repo.py`, `pyproject.toml`, plus the writing-docs plugin (external, in the shared-devtools repo)

## Goal

Ship docgraph as the source of truth for the writing standard: vendor the standard as package data, derive the machine-region freeze list from parser + config, and expose `communication` (zero-config) and `doc` (repo-scoped) over CLI and MCP — then invert the writing-docs plugin into a pinned consumer. Scope boundary: no LLM agent in docgraph, no parse-contract change, no `schema_version` bump.

## Architecture

Three layers from the spec (content → derivation → exposure), reshaped by the red-team of the spec:

1. **Content** — canonical standard files under `src/docgraph/writing/data/`, loaded via `importlib.resources`. The plugin does **not** byte-match a single canonical file; instead docgraph owns a `communication-standard.md` core, and the plugin's `readability-rule.md` is assembled as `plugin-header + shared-core`, with the core pinned by `standard_version` + content hash (R3, R4).
2. **Derivation** — `compute_frozen_regions(text, cfg)` in `src/docgraph/writing/standard.py`. This is **new span logic**, not a read of existing parser output: `parse._parse_metadata` / `_parse_agent_index` return attribute dicts with no line spans today, so we add span-returning variants (R1). Regions are matched downstream by slug/kind, never by raw line range (R8).
3. **Exposure** — a `writing` Typer group (CLI) and new MCP tools/resources/prompt. The `communication` path must never call `repo.resolve_repo` (which raises without a `.git` ancestor) — that is the actual zero-config blocker, not `Tools.get` (R2).

Load-bearing invariants:
- `communication` scope reads package data only — no repo, index, config, or git access.
- Frozen `required_heading`/`linked_heading` regions cover the **heading line only**, never the section body (else the editor cannot rewrite the prose it exists to rewrite) (R8).
- Freeze both frontmatter and Agent Index whenever both are present, regardless of precedence (unchanged from spec; keep the coupling note).

## Tech Stack

- **Language / runtime:** Python 3.12
- **Key libraries:** Typer (CLI), FastMCP (`mcp`), markdown-it-py (parser), `importlib.resources` (package data — new pattern here)
- **Test harness:** pytest (+ pytest-xdist)
- **Other tooling:** hatchling build; ruff; basedpyright strict; a byte/hash sync test in shared-devtools' dist pipeline

## Global Constraints

- **C1 — No parse-contract change.** Add span-returning helpers alongside `_parse_metadata`/`_parse_agent_index`; do not alter their return types or `_node_from`. The existing suite must stay green (no `schema_version` bump).
- **C2 — `communication` is hermetic.** Its CLI and MCP paths must not import or call `resolve_repo`, `load_config` against a repo, or the index. Enforced by a test run from a non-git temp dir.
- **C3 — Freeze more, never less.** The region list is advisory-to-freeze-more; `dangling`/`field_conflict` remain independent backstops. Unparseable input still freezes frontmatter if the `---` fence is intact.
- **C4 — Runtime authority + pinned fallback (decided).** Inside a docgraph repo the plugin queries `docgraph writing standard` live — docgraph is the real single source when present. The vendored copy is the offline fallback only, stamped with the canonical `standard_version` + sha256; a drift test fails when the pin falls behind. "Single source of truth" = authoritative-when-present, pinned-when-absent. No build-time fetch of docgraph's tree into shared-devtools, and no CI dependency on docgraph installed in shared-devtools.
- **C5 — Content freeze.** `communication` content is the six criteria + audience frame + fidelity + avoided-words only. New rules require a `standard_version` bump and a spec, not an ad-hoc edit.

---

## Task 1 — Spike: prove the three shaky claims before building (R1, R2, R3)

**Files:**
- referenced: `src/docgraph/parse.py`, `src/docgraph/repo.py`, `src/docgraph/server.py`, `/workspaces/shared-devtools` dist pipeline

**Interfaces:**
- in: current parser, server, and shared-devtools build
- out: three go/no-go answers that shape Tasks 2–7

**Steps:**
- [x] Confirm span extraction: prototype `metadata_span(text)` and `agent_index_span(text)` returning 1-based inclusive line ranges from the same scan `_parse_metadata`/`_parse_agent_index` already do. Verify against a doc with fenced look-alikes and a doc with frontmatter but no Agent Index.
- [x] Confirm hermetic MCP path: prototype a FastMCP tool that returns package data **without** calling `resolve_repo`; run it against a server built over a non-git dir and confirm no `RepoResolutionError`.
- [x] Wire the decided cross-repo model (runtime authority + pinned fallback, C4): confirm shared-devtools cannot see docgraph's tree at build time; stamp the vendored core with `standard_version` + sha256; add the drift test that fails when the pin is behind. No live fetch, no CI dependency on docgraph. Record in the spec's Resolution section.

---

## Task 2 — Parser span helpers (R1, C1)

**Files:**
- modified: `src/docgraph/parse.py`
- created: `tests/test_parse_spans.py`

**Interfaces:**
- in: raw markdown text
- out: `metadata_span(text) -> tuple[int,int] | None`, `agent_index_span(text) -> tuple[int,int] | None` (1-based inclusive), plus reuse of `ParsedHeading.line/end_line`

**Steps:**
- [x] Add span helpers that share the existing fence/terminator/heading logic; do not change `_parse_metadata`/`_parse_agent_index` signatures.
- [x] Frontmatter span = the `---` open line through the closing `---`; return `None` when unclosed.
- [x] Agent Index span = the `## Agent Index` heading line through the last bullet before the block terminator.
- [x] Tests: fenced `---` that is not frontmatter; Agent Index inside a code fence (must be ignored, matching `_parse_agent_index`); doc with neither.

---

## Task 3 — Content as package data (R4, R9, C1)

**Files:**
- created: `src/docgraph/writing/__init__.py`, `src/docgraph/writing/standard.py`, `src/docgraph/writing/data/communication-standard.md`, `src/docgraph/writing/data/avoided-words.md`, `src/docgraph/writing/data/doc-editing-addendum.md`
- modified: `pyproject.toml` (assert wheel data inclusion), `src/docgraph/config.py` (only if a `writing` exclude assertion is needed)
- created: `tests/test_writing_content.py`

**Interfaces:**
- in: package data files, each with a `standard_version` integer in frontmatter
- out: `load_communication_standard()`, `load_avoided_words()`, `load_doc_addendum()`, `standard_version()` — all via `importlib.resources.files("docgraph.writing.data")`

**Steps:**
- [x] Extract the **communication core** from the plugin's `readability-rule.md`: the audience frame, the six criteria, fidelity — **excluding** plugin-operational sections (convention-file deferral, staging instructions, Provenance). Those stay in the plugin (R4).
- [x] Copy `avoided-words.md` verbatim as canonical; add `standard_version` frontmatter to both new canonical files.
- [x] Implement loaders with `importlib.resources`; surface `standard_version` from every loader.
- [x] Add a wheel-inclusion test (build or importlib check) proving `data/*.md` ships in the installed package.
- [x] Assert `src/docgraph/writing/data/*.md` is never picked up by docgraph's own index (discovery roots don't reach `src/`; add a regression assertion).

---

## Task 4 — Freeze derivation (R1, R6, R8, C3)

**Files:**
- modified: `src/docgraph/writing/standard.py`
- created: `tests/test_frozen_regions.py`

**Interfaces:**
- in: `compute_frozen_regions(text: str, cfg: Config) -> list[FrozenRegion]`
- out: `FrozenRegion(kind, line_start, line_end, slug, reason)`

**Steps:**
- [x] `frontmatter` region from `metadata_span`; present when the `---` fence opens.
- [x] `agent_index` region from `agent_index_span`; present when `cfg.convention == "agent-index"`.
- [x] `required_heading` regions from `cfg.workflow.required_sections.get(kind, [])` (**not** `cfg.required_sections`), gated on `cfg.workflow.enabled` — **decided: honor the gate** so the freeze set exactly mirrors what `missing_section` enforces and the two can never disagree (R6). Region spans the **heading line only** (R8).
- [x] `linked_heading` regions from heading slugs referenced by `#slug` elsewhere in the graph; best-effort, heading line only.
- [x] Tests: `Config()` defaults freeze frontmatter + Agent Index, empty required set; `workflow.required_sections={spec:[...]}` (with the gate decision applied) yields a `required_heading` region for a `kind: spec` doc; unparseable input still yields the frontmatter region when the fence is intact.

---

## Task 5 — CLI `writing` group (R2, R5, C2)

**Files:**
- modified: `src/docgraph/cli.py`
- created: `tests/test_cli_writing.py`

**Interfaces:**
- in: `docgraph writing standard [--scope communication|doc] [--format text|json]`, `writing frozen-regions [FILE] [--repo PATH] [--json]`, `writing verify [--base GITREF] [--repo PATH] [--json]`
- out: a new `writing_app` registered via `app.add_typer(writing_app, name="writing")`

**Steps:**
- [x] Register `writing_app` alongside `migrate-docs`/`handoff`/`doctor`.
- [x] `standard --scope communication`: read package data only; **do not** call `_resolve_repo`/`load_config` (C2). `--scope doc` appends the addendum and, when a repo resolves, a freeze summary.
- [x] `frozen-regions FILE`: print `FrozenRegion` list (JSON) for one doc; no FILE prints the active region *kinds* under this repo's config.
- [x] `writing verify --base <ref>`: match regions by slug/kind across base and head (line numbers shift under edits — R8), byte-compare each matched region, fail on any diff. **Unresolvable-base behavior decided — split by intent (R5):** an explicit `--base` that does not resolve → hard-fail non-zero (it is an on-demand gate; a silent pass is a false green); a base inherited from the config default that does not resolve → advisory `workflow_config` + no-op, matching `enforce_frontmatter_on_touched`. Drop the spec's "matching `enforce_frontmatter_on_touched`" claim for the explicit case — it deliberately diverges.
- [x] Tests: `standard --scope communication` from a non-git temp dir returns body + `standard_version` (C2 guard); verify fails on an altered frozen region and passes when only prose changed.

---

## Task 6 — MCP exposure (R2, C2)

**Files:**
- modified: `src/docgraph/server.py`
- created: `tests/test_server_writing.py`

**Interfaces:**
- in: `build_server(repo)`
- out: tools `docgraph_writing_standard(scope, repo)`, `docgraph_writing_frozen_regions(file, repo)`; resources `docgraph://writing/communication-standard`, `docgraph://writing/avoided-words`, `docgraph://writing/frozen-regions`; prompt `communication-standard`

**Steps:**
- [x] Register the `communication` tool/resource/prompt from static package data with **no `resolve_repo` call** on the communication path (R2, C2). Add them to the registration-callable guard block.
- [x] `doc`-scope / `frozen-regions` tools resolve a repo (via existing `resolve_repo`) and derive regions; on no repo, return the `communication` body + empty freeze list with a clear message rather than raising (spec error-handling).
- [x] Test: build a server over an empty/non-git dir and resolve the communication resource + tool + prompt without error (the MCP half of C2).

---

## Task 7 — Plugin becomes a pinned consumer (R3, R4, C4)

**Not verifiable from this repo.** This task's files live in the separate shared-devtools
repo, and [the paired spec](../specs/2026-07-11-writing-standard-integration-design.md)
records it as landed, so the boxes below carry that record rather than an in-repo check.

**Files:**
- modified: `/workspaces/shared-devtools/marketplace/plugins/writing-docs/skills/edit-for-readability/readability-rule.md`, `.../avoided-words.md`, `.../SKILL.md`, `agents/readability-editor.md`
- created: a sync/pin test in shared-devtools' test suite

**Interfaces:**
- in: docgraph's `communication-standard.md` core + `standard_version` + content hash
- out: plugin rule assembled as `plugin-header + shared-core`; skill queries docgraph when inside a docgraph repo

**Steps:**
- [x] Reshape `readability-rule.md` as plugin-header (staging, convention deferral, Provenance) over the shared communication core; stamp the core with the pinned `standard_version` + sha256 (C4). Same for `avoided-words.md`.
- [x] In a docgraph repo: `edit-for-readability` calls `docgraph writing frozen-regions <file>` + `docgraph writing standard --scope doc` and passes the region list + standard to `readability-editor`. Outside a docgraph repo: fall back to the vendored copy (behavior unchanged).
- [x] Add the drift test: fail the shared-devtools build when the pinned `standard_version`/hash is behind docgraph's canonical. This is a **pin check**, not a live fetch — the mechanism chosen in Task 1 (C4).

---

## Task 8 — Loop, docs, and resolution

**Files:**
- modified: `docs/specs/2026-07-11-writing-standard-integration-design.md`, intent-map (link this plan)

**Steps:**
- [x] Fix the spec's verified inaccuracies from the red-team: parser has no spans (R1), `resolve_repo` raises (R2), cross-repo sync has no live path (R3), `cfg.workflow.required_sections` + `workflow.enabled` gate (R6), and the `writing verify` / `enforce_frontmatter_on_touched` error-handling mismatch (R5).
- [x] Note in the spec that the "closed verification loop" requires `workflow.enabled` + `enforce_frontmatter_on_touched` (both off by default; on in this repo) so `missing_frontmatter` only fires in opted-in repos (R7).
- [x] Run the full suite (72-test parse/indexer baseline stays green — C1); set the spec `Status: accepted` and record the approving session/PR.

<!-- docgraph-retired
plan_id: c7c29c828fa4ac3164fa0fbc3be56927f881591d275c7d48bb645f7bcb4447a1
path: docs/plans/2026-07-11-writing-standard-integration-plan.md
action: retire_with_decision
replacement: docs/architecture/writing-standard.md
residual_intent: Task 7 lives in the separate shared-devtools repo and is not verifiable from here.
evidence: docs/architecture/writing-standard.md
-->
