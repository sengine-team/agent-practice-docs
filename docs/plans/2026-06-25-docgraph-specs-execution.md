---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: plan
Level: C1
---

# Docgraph Specs Parallel Execution Plan (v2)

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-25
- **Read when:** executing the open docgraph specs (dogfood-hardening,
  repo-wide-discovery, doc-migrator fan-out, token-efficient summary mode) as
  parallel worktree tracks with controller-serialized rebase-merge to master.
- **Search terms:** parallel worktrees, rebase merge, serialized merge, execution
  plan, dogfood hardening, evidence edge, doc-retirer, semantic daemon, auto
  inproc, non-md referral, summary mode, doc-migrator fan-out, uv sync, basedpyright.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to execute EACH track in its own worktree, and superpowers:using-git-worktrees to create the worktrees. Steps use checkbox (`- [ ]`) syntax. Tracks are designed file-disjoint and the CONTROLLER serializes every merge — read "Execution model" before dispatching.

**Goal:** Land the open docgraph engine fixes (the 4 dogfood-hardening findings + the deferred non-md reverse-referral) as independent worktree tracks merged to master, and stage the two not-build-ready specs (doc-migrator fan-out, token-efficient summary mode) as gated follow-on tracks.

**Architecture:** One git worktree per track, each owned by one subagent. Wave-1 tracks touch disjoint source AND test files (the v1 `test_server.py` overlap is removed). They run in parallel; the CONTROLLER owns a serialized merge critical section (rebase each branch onto the live master tip, run the full suite + lint + types, then `--ff-only`). Wave-2 tracks are gated. Each task is TDD.

**Tech Stack:** Python 3.13, uv (editable install via hatchling), pytest, ruff, basedpyright (strict); docgraph engine (`src/docgraph/`), FastMCP server, Typer CLI; SQLite/FTS5/sqlite-vec; the `superpowers` skill suite.

## Revision history

- **v2 (2026-06-25):** folds the red-team of v1. Fixes: (B1) removed the `tests/test_server.py` co-ownership between Tracks C and D; (B2) controller (not the tracks) owns the dogfood-hardening spec status flip, and `tests/test_dogfood.py` is documented as a repo-global gate; (M3) F4 now separates "honest status" from "restore semantic," and restores semantic via auto-inproc fallback + a mid-load-is-semantic test; (M4) corrected the no-torch-import invariant location (it is in `test_cli.py`, not `test_server.py`, and did not cover `status`); (M5) mandatory per-worktree `uv sync`, never copy `.venv`; (M6) controller-serialized merge replaces "rebase ⇒ FF"; (M7) ruff + basedpyright gate per track; (M8) F2 commits to ONE fallback (source-relative → repo-root) with a nested-doc test, and the F4 cross-worktree socket sub-finding is explicitly deferred. Plus the minors (Track B report-only field + fixture prereqs; repo-wide-discovery spec self-contradiction; decisions.md append-only; status keeps `backend:"lexical"`).

## Global Constraints

