---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: plan
Level: C1
---

# Docgraph Specs Parallel Execution Plan (v3)

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-25
- **Read when:** executing the open docgraph specs (dogfood-hardening,
  repo-wide-discovery, doc-migrator fan-out, token-efficient summary mode) as
  parallel worktree tracks with a CI-aligned gate and controller-serialized
  rebase-merge to master.
- **Search terms:** parallel worktrees, rebase merge, serialized merge, CI gate,
  ruff isort, mcp-startup-smoke, rollback tag, dogfood hardening, evidence edge,
  doc-retirer, semantic daemon, longer-timeout, opt-in inproc, non-md referral.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to execute EACH track in its own worktree, and superpowers:using-git-worktrees to create the worktrees. Steps use checkbox (`- [ ]`) syntax. Tracks are file-disjoint; the CONTROLLER serializes every merge. Read "Step 0" and "Execution model" before dispatching.

**Goal:** Land the open docgraph engine fixes (the 4 dogfood-hardening findings + the deferred non-md reverse-referral) as independent worktree tracks merged to master with a CI-aligned gate, and stage the two not-build-ready specs as gated follow-on tracks.

**Architecture:** One git worktree per track, one subagent each. Wave-1 tracks touch disjoint source AND test files. They run in parallel; the CONTROLLER owns a serialized merge critical section (tag → rebase onto the live master tip → full CI-aligned gate → `--ff-only` → reindex+strict; revert on failure). Wave-2 tracks are gated. Each task is TDD.

**Tech Stack:** Python 3.13, uv (editable hatchling install), pytest, ruff (with `--select I`), basedpyright (strict); docgraph engine (`src/docgraph/`), FastMCP server, Typer CLI; SQLite/FTS5/sqlite-vec; `superpowers`.

## Revision history

- **v3 (2026-06-25):** folds the v2 red-team.
  - **F4 reworked (was the v2 MAJOR):** v2's "auto-inproc, default on" defeated the daemon's single-shared-model purpose (GPU OOM), contradicted forced-mode "fail loudly" + the daemon spec's "fall back to lexical," and didn't even re-route embed calls. v3 splits F4 into (a) honest status [always], (b) restore-semantic via a dedicated **longer-timeout availability path that waits for the ONE shared daemon model**, and (c) auto-inproc as an **opt-in (default OFF)** last resort, gated `not daemon_mode_forced()` + not `disabled`, only when the daemon cannot be *started*, and which must flip the process-wide mode so calls re-route.
  - **Step 0 green-baseline precondition** added; the `tests/test_hybrid.py` `ruff format` failure on master is fixed in commit `d48f3f5`.
  - **Gate aligned with CI:** `ruff check --select I .` (isort is otherwise inert), plus `make plugin-check` (C/E) and `make mcp-startup-smoke` (D), and the controller runs full `make ci` once at closeout.
  - **Rollback story** added (pre-window tag + revert/reset + fix-forward owner).
  - **F2 shape-based resolution** (`../`/`./` → source-relative; bare token → repo-root-first) + a double-match collision test (fixes the v2 bare-token ambiguity).
  - **M4 reindex no-torch test** pinned to `DOCGRAPH_DISABLE_SEMANTIC=1` (reindex is semantic-by-default).
  - **B2 socket-deferral note** is now appended by the controller closeout (no track edits the dogfood spec).
  - Track D flagged ~3× peers + unsplittable; closeout writes evidence as prose, not `- **Evidence:**` field bullets.
- **v2:** removed `test_server.py` C/D co-ownership; controller-owned dogfood-spec flip; mandatory per-worktree `uv sync`; serialized merge; ruff/basedpyright gate; corrected no-torch invariant location.

## Step 0 — green baseline (controller, before any worktree)

- [ ] Confirm master passes the full CI-aligned gate: `uv run pytest` (≈460 pass / ~33s), `uv run ruff check --select I .`, `uv run ruff format --check .`, `uv run basedpyright` (~3s). The `ruff format` baseline was red on master (`tests/test_hybrid.py`, from `05903ee`) and is fixed in `d48f3f5` — verify it is merged before dispatching tracks.
- [ ] Confirm `make ci` is green on master (it runs `pre-commit-check test plugin-check mcp-startup-smoke semantic-smoke build`). A track must never inherit a red baseline.
- [ ] `git tag premerge-specs-v3` on master as the rollback anchor.

