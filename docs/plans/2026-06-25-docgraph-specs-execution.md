---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: plan
Level: C1
---

# Docgraph Specs Parallel Execution Plan

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-25
- **Read when:** executing the open docgraph specs (dogfood-hardening,
  repo-wide-discovery, doc-migrator fan-out, token-efficient summary mode) as
  parallel worktree tracks with rebase-merge to master.
- **Search terms:** parallel worktrees, rebase merge, execution plan, dogfood
  hardening, evidence edge, doc-retirer, semantic daemon, non-md referral,
  summary mode, doc-migrator fan-out.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to execute EACH track in its own worktree, and superpowers:using-git-worktrees to create the worktrees. Steps use checkbox (`- [ ]`) syntax. This plan's tracks are designed to be FILE-DISJOINT so they run concurrently and rebase-merge to master without conflicts — read "Execution model" before dispatching.

**Goal:** Land the open docgraph engine fixes (the 4 dogfood-hardening findings + the deferred non-md reverse-referral) as independent, file-disjoint worktree tracks merged to master, and stage the two not-build-ready specs (doc-migrator fan-out, token-efficient summary mode) as gated follow-on tracks.

**Architecture:** One git worktree per track, each owned by one subagent. Wave-1 tracks touch disjoint source files, so they run in parallel and rebase onto latest master before a fast-forward/merge — no cross-track conflicts. Wave-2 tracks are gated on Wave-1 because they either fold workarounds for the bugs Wave-1 fixes, or depend on a Wave-1 surface. Each track is TDD: failing test → minimal fix → green → commit.

**Tech Stack:** Python 3.13, uv, pytest, ruff, basedpyright; docgraph engine (`src/docgraph/`), FastMCP server, Typer CLI; SQLite/FTS5/sqlite-vec; the `superpowers` skill suite for execution.

## Global Constraints

- Python ≥ 3.11 (floor), target 3.13. Use `uv` for all package management; never pip/venv directly. Run tests with `uv run pytest`.
- TDD per task: write the failing test first, run it red, implement minimally, run it green, commit. Frequent commits.
- **Do not break these engine invariants surfaced by the adversarial review:**
  - `Tools.status()` / CLI `status` MUST NOT import torch/sentence_transformers and MUST keep returning lexical-shaped fields when semantic is unloaded — `tests/test_server.py` runs status in a subprocess and asserts no semantic import. Surface semantic state via lightweight daemon IPC or a persisted marker, never by loading `embed` in the status process.
  - MCP↔CLI parity is the tested release contract: any new flag/param must appear on both `docgraph_*` MCP tools and the CLI command, with matching JSON shape.
  - Evidence/convention edges may point at non-doc source files (e.g. `` `src/docgraph/hybrid.py` ``); keep a filesystem existence check (`(repo_root / dst).exists()`), do not switch to `dst in known`.
  - Non-markdown reference edges must be emitted ONLY when the target resolves (`dst in known` and any anchor in `heading_index[dst]`); never emit an unresolved/dangling non-md edge (spec §Error Handling).
  - `doc-retirer` apply self-runs reindex + `docgraph check --strict` with rollback; keep that. Do not make a legitimate move/delete un-appliable by leaving real dangling refs.
- Every status/lifecycle doc edit cites evidence; plan/spec status changes only on proven outcome.
- Skill edits: `dist/` is gitignored and rebuilt verbatim by `scripts/build_plugin.py` — DO NOT commit `dist/`. Validate skill changes with `make plugin-check` (or `make build-plugins-local`) + the packaging tests; keep every literal substring asserted by `tests/test_skills_present.py` and at least one `docs/process/...` reference.

---

## Done / Remaining summary (per spec)