- Python ≥ 3.11 (floor), target 3.13. Use `uv` for all package management; never pip/venv directly. Run tests with `uv run pytest`.
- TDD per task: failing test first → run red → minimal fix → run green → commit. Frequent commits.
- **Per-worktree environment (M5):** before any `uv run`, each track MUST run `uv sync --group all-dev` in its OWN worktree (Track D adds `--extra semantic`). NEVER copy or reuse the main checkout's `.venv` — the main `.venv` is an editable install whose `.pth` points at the MAIN `src/`; a copied venv would silently test the wrong source. A fresh `uv sync` rewrites the editable path to the worktree.
- **Per-track quality gate (M7):** a track is not mergeable until, in its worktree, all pass: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run basedpyright`. Git pre-commit hooks are DISABLED in linked worktrees, so these are explicit steps, not assumed.
- **Repo-global gate (B2):** `tests/test_dogfood.py` runs `docgraph check --strict` over the worktree's own `docs/` tree on every `uv run pytest`. Every track shares it. Track C changes the very engine `check` uses over the live `docs/`, so Track C must keep `test_dogfood.py` green in its own worktree, and the controller re-runs it after each merge.
- **Engine invariants that must not break:**
  - `status` (MCP `docgraph_status` + CLI `status`) MUST NOT import torch/sentence_transformers and MUST keep `backend: "lexical"` when the read process has no model loaded. Surface semantic availability via a lightweight daemon-IPC field (`semantic_error`), never by loading `embed` in the status process. NOTE (M4): the existing subprocess no-torch tests are in `tests/test_cli.py` (`test_governance_read_paths_do_not_import_semantic_dependencies`, `test_check_lexical_mode_does_not_load_embedder`) and cover `index-health`/`cleanup`/`doc-retirer`/`check` — NOT `status`. Track D must ADD a subprocess no-torch test that runs `status`/`docgraph_status` and `reindex`.
  - MCP↔CLI parity: any new flag/param appears on both surfaces with matching JSON shape. There is currently NO structural parity test; new parity must be asserted explicitly in BOTH `test_server.py` and `test_cli.py`.
  - Evidence/convention edges may target non-doc source files (e.g. `` `src/docgraph/hybrid.py` ``); keep a filesystem existence check (`(repo_root / dst).exists()`), do not switch to `dst in known`.
  - Non-markdown reference edges are emitted ONLY when the target resolves (`dst in known`, anchor in `heading_index[dst]`); NEVER emit an unresolved/dangling non-md edge.
  - `doc-retirer` apply self-runs reindex + `docgraph check --strict` with rollback; preserve it. Do not make a legitimate move/delete un-appliable.
- Skill edits (Wave 2): `dist/` is gitignored and rebuilt verbatim by `scripts/build_plugin.py` — DO NOT commit `dist/`. Validate with `make plugin-check`; preserve every literal substring asserted by `tests/test_skills_present.py` and ≥1 `docs/process/...` reference.

---

## Done / Remaining summary (per spec)

| Spec | Status | Done | Remaining (this plan) |
|---|---|---|---|
| `docgraph-dogfood-hardening-design` | draft | nothing | F1 parse scope (A), F2 evidence-edge (C), F3 retirement safety (B), F4 semantic daemon honest+restore (D); spec flip = controller closeout |
| `repo-wide-doc-discovery-design` | partial | md discovery + opt-out + MCP read boundary | non-md reverse-referral: config + scanner + integration (C); spec flip by C |
| `doc-migrator-fanout-design` | draft | nothing | spec corrections + RED baseline + skill TDD (E, gated on A/B/C) |
| `token-efficient-summary-mode-design` | draft | nothing | resolve 4 design questions (F, doc-only); implementation deferred |
| retired/0001-self | — | — | none |

**Corrected root causes folded into tasks:** F1 = block terminator only matches `##` not `###` (verified `parse.py:14,116`); F2 = symptom of F1, fix preserves existence-check, source-relative WITH repo-root fallback; F3 = exclusion scoped to keep-file retirements, threaded through blockers/write-set; F4 = hard raise only in forced mode, deeper bug is a model load under a 30s timeout + `_can_connect` can't tell ready from busy, and honest status ≠ restored semantic.

## Execution model — prerequisites, contention, serialized merge

### Per-worktree setup (every track, first)
1. `git worktree add .claude/worktrees/track-<X> -b track-<X> master` (or `superpowers:using-git-worktrees`).
2. In the worktree: `uv sync --group all-dev` (Track D: `uv sync --group all-dev --extra semantic`). Confirm own-source: `uv run python -c "import docgraph; print(docgraph.__file__)"` must print a path under THIS worktree.

### Per-track quality gate (before requesting merge)
`uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run basedpyright` — all green in the worktree.