## Global Constraints

- Python ≥ 3.11 (floor), target 3.13. `uv` only; never pip/venv. Tests via `uv run pytest`.
- TDD per task: failing test → red → minimal fix → green → commit.
- **Per-worktree environment:** before any `uv run`, each track runs `uv sync --group all-dev` in its OWN worktree (Track D: `--extra semantic`). NEVER copy the main `.venv` (its editable `.pth` points at the MAIN `src/`). Verify own-source: `uv run python -c "import docgraph; print(docgraph.__file__)"` prints a path under THIS worktree. (Measured: concurrent `uv sync` is cache-safe and sub-second on a warm cache.)
- **CI-aligned per-track quality gate** (before requesting merge): `uv run pytest && uv run ruff check --select I . && uv run ruff format --check . && uv run basedpyright`. `--select I` is REQUIRED — isort is not enabled by default but CI enforces it via `make format-check`. Git hooks are disabled in linked worktrees, so these are explicit. Track C and Wave-2 E also run `make plugin-check`; Track D also runs `make mcp-startup-smoke`.
- **Repo-global gate:** `tests/test_dogfood.py` runs `docgraph check --strict` over the worktree `docs/` tree on every `uv run pytest`; every track shares it.
- **Engine invariants:**
  - `status` (MCP + CLI) MUST NOT import torch/sentence_transformers and MUST keep `backend: "lexical"` when no model is loaded in the read process; surface availability via a daemon-IPC `semantic_error` field, never by loading `embed`. The existing subprocess no-torch tests are in `tests/test_cli.py` (cover `index-health`/`cleanup`/`doc-retirer`/`check`, NOT `status`); Track D ADDS a `status` no-torch test (and a `reindex` one pinned to `DOCGRAPH_DISABLE_SEMANTIC=1`, since reindex is semantic-by-default).
  - MCP↔CLI parity: new flags appear on both surfaces, asserted in BOTH `test_server.py` and `test_cli.py` (no structural parity test exists).
  - Evidence/convention edges may target non-doc source files; keep `(repo_root / dst).exists()`, not `dst in known`.
  - Non-md reference edges emitted ONLY when the target resolves; NEVER a dangling non-md edge.
  - `references.py` is imported in-process by `indexer.py` during `check`/index — it MUST NOT import `embed`/torch/sentence_transformers (would break the no-torch invariant).
  - `doc-retirer` apply self-runs reindex + strict with rollback; preserve it.
- Skill edits (Wave 2): `dist/` is gitignored, rebuilt verbatim by `scripts/build_plugin.py` — DO NOT commit `dist/`; validate via `make plugin-check`.

---

## Done / Remaining summary

| Spec | Status | Remaining (this plan) |
|---|---|---|
| `docgraph-dogfood-hardening-design` | draft | F1 (A), F2 (C), F3 (B), F4 (D); spec flip = controller closeout |
| `repo-wide-doc-discovery-design` | partial | non-md reverse-referral (C); spec flip + self-contradiction fix by C |
| `doc-migrator-fanout-design` | draft | spec corrections + RED baseline + skill TDD (E, gated on A/B/C) |
| `token-efficient-summary-mode-design` | draft | resolve 4 design questions (F, doc-only); impl deferred |

## Execution model — merge protocol with rollback

### Per-worktree setup (each track)
`git worktree add .claude/worktrees/track-<X> -b track-<X> master`; `uv sync --group all-dev` (D adds `--extra semantic`); own-source check.