| Spec | Status | Done | Remaining (this plan) |
|---|---|---|---|
| `docgraph-dogfood-hardening-design` | draft | nothing | F1 parse scope, F2 evidence-edge, F3 retirement safety, F4 semantic daemon (Tracks A/B/C/D) |
| `repo-wide-doc-discovery-design` | partial | md discovery + per-file opt-out + MCP read boundary (`discover.py`, `server.py:220`, tests) | non-md reverse-referral: config + scanner + build_index integration (Track C) |
| `doc-migrator-fanout-design` | draft | nothing (skill unchanged) | spec corrections + RED baseline + skill TDD (Track E, gated) |
| `token-efficient-summary-mode-design` | draft | nothing | resolve 4 open design questions first (Track F design); implementation deferred |
| `single-semantic-model-daemon-design` | retired | shipped | none (retired) |
| `doc-cleanup-index-health-mcp-parity` | retired | shipped | none (retired) |
| `0001-self` | active | n/a placeholder | none |

**Adversarial-review corrections folded into the tasks below** (the specs mis-state several root causes):
- F1 real cause is the Agent-Index block terminator only matching `##` (level-2), so it never closes at `### entry` sub-headings — NOT "matches rows anywhere" and NOT `_parse_metadata`.
- F2 is largely a symptom of F1; its fix must preserve the existence check and support BOTH source-relative and repo-root-relative evidence paths (the repo's own convention uses repo-root-relative).
- F3 context-doc exclusion must be scoped to keep-file retirements (else move/delete dangling breaks strict), and threaded through `_reference_blockers` / `_plan_write_set_paths`.
- F4 the hard `SemanticDaemonError` only fires in forced mode; default mode falls back silently. The deeper bug: the `status` availability op triggers a full model load under a 30s client timeout, and `_can_connect` can't distinguish "ready" from "listening-but-busy".

## Execution model: parallel worktree tracks + rebase-merge

```dot
digraph tracks {
  rankdir=LR;
  master [shape=doublecircle];
  A [label="Track A parse.py"]; B [label="Track B doc_retire.py"];
  C [label="Track C indexer/config/references"]; D [label="Track D embed/server/cli"];
  F [label="Track F token-efficient DESIGN (doc-only)"];
  E [label="Track E doc-migrator skill"];
  master -> A; master -> B; master -> C; master -> D; master -> F;
  A -> master; B -> master; C -> master; D -> master; F -> master;
  A -> E [label="gates", style=dashed]; B -> E [style=dashed]; C -> E [style=dashed];
  E -> master;
}
```

Per-track protocol (the controller dispatches one subagent per track, each in its own worktree):

1. **Create the worktree** off current master: `superpowers:using-git-worktrees` (or `git worktree add .claude/worktrees/track-<X> -b track-<X> master`).
2. Execute the track's tasks TDD, committing each task.
3. **Before merging, rebase onto latest master**: `git fetch` (n/a local) then `git rebase master`. Wave-1 tracks are file-disjoint, so the rebase is conflict-free; run the FULL suite (`uv run pytest`) after rebase.
4. **Merge to master** fast-forward when possible: from the main checkout, `git -C <main> merge --ff-only track-<X>` (rebased ⇒ FF). If master advanced under a sibling track, the rebase in step 3 already linearized it.
5. After each merge, the controller reindexes the main checkout and runs `docgraph check --strict` to confirm the doc graph stays green.

**Merge order within Wave 1 does not matter for conflicts** (disjoint files). For review clarity, prefer A → C (F1 before F2's regression test is meaningful) but it is not a merge requirement.

---

## Wave 1 — parallel, file-disjoint (start all concurrently)

### Track A — Agent Index block scoping (Hardening F1)

**Files:**
- Modify: `src/docgraph/parse.py` (`_parse_agent_index`, the block-terminator regex `_LEVEL_TWO_HEADING` at ~`parse.py:14,116`)
- Test: `tests/test_parse.py`

**Interfaces:** Produces: unchanged public `parse_markdown` signature; `ParsedDoc.agent_index` now contains ONLY the genuine Agent Index keys.

- [ ] **Step 1 — failing test.** In `tests/test_parse.py` add `test_agent_index_stops_at_subsection_heading`: a doc with `## Agent Index` + real bullets, then a `### 2026-06-25 Entry` sub-heading followed by `- **Evidence:** x`, `- **Decision:** y` bullets. Assert `parsed.agent_index` has `kind`/`status`/etc. but NOT `evidence`/`decision`/`context`/`rationale`/`remaining_work`.
- [ ] **Step 2 — run red.** `uv run pytest tests/test_parse.py::test_agent_index_stops_at_subsection_heading -v` → FAIL (keys leak).
- [ ] **Step 3 — implement.** Change the Agent Index block terminator to break on any heading level ≥ 2 (e.g. `re.compile(r"^\s{0,3}#{2,6}\s+")`) instead of only `##`. Keep frontmatter parsing untouched.
- [ ] **Step 4 — run green + regression.** `uv run pytest tests/test_parse.py -v` → all pass (incl. `test_agent_index_block_parsed`, `test_agent_index_ignores_fenced_examples`, `test_agent_index_heading_must_be_exact`).
- [ ] **Step 5 — commit.** `feat(parse): scope Agent Index block to its own section`.

### Track B — Retirement self-link guard + context-doc report-only (Hardening F3)

**Files:**
- Modify: `src/docgraph/doc_retire.py` (`_scan_inbound_references` ~598-634; `_apply_reference_updates` ~718-741; `_reference_blockers` ~1173; `_plan_write_set_paths` ~1266; plan/manifest for report-only refs)
- Test: `tests/test_doc_retire.py`

**Interfaces:** Produces: retirement plans gain a report-only-references list; reference rewriting skips the replacement doc and configured append-only context docs (scoped to keep-file retirements).

- [ ] **Step 1 — failing tests.** Add `test_no_self_link_when_replacement_references_target` (replacement doc links the retired doc → that link is NOT rewritten to itself) and `test_retire_keeps_decisions_log_byte_identical` (retiring a keep-file spec cited by `docs/context/decisions.md` leaves decisions.md unchanged and surfaces the citation report-only).
- [ ] **Step 2 — run red.** `uv run pytest tests/test_doc_retire.py::test_no_self_link_when_replacement_references_target tests/test_doc_retire.py::test_retire_keeps_decisions_log_byte_identical -v` → FAIL.
- [ ] **Step 3 — implement.** In `_scan_inbound_references`, skip `source_path == replacement`; for keep-file retirements, classify configured context/append-only docs (`docs/context/decisions.md`, `intent-map.md`, `current-state.md`) as report-only instead of rewrite targets. Thread the exclusion through `_reference_blockers` (so excluded refs don't block) and `_plan_write_set_paths` (so excluded sources stay out of the write set), and add the report-only list to the plan + apply manifest. Do NOT exclude for `move_only`/`delete_after_retirement` (would dangle).
- [ ] **Step 4 — run green + regression.** `uv run pytest tests/test_doc_retire.py -v` → all pass (existing retirement/refusal/rollback tests included).
- [ ] **Step 5 — commit.** `fix(doc-retirer): no self-link; report-only references in append-only context docs`.

### Track C — Evidence-edge resolution + non-md reverse referral (Hardening F2 + repo-wide-discovery)

This track OWNS `indexer.py` + `config.py` to avoid the F2 / non-md collision. Do F2 first, then the non-md scanner.

**Files:**
- Modify: `src/docgraph/indexer.py` (evidence branch of `_convention_edges` ~234-265; new edge emission after the convention block ~317-323), `src/docgraph/config.py` (add `reference_include`/`reference_exclude`), `src/docgraph/scaffold.py` (`DOCGRAPH_TOML` new keys)
- Create: `src/docgraph/references.py` (scanner + `ReferenceMention`)
- Test: `tests/test_indexer.py`, `tests/test_config.py`/`tests/test_scaffold.py`, new `tests/test_references.py`, `tests/test_discover.py`, `tests/test_server.py` (referred_by assertions only — read-only, append)

**Interfaces:** Produces: `references.discover_reference_sources(...)`, `references.scan_file(rel, text) -> list[ReferenceMention]` (`ReferenceMention(src, dst, raw_target, anchor, source_line)`); `Config.reference_include/reference_exclude`.

F2 (evidence-edge), do first:
- [ ] **Step 1 — failing tests** in `tests/test_indexer.py`: `test_evidence_field_resolves_source_relative` (Agent Index `- **Evidence:** ../b.md` from a nested doc resolves, not dangling) and `test_evidence_field_can_point_at_source_file` (`` `src/x.py` `` still resolves via existence check).
- [ ] **Step 2 — run red.** `uv run pytest tests/test_indexer.py -k evidence_field -v` → FAIL.
- [ ] **Step 3 — implement.** Evidence branch: `dst = _norm_join(rel, path_part)`; `resolved = (repo_root / dst).exists()`; keep `external=True`. Support a repo-root-relative fallback (or leading-`/` = root) so the documented convention keeps working; update the `decisions.md` convention note in this commit.
- [ ] **Step 4 — run green.** `uv run pytest tests/test_indexer.py -v` → pass.
- [ ] **Step 5 — commit.** `fix(indexer): resolve evidence-field edges source-relative, preserve existence check`.

Non-md reverse referral, second:
- [ ] **Step 6 — config (red→green→commit).** Add `reference_include`/`reference_exclude` (defaults per spec §59-83) to `Config`; emit them in `scaffold.DOCGRAPH_TOML`; tests assert defaults + round-trip. Commit `feat(config): add reference scan globs`.
- [ ] **Step 7 — scanner (red→green→commit).** Create `src/docgraph/references.py`: `discover_reference_sources` reusing `discover._git_listed` + `DEFAULT_EXCLUDES`/dot-dir rules; `scan_file` matching `# Doc:`/`# Spec:` prefixes, markdown links (reuse `_MD_LINK_RE`), and GUARDED bare-`.md` tokens (reject URLs `http(s)://`, reject glob-magic tokens like those in `docgraph.toml`, cap line length, skip files over a size limit, decode `errors="replace"`). Tests in `tests/test_references.py` cover each syntax form + URL/glob/binary/oversize rejection. Commit `feat(references): non-md reference scanner`.
- [ ] **Step 8 — build_index integration (red→green→commit).** In `build_index`, after the convention-edge block, call the scanner and emit a `refers_to` Edge ONLY when `dst in known` (and anchor resolves) — never an unresolved/dangling edge. Tests: a `src/x.py` with `# Doc: docs/a.md` yields a resolved `refers_to` + a `referred_by` neighbor on `docs/a.md`; a mention to an ignored/excluded md yields NO edge and NO dangling; non-md src never appears in `find_docs`. Commit `feat(indexer): emit non-md reverse-referral edges`.
- [ ] **Step 9 — surfacing test (read-only).** `tests/test_server.py`: `doc_neighbors("docs/a.md", edge_kinds=["referred_by"])` returns the code path; `get_doc("src/x.py", include_body=True)` still returns `node: null`. Commit.
- [ ] **Step 10 — flip spec status.** Update `docs/specs/2026-06-24-repo-wide-doc-discovery-design.md` front-matter `partial → implemented` with evidence; bump `Last verified`. Commit `docs: mark repo-wide doc discovery implemented`.

### Track D — Semantic daemon handshake + honest status (Hardening F4)

**Files:**
- Modify: `src/docgraph/embed_daemon.py` (availability handshake / `status` op), `src/docgraph/embed.py` (`_ensure_daemon_available`: don't collapse timeout→None→"no result"; capture last `semantic_error`; optional auto-inproc fallback), `src/docgraph/server.py` + `src/docgraph/cli.py` (surface `semantic_error`/real backend via lightweight daemon IPC, NOT by importing the semantic stack)
- Test: `tests/test_embed.py`, `tests/test_embed_daemon.py`, `tests/test_server.py`, `tests/test_cli.py`, `tests/test_mcp_startup_smoke.py`

**Interfaces:** Produces: a non-blocking daemon availability handshake returning an explicit ready/loading/error state; status payload gains an optional `semantic_error` without importing torch in-process.

- [ ] **Step 1 — failing tests.** `tests/test_embed_daemon.py`: handshake/availability op returns an explicit state and does NOT block on a full model load (ready vs loading distinguishable); a busy/slow daemon is not misreported as "no result". `tests/test_embed.py`: `_ensure_daemon_available` records `semantic_error` on a daemon failure instead of silently dropping it.
- [ ] **Step 2 — run red.** `uv run pytest tests/test_embed_daemon.py tests/test_embed.py -k "available or handshake or semantic_error" -v` → FAIL.
- [ ] **Step 3 — implement.** Make the availability op non-blocking (return "loading/pending" instead of doing the model load inside the 30s-bounded request, or give it a dedicated longer timeout); have `request()` distinguish timeout-against-busy-daemon from a genuine empty result; have `_ensure_daemon_available` capture `last_semantic_error`. Surface it in `status` ONLY via daemon IPC / persisted marker.
- [ ] **Step 4 — green + invariant guard.** `uv run pytest tests/test_embed.py tests/test_embed_daemon.py -v`, then update `tests/test_server.py` + `tests/test_mcp_startup_smoke.py` for the new status shape WHILE preserving the no-torch-import assertion, and `tests/test_cli.py` for CLI parity. Run all of these green.
- [ ] **Step 5 — commit.** `fix(embed): honest daemon availability handshake + surfaced semantic_error`.

### Track F — Token-efficient summary mode DESIGN (doc-only, parallel-safe)

Token-efficient is NOT build-ready: 4 open questions, missing data substrate (no stored Agent Index; headings are slugs without line spans), and `server.py` collision. This track resolves the design only; implementation is a follow-on plan.

**Files:** Modify `docs/specs/2026-06-24-token-efficient-summary-mode-design.md` (resolve open questions in-place / add a decisions section). No code.

- [ ] **Step 1 — resolve D1:** are `get_doc_section`/`get_agent_index` new MCP tools or `body_mode`/`view` params on `docgraph_show`/`docgraph_search`? (Recommend: params, fewer surfaces to keep in parity.) Record the chosen tool/param names + return schemas.
- [ ] **Step 2 — resolve D2:** heading match semantics (exact/case-insensitive/slug) AND the substrate decision — `ParsedDoc` must emit per-heading text + start/end line spans (it currently emits only slugs). Specify that parser change.
- [ ] **Step 3 — resolve D3 (agent-index source: re-parse `index.bodies` vs persist on `Node`) and D4 (default view + per-skill limit).**
- [ ] **Step 4 — rewrite the spec** with concrete tool/param names, return schemas, char-count/truncation metadata, and an explicit MCP↔CLI parity table (note CLI `show` currently emits NO body — that gap must close). Keep `Status: draft` but remove the open-questions block; bump `Last verified`. Commit `docs(spec): resolve token-efficient summary mode open questions`.
- [ ] **Step 5 — emit a follow-on implementation plan stub** (`docs/plans/<date>-token-efficient-summary-mode.md`) with the task order parse-substrate → search views → server body_mode → CLI parity → skill guidance, flagged to serialize against any `server.py` work. (Plan authoring only; no code.)

---

## Wave 2 — gated

### Track E — doc-migrator fan-out skill (gated on Tracks A, B, C merged)

Gated because the spec folds three "process learnings" that are workarounds for the bugs A/B/C fix (e.g. "evidence paths must be repo-root-relative" becomes WRONG once Track C lands), and because the spec has factual errors and no RED baseline.

**Files:** `skills/doc-migrator/SKILL.md`; `tests/test_skills_present.py` (regression). NOT `src/`, NOT committed `dist/`.

- [ ] **Step 1 — correct the spec** `docs/specs/2026-06-25-doc-migrator-fanout-design.md`: remove the false "rebuild + commit dist" obligation (dist is gitignored; validate via `make plugin-check`); make the migrator fan-out conditional on proven worktree/index single-writer safety (analyzer fan-out is read-only and safe; per-doc WRITE fan-out into one worktree contradicts SDD — keep writes serial unless isolated); enumerate the FULL serial set (git worktree single-writer, index-DB single-writer incl. doc-retirer's internal reindex, inter-wave reindex barrier, intent-map/decisions writes); reconcile analyzer fan-out vs context-curator's first-sweep ownership; make the folded learnings version-aware (they describe pre-Wave-1 behavior). Commit.
- [ ] **Step 2 — RED baseline** (per `superpowers:writing-skills`): run a fresh-context subagent on a migration task under the CURRENT `skills/doc-migrator/SKILL.md`; record that it classifies serially and the verbatim rationalizations.
- [ ] **Step 3 — GREEN edit** `skills/doc-migrator/SKILL.md`: add the controller/worker model + analyzer fan-out step + fixed record schema + serial-boundary rule + version-aware learnings, as a positive recipe (not a prohibition table). Preserve every literal substring asserted by `tests/test_skills_present.py` and ≥1 `docs/process/...` reference. Lean on cross-references to `subagent-driven-development` (the skill is already ~860 words vs the <500 target).
- [ ] **Step 4 — REFACTOR + micro-test:** re-run the scenario with the revised skill; run a 5+-rep wording micro-test against a no-guidance control; close loopholes.
- [ ] **Step 5 — regression + validation gate:** add fan-out keyword assertions to `tests/test_skills_present.py`; run `uv run pytest tests/test_skills_present.py tests/test_plugin_packaging.py tests/test_install_packaging.py` and `make plugin-check`. Do NOT commit `dist/`. Commit the skill + test.

### Token-efficient implementation (gated on Track F design + Track D merged)

Out of scope for this plan beyond scheduling. Once Track F lands the resolved design and Track D's `server.py`/`cli.py` changes merge, execute the follow-on plan from Track F Step 5. It MUST serialize its `server.py`/`cli.py`/`Tools.get_doc` edits against any other server-touching work (no two tracks editing `Tools.get_doc` concurrently).

---

## Contention map (why the tracks are disjoint)

| File | Owning track | Other specs that want it | Resolution |
|---|---|---|---|
| `parse.py` | A | token-efficient (heading spans) | token-efficient deferred to follow-on; A owns it now |
| `doc_retire.py` | B | — | isolated |
| `indexer.py`, `config.py`, `references.py`, `scaffold.py` | C | (F2 + non-md both here) | single track owns the file family |
| `embed*.py`, `server.py`, `cli.py` | D | token-efficient (server.py) | token-efficient impl deferred; D owns server/cli now |
| `skills/doc-migrator/SKILL.md`, `tests/test_skills_present.py` | E | token-efficient T6 skill guidance | E gated; token-efficient skill guidance rides its own follow-on |

Wave-1 tracks A/B/C/D share NO source or test files → conflict-free parallel + rebase-merge.

## Self-Review

- **Spec coverage:** dogfood-hardening F1→A, F2→C, F3→B, F4→D; repo-wide-discovery non-md→C; token-efficient→F (design) + deferred impl; doc-migrator fan-out→E. Retired/placeholder specs need no task. ✓
- **Corrections folded:** F1 terminator (not "anywhere"), F2 existence-check preserved + dual path support, F3 keep-file-scoped exclusion, F4 forced-vs-default + non-blocking handshake + no-torch status. ✓
- **Parallel-safety:** Wave-1 file-disjoint; server.py and indexer.py each single-owned; skill test file single-owned (E). ✓
- **Not-build-ready honesty:** token-efficient gets a design track before code; doc-migrator gets spec-fix + RED baseline before the skill edit. ✓