### Controller-serialized merge critical section (M6)
Tracks finish in any order. The controller merges ONE at a time, holding a logical lock:
1. Pick a finished track. In its worktree: `git rebase master` onto the CURRENT master tip (not the track-start tip).
2. Re-run the full quality gate after the rebase (catches A→C/B/D semantic coupling via `parse.py`).
3. From the main checkout: `git -C <main> merge --ff-only track-<X>` (rebased ⇒ FF succeeds).
4. `docgraph reindex` + `docgraph check --strict` on the main checkout; if red, stop and fix before the next merge.
5. Release lock; repeat. **Merge order:** A before C and before B/D (F1's parser change shifts what C/B regression tests parse). This is now a REQUIREMENT, not a preference.

### Controller Wave-1 closeout (B2)
After all of A/B/C/D are merged: the controller (not any track) edits `docs/specs/2026-06-25-docgraph-dogfood-hardening-design.md` to mark F1–F4 resolved with per-finding evidence (commit shas + test names), flips `Status: draft → implemented` (or `partial` if F4 was scoped to observability), bumps `Last verified`, then reindex + `docgraph check --strict`. No track touches this spec.

---

## Wave 1 — parallel, file-disjoint (start concurrently)

### Track A — Agent Index block scoping (Hardening F1)

**Files:** Modify `src/docgraph/parse.py` (terminator `_LEVEL_TWO_HEADING`, `parse.py:14,116`). Test `tests/test_parse.py`.

- [ ] **Step 1 — failing test** `test_agent_index_stops_at_subsection_heading`: `## Agent Index` + real bullets, then `### Entry` with `- **Evidence:** x` / `- **Decision:** y`; assert `agent_index` has `kind`/`status`/`last_verified` but NOT `evidence`/`decision`/`context`/`rationale`/`remaining_work`.
- [ ] **Step 2 — run red.** `uv run pytest tests/test_parse.py::test_agent_index_stops_at_subsection_heading -v` → FAIL.
- [ ] **Step 3 — implement.** Add `_BLOCK_TERMINATOR = re.compile(r"^\s{0,3}#{2,6}\s+")` and use it (in place of `_LEVEL_TWO_HEADING`) to close the Agent Index block on ANY heading level ≥ 2. Leave frontmatter parsing untouched.
- [ ] **Step 4 — green + regression.** `uv run pytest tests/test_parse.py -v` all pass.
- [ ] **Step 5 — quality gate + commit.** Run the per-track gate; `feat(parse): scope Agent Index block to its own section`.

### Track B — Retirement self-link guard + context-doc report-only (Hardening F3)

**Files:** Modify `src/docgraph/doc_retire.py` (`_scan_inbound_references` ~598-634; `_apply_reference_updates` ~718-741; `_reference_blockers` ~1173; `_plan_write_set_paths` ~1266; plan/manifest). Test `tests/test_doc_retire.py`.

**Interface note (M-minor):** add a `ReportOnlyReference(source_path, target_path, source_line, reason)` to carry report-only citations (the existing `ReportOnlyDoc` has only `path`+`reason` and is for stale docs — do NOT overload it). Aggregate the list onto `RetirementPlan` and the apply manifest. "Keep-file" = both `RETIRE_KEEP_FILE` and `RETIRE_WITH_DECISION`. `_reference_blockers` is a no-op for non-delete actions — exclusion there only matters for `delete_after_retirement`.

- [ ] **Step 1 — failing tests.** `test_no_self_link_when_replacement_references_target` (replacement doc links the retired doc → NOT rewritten to a self-link) and `test_retire_keeps_decisions_log_byte_identical` (retiring a keep-file spec cited by `docs/context/decisions.md` leaves it byte-identical, surfaced as a `ReportOnlyReference`). Both fixtures must inject an isolated+clean `worktree_state_fn` and include an `## Adversarial Review` section in the spec under test (else the action degrades to DEFER per `_spec_blockers`).
- [ ] **Step 2 — run red.** → FAIL.
- [ ] **Step 3 — implement.** `_scan_inbound_references`: skip `source_path == replacement`; for keep-file retirements, classify the configured context set (`docs/context/decisions.md`, `intent-map.md`, `current-state.md`) as `ReportOnlyReference` instead of rewrite targets. Thread the exclusion through `_reference_blockers` (delete path only) and `_plan_write_set_paths` (keep excluded sources out of the write set), and surface the report-only list on plan + manifest. Do NOT exclude for `move_only`/`delete_after_retirement`.
- [ ] **Step 4 — green + regression.** `uv run pytest tests/test_doc_retire.py -v` all pass.
- [ ] **Step 5 — quality gate + commit.** `fix(doc-retirer): no self-link; report-only references in append-only context docs`.

### Track C — Evidence-edge resolution + non-md reverse referral (Hardening F2 + repo-wide-discovery)

**Files:** Modify `src/docgraph/indexer.py` (evidence branch ~234-265; new edge emission ~317-323), `src/docgraph/config.py`, `src/docgraph/scaffold.py`. Create `src/docgraph/references.py`. Tests: `tests/test_indexer.py`, `tests/test_config.py`, `tests/test_scaffold.py`, new `tests/test_references.py`, `tests/test_discover.py`. **NOT `tests/test_server.py`** (B1 — the surfacing assertions live in `tests/test_references.py`).

**Interfaces:** Produces `references.discover_reference_sources(...)`, `references.scan_file(rel, text) -> list[ReferenceMention]` (`ReferenceMention(src, dst, raw_target, anchor, source_line)`); `Config.reference_include/reference_exclude`.

**F2 — evidence-edge (do first):**
- [ ] **Step 1 — failing tests** in `tests/test_indexer.py`: `test_evidence_field_resolves_source_relative` (a doc at `docs/specs/a.md` with Agent Index `- **Evidence:** ../b.md` resolves to `docs/b.md`, not dangling); and the FALLBACK test `test_evidence_field_bare_repo_root_path_resolves` (a doc at `docs/specs/a.md` with `` `src/x.py` `` — source-relative `docs/specs/src/x.py` does NOT exist, so it MUST resolve via the repo-root fallback to `src/x.py`). This is the test the v1 plan was missing.
- [ ] **Step 2 — run red.** → FAIL.
- [ ] **Step 3 — implement (M8 — ONE fallback).** Evidence branch: try source-relative first `dst = _norm_join(rel, path_part)`; if `(repo_root / dst).exists()` use it; ELSE fall back to repo-root-relative `dst = path_part` if `(repo_root / path_part).exists()`. Keep `external=True`. Do NOT adopt leading-`/`=root semantics (would break the repo's existing bare-path convention). The bare-path convention in `decisions.md` still works under this fallback, so do NOT edit the append-only log; if a note is wanted, APPEND a superseding decisions entry (controller closeout), do not edit prior entries.
- [ ] **Step 4 — green.** `uv run pytest tests/test_indexer.py -v`.
- [ ] **Step 5 — quality gate + commit.** `fix(indexer): resolve evidence edges source-relative with repo-root fallback`.

**Non-md reverse referral (second):**
- [ ] **Step 6 — config.** Add `reference_include`/`reference_exclude` (defaults per spec §59-83, INCLUDING the dot-dir/`.git` hard-excludes that markdown discovery applies) to `Config`; emit in `scaffold.DOCGRAPH_TOML`; tests assert defaults + round-trip. Commit.
- [ ] **Step 7 — scanner `references.py`.** `discover_reference_sources` reuses `discover._git_listed` + `DEFAULT_EXCLUDES`/dot-dir rules. `scan_file` matches `# Doc:`/`# Spec:` prefixes, markdown links (reuse `_MD_LINK_RE`), and GUARDED bare-`.md` tokens — reject URLs (`http(s)://`), reject glob-magic tokens (so `docgraph.toml`'s own `include = ["*.md", ...]` is not a mention), cap line length, skip files over a size limit, decode `errors="replace"`. Tests in `tests/test_references.py` cover each form + URL/glob/binary/oversize rejection. Commit.
- [ ] **Step 8 — `build_index` integration.** After the convention-edge block, emit a `refers_to` Edge ONLY when `dst in known` and any anchor in `heading_index[dst]` — NEVER an unresolved/dangling non-md edge. Tests in `tests/test_indexer.py`/`tests/test_discover.py`: `src/x.py` with `# Doc: docs/a.md` → resolved edge; mention to ignored/excluded md → NO edge, NO dangling; non-md src never in `find_docs`. Commit.
- [ ] **Step 9 — surfacing assertions (C-owned, NOT test_server.py).** In `tests/test_references.py`, construct `Tools`/index and assert `doc_neighbors("docs/a.md", edge_kinds=["referred_by"])` returns the code path and `get_doc("src/x.py", include_body=True)` returns `node: null` (already true via `server.py:228`). Commit.
- [ ] **Step 10 — flip repo-wide-discovery spec.** Update `docs/specs/2026-06-24-repo-wide-doc-discovery-design.md` `partial → implemented`, AND amend its self-contradiction: §Error Handling currently says "Invalid anchors produce unresolved edges, matching markdown-link behavior" — for a non-md `src` that would be a strict-blocking dangling; change it to "non-md mentions never produce unresolved edges." Bump `Last verified`. Commit. (This is a DIFFERENT spec from the dogfood spec — single-owned by C, no conflict.)
- [ ] **Step 11 — quality gate** on the whole track.

### Track D — Semantic daemon: honest status AND restored semantic (Hardening F4)

**Files:** Modify `src/docgraph/embed_daemon.py`, `src/docgraph/embed.py`, `src/docgraph/server.py`, `src/docgraph/cli.py`. Tests: `tests/test_embed.py`, `tests/test_embed_daemon.py`, `tests/test_server.py` (SOLE owner — B1), `tests/test_cli.py`, `tests/test_mcp_startup_smoke.py`.

**Two distinct goals (M3) — do not conflate:**
- **(a) Honest status:** surface the real semantic state instead of a swallowed error/lazy flag.
- **(b) Restore semantic indexing** on a slow first load (the actual user-facing complaint). A non-blocking handshake alone does NOT do this — `build_index`'s `is_available(load=True)` is still False mid-load and falls back to lexical. Restoration requires a dedicated longer-timeout availability path AND/OR an **auto-inproc fallback** (proven working: inproc builds a real HybridBackend in ~10s).

- [ ] **Step 1 — failing tests.**
  - Honest handshake: `tests/test_embed_daemon.py` — availability op returns an explicit ready/loading/error state and does NOT do a full model load inside the 30s-bounded request; a busy/slow daemon is not collapsed to "no result". `request()` distinguishes timeout-against-busy from genuine empty.
  - Surfaced error: `tests/test_embed.py` — `_ensure_daemon_available` captures `last_semantic_error`.
  - **Restore-semantic:** a test that `build_index(semantic=True)` while the daemon is unavailable/mid-load ends up SEMANTIC via auto-inproc fallback (assert `HybridBackend`), not lexical. (Fake/inproc-mode based; gated by `--extra semantic` in Track D's venv, else `pytest.skip` with `DOCGRAPH_REQUIRE_SEMANTIC`.)
  - **No-torch status (M4):** a NEW subprocess test (mirror `test_cli.py:760` pattern) that runs `docgraph status`/`docgraph_status` and `reindex` and asserts torch/sentence_transformers are never imported and `backend == "lexical"`.
- [ ] **Step 2 — run red.** → FAIL.
- [ ] **Step 3 — implement.** Daemon: make the availability op non-blocking (return "loading/pending") or give it a dedicated longer timeout; fix `_can_connect`/`request()` to distinguish busy from empty. `embed`: capture `last_semantic_error`; add auto-inproc fallback when the daemon handshake fails/times out (configurable, default on). `server.py`/`cli.py`: add an optional `semantic_error` field to `status` via lightweight daemon IPC / persisted marker — keep `backend: "lexical"` and the no-torch invariant.
- [ ] **Step 4 — green + invariant guard.** Run `tests/test_embed*.py`; update `tests/test_server.py` (keep `test_docgraph_status_stays_lexical_after_semantic_reindex` green — `backend` stays `"lexical"`, `semantic_error` added) and `tests/test_mcp_startup_smoke.py` for the new field; add matching `tests/test_cli.py` parity assertions for the CLI `status` field.
- [ ] **Step 5 — quality gate + commit.** `fix(embed): honest daemon handshake, surfaced semantic_error, auto-inproc fallback restores semantic`.

**Explicitly deferred (M8):** the cross-worktree socket-proliferation sub-finding (`socket_path()` keys on `_install_identity()` = per-checkout source path, so co-located worktrees don't share one broker). NOT in scope for Track D; recorded as a follow-on in the dogfood spec's residual risks. Rationale: it is an optimization (avoid duplicate GPU models across worktrees), not a correctness bug, and the GC-on-`--force` half already shipped (`b8233ad`).

### Track F — Token-efficient summary mode DESIGN (doc-only, parallel-safe)

**Files:** Modify `docs/specs/2026-06-24-token-efficient-summary-mode-design.md`; create a follow-on plan stub `docs/plans/2026-06-25-token-efficient-summary-mode.md` (with proper frontmatter + Agent Index so it passes strict). No code.

- [ ] **Step 1 — D1:** new MCP tools vs `body_mode`/`view` params on `docgraph_show`/`docgraph_search`? (Recommend: params — fewer surfaces to keep in parity.) Record exact tool/param names + return schemas.
- [ ] **Step 2 — D2:** heading match semantics + the substrate decision — `ParsedDoc` currently exposes only `heading_slugs` (no per-heading text/line spans); specify the parser change required for `body_mode=section/range`.
- [ ] **Step 3 — D3 (agent-index source: re-parse `index.bodies` vs persist on `Node`) + D4 (default view + per-skill limit).**
- [ ] **Step 4 — rewrite the spec** with concrete names/schemas, char-count/truncation metadata, and an explicit MCP↔CLI parity table (note CLI `show` emits NO body today — that gap must close). Keep `Status: draft`, remove the open-questions block, bump `Last verified`. Commit.
- [ ] **Step 5 — emit the follow-on plan stub** (task order parse-substrate → search views → server body_mode → CLI parity → skill guidance), flagged to serialize all `server.py`/`cli.py`/`Tools.get_doc` edits against any other server-touching work. Commit. No code.

---

## Wave 2 — gated

### Track E — doc-migrator fan-out skill (gated on A, B, C merged + controller closeout)

Gated because it folds workarounds for the bugs A/B/C fix (e.g. "evidence paths must be repo-root-relative, never `../`" becomes wrong once F1+F2 land), and the spec has factual errors and no RED baseline.

**Files:** `skills/doc-migrator/SKILL.md`; `tests/test_skills_present.py`. NOT `src/`, NOT committed `dist/`.

- [ ] **Step 1 — correct the spec:** remove the false "rebuild + commit dist" obligation (dist is gitignored; validate via `make plugin-check`); make the MIGRATOR (per-doc WRITE) fan-out conditional on proven worktree/index single-writer safety — keep writes serial unless isolated; analyzer (read-only) fan-out stays parallel; enumerate the FULL serial set (one git worktree single-writer, single-writer index DB incl. doc-retirer's internal reindex, inter-wave reindex barrier, intent-map/decisions writes); reconcile analyzer fan-out vs context-curator's first-sweep ownership; make folded learnings version-aware. Commit.
- [ ] **Step 2 — RED baseline** (`superpowers:writing-skills`): fresh-context subagent on a migration task under the CURRENT skill; record serial-classification behavior + verbatim rationalizations.
- [ ] **Step 3 — GREEN edit** `SKILL.md`: controller/worker model + analyzer fan-out step + fixed record schema + serial-boundary rule + version-aware learnings, as a positive recipe. Preserve every literal substring asserted by `tests/test_skills_present.py` and ≥1 `docs/process/...` reference; lean on cross-references to keep length down.
- [ ] **Step 4 — REFACTOR + micro-test:** re-run scenario; 5+-rep wording micro-test vs a no-guidance control; close loopholes.
- [ ] **Step 5 — regression + validation gate:** add fan-out keyword assertions to `tests/test_skills_present.py`; run `uv run pytest tests/test_skills_present.py tests/test_plugin_packaging.py tests/test_install_packaging.py` + `make plugin-check`. Do NOT commit `dist/`. Commit.

### Token-efficient implementation (gated on Track F design + Track D merged)

Out of scope beyond scheduling. Execute Track F's follow-on plan once the design lands and Track D's `server.py`/`cli.py` changes merge. It MUST serialize all `server.py`/`cli.py`/`Tools.get_doc` edits against any other server-touching work.

---

## Contention map (source AND test files, with owners)

| File | Owner | Notes |
|---|---|---|
| `src/docgraph/parse.py`, `tests/test_parse.py` | A | imported by indexer/checks/doc_retire — A merges FIRST |
| `src/docgraph/doc_retire.py`, `tests/test_doc_retire.py` | B | isolated |
| `src/docgraph/indexer.py`, `config.py`, `references.py`, `scaffold.py` | C | single owner of the file family (F2 + non-md) |
| `tests/test_indexer.py`, `test_config.py`, `test_scaffold.py`, `test_references.py`, `test_discover.py` | C | surfacing assertions in `test_references.py`, NOT `test_server.py` |
| `src/docgraph/embed.py`, `embed_daemon.py`, `server.py`, `cli.py` | D | server/cli single-owned by D |
| `tests/test_embed.py`, `test_embed_daemon.py`, `test_server.py`, `test_cli.py`, `test_mcp_startup_smoke.py` | D | **D is SOLE owner of `test_server.py`** (v1 C/D overlap removed) |
| `tests/test_dogfood.py` | shared (read-only) | repo-global `check --strict` gate; no track edits it |
| `docs/specs/...dogfood-hardening...` | controller closeout | tracks must NOT edit it |
| `skills/doc-migrator/SKILL.md`, `tests/test_skills_present.py` | E (Wave 2) | — |

Wave-1 tracks A/B/C/D now share NO source OR test file. The only cross-track coupling is the `parse.py` import (A→C/B/D), handled by the mandatory A-first merge order + full-suite re-run after each rebase.

## Self-Review

- **Spec coverage:** F1→A, F2→C, F3→B, F4→D, non-md→C, token-efficient→F (design)+deferred, fan-out→E; dogfood spec flip = controller closeout. ✓
- **v1 red-team fixes:** B1 test_server.py re-owned ✓; B2 controller spec flip + test_dogfood documented ✓; M3 F4 honest-status AND restore-semantic (auto-inproc) with a mid-load test ✓; M4 no-torch invariant corrected + status test added ✓; M5 per-worktree uv sync ✓; M6 serialized merge ✓; M7 ruff+basedpyright gate ✓; M8 F2 single fallback + nested test, socket sub-finding deferred ✓. ✓
- **Honesty:** F4 restoration is via auto-inproc fallback (works in this env); the daemon socket-sharing optimization is explicitly deferred, not silently dropped. ✓
- **No contradictions:** existence-check for evidence edges vs `dst in known` for non-md edges (different edge types); `backend:"lexical"` kept while adding `semantic_error`; decisions.md append-only respected (append, never edit). ✓