### Controller-serialized merge critical section (one track at a time, lock held)
1. In the track worktree: `git rebase master` onto the CURRENT master tip.
2. Re-run the FULL CI-aligned gate after the rebase (catches the `parse.py` A→C/B/D coupling).
3. `git -C <main> merge --ff-only track-<X>`.
4. `docgraph reindex` + `docgraph check --strict` on main.
5. **Rollback on failure:** if step 4 is red and not fixable in-window, `git -C <main> revert -m 1 <merge>` (or `git -C <main> reset --hard premerge-specs-v3` if nothing else merged yet) and re-queue the track; the controller is the fix-forward owner. Never leave master strict-red.
6. Release lock; repeat. **Merge order REQUIREMENT:** A before C/B/D (F1's parser change shifts what their regression tests parse). A is on the critical path.

### Controller Wave-1 closeout (no track touches the dogfood spec)
After A/B/C/D merge, the controller:
- Edits `docs/specs/2026-06-25-docgraph-dogfood-hardening-design.md`: marks F1–F4 resolved with per-finding evidence written as **prose** (commit shas + test names — NOT `- **Evidence:**` field bullets, which the new F2 resolver would try to parse as edges); APPENDS the deferred cross-worktree socket-sharing follow-on to the spec's residual-risks section (the write Track D is forbidden to make); flips `Status: draft → implemented`; bumps `Last verified`.
- Runs the full `make ci` once, then `docgraph reindex` + `docgraph check --strict`. Only green ⇒ done; `git tag postmerge-specs-v3`.

---

## Wave 1 — parallel, file-disjoint

### Track A — Agent Index block scoping (Hardening F1)

**Files:** Modify `src/docgraph/parse.py` (terminator at `parse.py:14,116`). Test `tests/test_parse.py`.

- [ ] **Step 1 — failing test** `test_agent_index_stops_at_subsection_heading`: `## Agent Index` + real bullets, then `### Entry` with `- **Evidence:** x`/`- **Decision:** y`; assert `agent_index` has `kind`/`status`/`last_verified` but NOT `evidence`/`decision`/`context`/`rationale`/`remaining_work`.
- [ ] **Step 2 — red.** `uv run pytest tests/test_parse.py::test_agent_index_stops_at_subsection_heading -v` → FAIL.
- [ ] **Step 3 — implement.** Add `_BLOCK_TERMINATOR = re.compile(r"^\s{0,3}#{2,6}\s+")`; close the Agent Index block on ANY heading level ≥ 2. Leave frontmatter parsing untouched.
- [ ] **Step 4 — green + regression.** `uv run pytest tests/test_parse.py -v`.
- [ ] **Step 5 — gate + commit.** `feat(parse): scope Agent Index block to its own section`.

### Track B — Retirement self-link guard + context-doc report-only (Hardening F3)

**Files:** Modify `src/docgraph/doc_retire.py` (`_scan_inbound_references`, `_apply_reference_updates`, `_reference_blockers`, `_plan_write_set_paths`, plan/manifest). Test `tests/test_doc_retire.py`.

**Interface notes:** add `ReportOnlyReference(source_path, target_path, source_line, reason)` (do NOT overload `ReportOnlyDoc`, which is `path`+`reason` for stale docs); add a field on `RetirementPlan` and thread it through EVERY `RetirementPlan(...)` constructor (e.g. `:413`) and the manifest serializer (`:856`). "Keep-file" = `RETIRE_KEEP_FILE` + `RETIRE_WITH_DECISION`. `_reference_blockers` is a no-op for non-delete actions (exclusion there matters only for `delete_after_retirement`).

- [ ] **Step 1 — failing tests.** `test_no_self_link_when_replacement_references_target` and `test_retire_keeps_decisions_log_byte_identical` (retiring a keep-file spec cited by `docs/context/decisions.md` leaves it byte-identical, surfaced as a `ReportOnlyReference`). Fixtures inject an isolated+clean `worktree_state_fn` and include an `## Adversarial Review` section in the spec under test (else `_spec_blockers` degrades the action to DEFER).
- [ ] **Step 2 — red.** → FAIL.
- [ ] **Step 3 — implement.** Skip `source_path == replacement` in `_scan_inbound_references`; for keep-file retirements, classify the configured context set (`docs/context/decisions.md`, `intent-map.md`, `current-state.md`) as `ReportOnlyReference`. Thread the exclusion through `_reference_blockers` (delete path only) and `_plan_write_set_paths`; surface the report-only list on plan + manifest. Do NOT exclude for `move_only`/`delete_after_retirement`.
- [ ] **Step 4 — green + regression.** `uv run pytest tests/test_doc_retire.py -v`.
- [ ] **Step 5 — gate + commit.** `fix(doc-retirer): no self-link; report-only references in append-only context docs`.

### Track C — Evidence-edge resolution + non-md reverse referral (Hardening F2 + repo-wide-discovery)

**Files:** Modify `src/docgraph/indexer.py`, `config.py`, `scaffold.py`. Create `src/docgraph/references.py`. Tests: `tests/test_indexer.py`, `test_config.py`, `test_scaffold.py`, new `test_references.py`, `test_discover.py`. **NOT `tests/test_server.py`.** Also runs `make plugin-check`.

**F2 — shape-based evidence resolution (do first):**
- [ ] **Step 1 — failing tests** in `tests/test_indexer.py`:
  - `test_evidence_relative_token_resolves_source_relative`: doc at `docs/specs/a.md`, Agent Index `- **Evidence:** ../b.md` → `docs/b.md` (a `../`/`./` token is source-relative).
  - `test_evidence_bare_token_resolves_repo_root_first`: doc at `docs/specs/a.md`, bare `` `src/x.py` `` → repo-root `src/x.py` (matches the repo's documented convention).
  - `test_evidence_bare_token_collision_prefers_repo_root`: with BOTH `docs/specs/config.py` and root `config.py` present, bare `` `config.py` `` from `docs/specs/a.md` resolves to root `config.py`.
- [ ] **Step 2 — red.** → FAIL.
- [ ] **Step 3 — implement (shape-based, ONE rule).** If the token starts with `./` or `../`, resolve source-relative via `_norm_join(rel, path_part)` (it cannot be repo-root — `repo_root/../` escapes the repo). If the token is BARE, resolve repo-root-first (`(repo_root/path_part).exists()`), else source-relative as fallback. Keep `external=True` and the existence check. Do NOT use leading-`/`=root. The append-only `decisions.md` bare-path convention keeps working; do not edit it (if a note is wanted, the controller APPENDS a superseding entry).
- [ ] **Step 4 — green.** `uv run pytest tests/test_indexer.py -v`.
- [ ] **Step 5 — gate + commit.** `fix(indexer): shape-based evidence-edge resolution`.

**Non-md reverse referral (second):**
- [ ] **Step 6 — config.** Add `reference_include`/`reference_exclude` (defaults per spec §59-83 INCLUDING the dot-dir/`.git` hard-excludes) to `Config`; emit in `scaffold.DOCGRAPH_TOML`; tests assert defaults + round-trip. Commit.
- [ ] **Step 7 — scanner `references.py`** (MUST NOT import `embed`/torch). `discover_reference_sources` reuses `discover._git_listed` + `DEFAULT_EXCLUDES`/dot-dir rules. `scan_file` matches `# Doc:`/`# Spec:`, markdown links (reuse `_MD_LINK_RE`), and GUARDED bare-`.md` tokens — reject URLs, reject glob-magic tokens (so `docgraph.toml`'s own `*.md` glob is not a mention), cap line length, skip oversize files, decode `errors="replace"`. Tests in `tests/test_references.py` cover each form + URL/glob/binary/oversize rejection. Commit.
- [ ] **Step 8 — `build_index` integration.** Emit a `refers_to` Edge ONLY when `dst in known` and anchor (if any) in `heading_index[dst]` — NEVER unresolved/dangling. Tests: `src/x.py` with `# Doc: docs/a.md` → resolved edge; mention to ignored/excluded md → NO edge, NO dangling; non-md src never in `find_docs`. Commit.
- [ ] **Step 9 — surfacing assertions in `tests/test_references.py`** (NOT test_server.py): build `Tools` via `build_tools`, assert `doc_neighbors("docs/a.md", edge_kinds=["referred_by"])` returns the code path and `get_doc("src/x.py", include_body=True)` returns `node: null`. Commit.
- [ ] **Step 10 — flip + fix the spec.** Update `docs/specs/2026-06-24-repo-wide-doc-discovery-design.md` `partial → implemented`; AMEND its self-contradiction (§Error Handling says "invalid anchors produce unresolved edges" — for non-md `src` that would be strict-blocking dangling; change to "non-md mentions never produce unresolved edges"). Bump `Last verified`. Commit.
- [ ] **Step 11 — gate** (`make plugin-check` included).

### Track D — Semantic daemon: honest status + restored semantic (Hardening F4)

**Files:** Modify `src/docgraph/embed_daemon.py`, `embed.py`, `server.py`, `cli.py`. Tests: `tests/test_embed.py`, `test_embed_daemon.py`, `test_server.py` (sole owner), `test_cli.py`, `test_mcp_startup_smoke.py`. Also runs `make mcp-startup-smoke`. **Budget ~2-3× the other tracks; it is unsplittable (server/cli consume the new `semantic_error` IPC field that embed/daemon produce). Sequence internally (a)→(b)→(c).**

**(a) Honest status — always:**
- [ ] **Step 1 — failing tests.** Availability op returns an explicit ready/loading/error state and does NOT do a full model load inside the 30s-bounded request; a busy/slow daemon is not collapsed to "no result"; `_ensure_daemon_available` captures `last_semantic_error`. NEW subprocess no-torch test runs `docgraph status`/`docgraph_status` asserting no torch import and `backend == "lexical"`; a SECOND reindex no-torch test pinned to `DOCGRAPH_DISABLE_SEMANTIC=1` (reindex is semantic-by-default and would otherwise spawn a daemon importing the fake torch).
- [ ] **Step 2 — red.** → FAIL.
- [ ] **Step 3 — implement.** Non-blocking availability op (return "loading/pending") and fix `_can_connect`/`request()` to distinguish busy from empty; capture `last_semantic_error`; add an optional `semantic_error` field to `status` via daemon IPC / persisted marker — KEEP `backend: "lexical"` and the no-torch invariant. Add matching CLI/MCP parity assertions.

**(b) Restore semantic on slow first load — via the shared model, no GPU blowup:**
- [ ] **Step 4 — failing test.** `build_index(semantic=True)` issued while the daemon is mid-load ends up SEMANTIC (`HybridBackend`) by WAITING on the daemon's one shared model, not by spinning a second copy. (Gated by `--extra semantic`; else `pytest.skip` unless `DOCGRAPH_REQUIRE_SEMANTIC=1`.)
- [ ] **Step 5 — implement.** Give the availability/embedding path a dedicated LONGER timeout (config, e.g. `DOCGRAPH_EMBED_LOAD_TIMEOUT_SEC`, default > model cold-load) so a slow first load waits for the shared daemon model instead of being misreported unavailable. This is the primary restore mechanism — one resident model, no per-process copy.

**(c) Auto-inproc fallback — OPT-IN last resort:**
- [ ] **Step 6 — failing test + implement.** Add `DOCGRAPH_SEMANTIC_FALLBACK=inproc` (default OFF). When set AND `not daemon_mode_forced()` AND mode != `disabled` AND the daemon cannot be STARTED (not merely loading/busy), fall back to inproc — and FLIP the process-wide mode (so `_semantic_mode()`-routed `embed_documents`/`embed_query` actually use inproc, not the dead daemon). Default-off preserves the daemon's single-shared-model invariant and forced-mode "fail loudly". Test: with the flag set and the daemon unstartable, an index is semantic; with the flag UNSET, it falls back to lexical (unchanged contract); forced mode still raises.
- [ ] **Step 7 — gate + commit** (`make mcp-startup-smoke` included). `fix(embed): honest status; restore semantic via shared-model wait; opt-in inproc fallback`.

**Deferred to controller closeout (NOT edited by this track):** the cross-worktree socket-proliferation note (`socket_path()` keys per source path) is appended to the dogfood spec's residual risks by the closeout.

### Track F — Token-efficient summary mode DESIGN (doc-only)

**Files:** Modify `docs/specs/2026-06-24-token-efficient-summary-mode-design.md`; create `docs/plans/2026-06-25-token-efficient-summary-mode.md` (frontmatter + Agent Index so it passes strict). No code.

- [ ] **Step 1 — D1:** new tools vs `body_mode`/`view` params on `docgraph_show`/`docgraph_search` (recommend params). Record names + schemas.
- [ ] **Step 2 — D2:** heading match semantics + the substrate (`ParsedDoc` exposes only `heading_slugs`; specify the per-heading text + line-span parser change).
- [ ] **Step 3 — D3 (agent-index source) + D4 (default view, per-skill limit).**
- [ ] **Step 4 — rewrite the spec** with concrete names/schemas, truncation metadata, MCP↔CLI parity table (CLI `show` emits NO body today — that gap must close). Keep `Status: draft`, remove the open-questions block, bump `Last verified`. Commit.
- [ ] **Step 5 — emit the follow-on plan stub** (parse-substrate → search views → server body_mode → CLI parity → skill guidance), flagged to serialize all `server.py`/`cli.py`/`Tools.get_doc` edits. Commit.

---

## Wave 2 — gated

### Track E — doc-migrator fan-out skill (gated on A, B, C merged + closeout)

**Files:** `skills/doc-migrator/SKILL.md`; `tests/test_skills_present.py`. NOT `src/`, NOT committed `dist/`. Runs `make plugin-check`.

- [ ] **Step 1 — correct the spec:** drop the false "rebuild + commit dist" obligation (validate via `make plugin-check`); make the migrator (per-doc WRITE) fan-out conditional on proven worktree/index single-writer safety (analyzer read-only fan-out stays parallel); enumerate the FULL serial set (one worktree single-writer, single-writer index DB incl. doc-retirer's internal reindex, inter-wave reindex barrier, intent-map/decisions writes); reconcile analyzer fan-out vs context-curator first-sweep; make folded learnings version-aware (post-Wave-1, `../` evidence is now valid). Commit.
- [ ] **Step 2 — RED baseline** (`superpowers:writing-skills`): fresh subagent under the CURRENT skill; record serial classification + rationalizations.
- [ ] **Step 3 — GREEN edit** as a positive recipe; preserve `tests/test_skills_present.py` literals + ≥1 `docs/process/...` ref.
- [ ] **Step 4 — REFACTOR + 5+-rep wording micro-test vs no-guidance control.**
- [ ] **Step 5 — regression + gate:** fan-out keyword assertions in `tests/test_skills_present.py`; `make plugin-check` + packaging tests. No `dist/` commit. Commit.

### Token-efficient implementation (gated on Track F + Track D merged)

Execute Track F's follow-on plan once the design lands and Track D's `server.py`/`cli.py` merge. Serialize all `server.py`/`cli.py`/`Tools.get_doc` edits against other server work.

---

## Contention map (source AND test, with owners)

| File(s) | Owner | Note |
|---|---|---|
| `parse.py`, `test_parse.py` | A | imported by indexer/checks/doc_retire — A merges FIRST |
| `doc_retire.py`, `test_doc_retire.py` | B | isolated |
| `indexer.py`, `config.py`, `references.py`, `scaffold.py` + their tests (`test_indexer/config/scaffold/references/discover`) | C | surfacing assertions in `test_references.py`, NOT `test_server.py`; `references.py` must not import torch |
| `embed.py`, `embed_daemon.py`, `server.py`, `cli.py` + `test_embed/embed_daemon/server/cli/mcp_startup_smoke` | D | sole owner of `test_server.py`; ~3× size; unsplittable |
| `tests/test_dogfood.py` | shared (read-only) | repo-global strict gate |
| `docs/specs/...dogfood-hardening...` | controller closeout | tracks must NOT edit |

Wave-1 A/B/C/D share NO source OR test file; only the `parse.py` import couples them (A-first + post-rebase full re-run).

## Self-Review

- **Coverage:** F1→A, F2→C, F3→B, F4→D, non-md→C, token-efficient→F+deferred, fan-out→E; dogfood flip + socket-note + parse-drift handling = controller. ✓
- **v2 red-team fixes:** F4 split into honest-status + shared-model-wait + opt-in/forced-aware/mode-flipping inproc ✓; Step-0 baseline + `d48f3f5` ✓; gate = `ruff --select I` + plugin-check/mcp-startup-smoke + full `make ci` at closeout ✓; rollback tag/revert/fix-forward ✓; F2 shape-based + collision test ✓; reindex no-torch pinned DISABLE_SEMANTIC=1 ✓; B2 socket-note owned by closeout ✓; Track D budgeted/unsplittable, evidence-as-prose ✓; references.py no-torch ✓.
- **No contradictions:** existence-check (evidence) vs `dst in known` (non-md); `backend:"lexical"` kept + `semantic_error` added; default-off fallback preserves daemon + forced-mode contracts; decisions.md append-only respected. ✓
