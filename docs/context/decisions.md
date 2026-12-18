---
Status: active
Owner: agentic-docs
Created: 2026-06-25
Last verified: 2026-12-15
Kind: process
Level: I1
---

# Decisions

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Read when:** you need the durable rationale behind a past decision before
  changing related behavior.
- **Search terms:** decisions log, rationale, durable decisions, append-only,
  superpowers move, doc statuses, durable memory.

> Preserve the original text and date of every prior entry. For a reversed or
> replaced decision, add an evidence-backed record that links to the prior entry.
> Add a supersession annotation to the prior entry without rewriting its history.
> When this log and governed `docs/decisions/` records are both used, prefer the
> per-decision lifecycle. Log entries need an `Evidence:` field to be durable.
> Per-decision records also preserve rationale and evidence. Field bullets use
> repo-root-relative paths inside code spans. Do not use `../` markdown links.
> See the 2026-06-25 dangling-edge note below.

### 2026-06-25 — Move misplaced docs out of `docs/superpowers/`
- **Context:** Five plans and two specs lived under `docs/superpowers/{plans,specs}/`, a non-canonical location.
- **Decision:** `git mv` all 7 into `docs/plans/` and `docs/specs/`; remove the empty `docs/superpowers/` tree.
- **Rationale:** Canonical homes are `docs/plans` and `docs/specs`; the doc-cleanup spec names these as misplaced; owner confirmed the move on 2026-06-25.
- **Evidence:** the doc-cleanup / index-health / MCP-parity spec ("move misplaced `docs/superpowers/**` into canonical folders"); 7 staged renames on branch `worktree-doc-migration-2026-06-25`.
- **Remaining work:** Decide whether the Superpowers adapter must stop emitting into `docs/superpowers/` so this does not regress (see `docs/context/intent-map.md` § Needs owner decision).

### 2026-06-25 — Declare evidence-backed lifecycle statuses
- **Context:** 3 plans were `legacy_unverified` (no metadata) and several shipped docs still read `active`.
- **Decision:** Declare `implemented` on 6 plans + 2 specs, `partial` on the repo-wide-discovery spec; leave `0001-self` active, process docs active, and CT's token-efficient draft `draft`.
- **Rationale:** Status should reflect shipped reality, not path inference; `implemented`/`partial` remove shipped docs from "current truth" while keeping them as record.
- **Evidence:** `src/agentic_docs/hybrid.py` + `tests/index/store/hybrid/test_hybrid_*.py`; `src/agentic_docs/embed_daemon.py` + `tests/semantic/**/test_embed_daemon_*.py`; `src/agentic_docs/index_health.py`, `src/agentic_docs/cleanup.py`, `src/agentic_docs/doc_retire.py` + tests; non-md referral deferred per `docs/specs/2026-06-24-repo-wide-doc-discovery-design.md` Adversarial Review.
- **Remaining work:** None for status; retirement tracked below.

### 2026-06-25 — Defer, then execute, retirement of the two implemented specs
- **Context:** The single-semantic-model-daemon design spec and the doc-cleanup / index-health / MCP-parity spec are fully implemented and retire-eligible.
- **Decision:** First marked `implemented`; then (owner-approved) promoted durable behavior to `docs/architecture/agentic-docs-engine.md` and retired both in place via `doc-retirer apply`.
- **Rationale:** The `doc-retirer` plan engine returned `action: defer` (blocker `worktree_not_clean`) on the uncommitted tree — committing first cleared it; runbook also requires an architecture promotion target before removing a spec.
- **Evidence:** `docs/architecture/agentic-docs-engine.md`; `doc-retirer` plan/apply manifests; implementing code under `src/agentic_docs/`. See the engine's auto-appended retirement entries below.
- **Remaining work:** None.

### 2026-06-25 — Durable insights live in the repo, not per-machine memory
- **Context:** Session insights were first written to harness memory files under `~/.claude/.../memory/`, which are per-machine and not version-controlled.
- **Decision:** Treat `docs/context/decisions.md` and `docs/context/intent-map.md` as the durable home for cross-session truth; keep harness memories only as thin pointers. Propose a first-class agentic-docs durable-memory surface.
- **Rationale:** Owner noted harness memories "while useful are not durable"; durable truth should travel with the repo and be agentic-docs-governed.
- **Evidence:** This decisions log; the proposed bet in `docs/context/intent-map.md` § Active bets.
- **Remaining work:** Spec the agentic-docs durable-memory surface if pursued.

### 2026-06-25 — doc-migrator classify step should fan out subagents
- **Context:** Evidence-based classification of 13 docs ran in a single serial agent (~244s).
- **Decision:** Future `doc-migrator` classify/evidence passes should fan out one subagent per doc (or small batch).
- **Rationale:** Per-doc classification is independent and parallelizes cleanly; serial reading is the bottleneck.
- **Evidence:** This session's single-agent classify run duration (~244s) vs. independent per-doc work.
- **Remaining work:** Apply the improvement to the `doc-migrator` source skill (not the dist copy).

### 2026-06-25 — Use repo-root-relative code-span paths in decisions.md field bullets
- **Context:** A `- **Evidence:** [..](../architecture/agent-practice-docs-engine.md)` bullet produced a strict-blocking `dangling` error.
- **Decision:** In `decisions.md`, write field-bullet paths as repo-root-relative code spans (e.g. `` `docs/architecture/agentic-docs-engine.md` ``), never `../` markdown links.
- **Rationale:** `indexer.py` parses `- **Key:** value` rows anywhere in a doc; `Evidence` maps to an `evidence` edge whose target is resolved repo-root-relative (`repo_root / path_part`), so a `../`-relative path resolves outside the repo and dangles. The last `**Evidence:**` value in the file wins.
- **Evidence:** `src/agentic_docs/indexer.py` lines ~228-265 (evidence branch: `dst = path_part`, `resolved = (repo_root / path_part).exists()`); strict check `links.dangling` on this file before the fix.
- **Remaining work:** Consider hardening agentic-docs to normalize evidence-edge paths or scope field parsing to the Agent Index block.


## 2026-06-25 Doc Retirement

- Plan ID: `dd20bd82ad54adaa8819a2a86c318c10156cda068c0c4c0237d6e42f5664d128`
- Retired: `docs/specs/2026-06-24-single-semantic-model-daemon-design.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/agentic-docs-engine.md`
- Decision: Fully implemented; durable behavior promoted to docs/architecture/agentic-docs-engine.md.
- Retained evidence: `docs/architecture/agentic-docs-engine.md`


## 2026-06-25 Doc Retirement

- Plan ID: `dd20bd82ad54adaa8819a2a86c318c10156cda068c0c4c0237d6e42f5664d128`
- Retired: `docs/specs/2026-06-25-doc-cleanup-index-health-mcp-parity.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/agentic-docs-engine.md`
- Decision: Fully implemented; durable behavior promoted to docs/architecture/agentic-docs-engine.md.
- Retained evidence: `docs/architecture/agentic-docs-engine.md`

### 2026-06-26 — Authored docs are indexable by default
- **Context:** New docs repeatedly landed as `orphan`/`dangling`/untracked until linked + staged, costing strict-check churn across this session.
- **Decision:** Any `docs/**`/`.md` authored as documentation must be made indexable AS it is written — a metadata block (`status` + `last verified`), a link from a governed doc, and `git add` before reindex. Build-consumption markdown (templates, generated fragments, fixtures) is kept OUT of the index via a `agentic-docs.toml` `exclude` glob or `<!-- agentic-docs: ignore -->`.
- **Rationale:** Frontloading the rule prevents the orphan/dangling/untracked friction instead of discovering it at `agentic-docs check`.
- **Evidence:** `AGENTIC-DOCS.md` "Authoring docs (indexable by default)" section; the recurring orphan/dangling fixes this session.
- **Remaining work:** None for guidance; existing checks (`legacy_unverified`, `orphan`, `missing_frontmatter`, `dangling`) already surface violations.

### 2026-06-26 — Superpowers writes to canonical doc folders, not docs/superpowers/
- **Context:** Resolves the standing needs-owner-decision. Superpowers skills default to `docs/superpowers/<kind>/`, the non-canonical location the migration had to clean up.
- **Decision:** Superpowers output goes to canonical `docs/specs`, `docs/plans`, and `docs/<kind>` for any other doc kind it emits — never `docs/superpowers/`. The `superpowers-adapter` path override generalizes from a fixed specs/plans table to "strip the `superpowers/` segment for every kind."
- **Rationale:** Prevents regression of the misplacement the migration fixed, and one rule covers any future Superpowers doc kind.
- **Evidence:** `skills/superpowers-adapter/SKILL.md` Path override (generalized row `docs/superpowers/<kind>/<file>` → `docs/<kind>/<file>`).
- **Remaining work:** None.

### 2026-06-26 — Why token-efficient + 2 execution plans escaped lifecycle detection
- **Context:** A dogfood retirement sweep found `index_health` flagged 11 implemented/retired docs but missed 4 that were also done: the token-efficient summary-mode spec + plan, and the `agentic-docs-specs-execution` and `doc-cleanup-index-health-doc-retirer-mcp-parity` execution plans.
- **Decision:** Treat this as two distinct causes. (1) The token-efficient spec+plan declared `Status: implemented` in YAML frontmatter but kept a stale Agent Index `- **Status:** draft`/`active`; the indexer resolves status with precedence Agent Index → frontmatter and emits no conflict warning, so agentic-docs classified them live and lifecycle detection (implemented/dead only) skipped them. (2) The 2 execution plans were genuinely `active` in both places — their work shipped but status was never bumped.
- **Rationale:** The miss was a silent status-source conflict plus an authoring lag, not randomness. Record it so the engine gap is not rediscovered.
- **Evidence:** `src/agentic_docs/indexer.py` `_first_key` (Agent Index block resolved before frontmatter); `src/agentic_docs/index_health.py` `_LIFECYCLE_CANDIDATE_STATUSES`.
- **Remaining work:** Engine hardening — warn on conflicting status declarations (tracked in `docs/context/intent-map.md` § Active bets).

### 2026-06-26 — Bulk-retire all implemented specs and plans into the architecture doc
- **Context:** After the v0.4.0 release every design spec and implementation plan that produced the engine was implemented (or, for two execution plans, fully shipped). They lingered as non-current-truth clutter with live inbound links.
- **Decision:** Promote all plan/spec-unique durable behavior into `docs/architecture/agentic-docs-engine.md` (skill-specific behavior stays in the `doc-migrator`/`doc-retirer` skills), repoint every inbound link at the architecture doc, then `git rm` 15 docs — leaving `docs/specs/0001-self.md` the only spec and `docs/plans/` empty.
- **Rationale:** Implemented specs/plans are not current truth; the architecture doc + skills + these tombstones hold the durable knowledge. A single source removes drift (this sweep also corrected stale `partial`/`draft`/`deferred` framing in the context docs).
- **Evidence:** `docs/architecture/agentic-docs-engine.md` (promotion target with its own Evidence block); the per-doc tombstones below; implementing code under `src/agentic_docs/` and tests under `tests/`.
- **Remaining work:** None; residual risks tracked in `docs/context/intent-map.md`.

## 2026-06-26 Doc Retirement (bulk: implemented specs & plans)

All entries: outcome `implemented` (durable content promoted), superseded by
`docs/architecture/agentic-docs-engine.md` (skill-design specs also by their skill);
removal on branch `retire/implemented-docs-2026-06-26`.

Plans retired + removed:
- `docs/plans/2026-06-23-hybrid-retrieval.md` — arch § Retrieval & semantic stack.
- `docs/plans/2026-06-24-single-semantic-model-daemon.md` — arch § Retrieval & semantic stack.
- `docs/plans/2026-06-24-embed-daemon-red-team-hardening.md` — arch § Retrieval & semantic stack.
- `docs/plans/2026-06-24-semantic-daemon-release-hardening-v3.md` — arch § Retrieval & semantic stack.
- `docs/plans/2026-06-24-agentic-docs-migration-engine-hardening.md` — arch § Governance & lifecycle engines.
- `docs/plans/2026-06-25-token-efficient-summary-mode.md` — arch § Token-efficient read surface.
- `docs/plans/2026-06-25-doc-cleanup-index-health-doc-retirer-mcp-parity.md` — execution plan, no unique durable content; arch § Governance & lifecycle engines.
- `docs/plans/2026-06-25-agentic-docs-specs-execution.md` — execution plan, no unique durable content; all sequenced specs implemented.

Specs retired + removed:
- `docs/specs/2026-06-24-repo-wide-doc-discovery-design.md` — arch § Repo-wide discovery & indexing.
- `docs/specs/2026-06-24-token-efficient-summary-mode-design.md` — arch § Token-efficient read surface.
- `docs/specs/2026-06-24-single-semantic-model-daemon-design.md` — arch § Retrieval & semantic stack (was already retired in place).
- `docs/specs/2026-06-25-doc-cleanup-index-health-mcp-parity.md` — arch § Governance & lifecycle engines (was already retired in place).
- `docs/specs/2026-06-25-agentic-docs-dogfood-hardening-design.md` — arch § Governance & lifecycle engines (Parsing & resolution hardening).
- `docs/specs/2026-06-25-doc-migrator-fanout-design.md` — durable home `skills/doc-migrator/SKILL.md`; summary in arch § Governance (Bulk migration).
- `docs/specs/2026-06-25-doc-retirer-promote-plans-design.md` — durable home `skills/doc-retirer/SKILL.md` (kind=plan profile); summary in arch § Governance.

Remaining work: none.

### 2026-06-26 — Bulk-retire the v0.5.0/v0.5.4 governance & semantic-serving specs and plans
- **Context:** The second wave of dated specs/plans — status-conflict detection, the `field_conflict` `last_verified` fix, abandonment detection, the completion-verification gate (shipped in v0.5.0), and the semantic-serving diagnosability + empty-chunk fix (shipped in v0.5.4, commit `897dbdd`) — were all `implemented` with `draft` plans and lingered as non-current-truth with live inbound links. The v0.5.4 set was independently verified green before this pass.
- **Decision:** Promote each spec/plan's durable, present-tense behavior into `docs/architecture/agentic-docs-engine.md` (status-conflict was already covered; field-conflict got a temporal-comparison refinement; abandonment, completion-gate, and the semantic-serving truths/inertness/fallbacks/reaper were added), repoint every inbound link at the architecture doc, then `git rm` all 10 docs. `docs/specs/0001-self.md` remains the only spec; `docs/plans/` is left empty.
- **Rationale:** `implemented` means "built; awaiting formal retirement via doc-retirer" (`docs/process/spec-lifecycle.md`). The architecture doc + skills + these tombstones now hold the durable knowledge; one source removes drift. Every spec carried an `## Adversarial Review` section, satisfying the `kind=spec` retirement prerequisite.
- **Evidence:** `docs/architecture/agentic-docs-engine.md` (promotion target + its Evidence block); implementing code under `src/agentic_docs/` (`abandonment.py`, `conflicts.py`, `db_health.py`, `chunk.py`, `embed.py`, `hybrid.py`, `embed_daemon.py`, `server.py`, `index_health.py`) and `scripts/completion_gate.py` + `hooks/hooks.json`; tests under `tests/` (`test_abandonment.py`, `test_conflicts.py`, `test_db_health.py`, `test_chunk.py`, `test_completion_gate.py`, `test_server.py`, `test_hybrid.py`, `test_embed_daemon.py`); the per-doc tombstones below.
- **Remaining work:** None; residual forward-looking intent tracked in `docs/context/intent-map.md` § Deferred work.

## 2026-06-26 Doc Retirement (bulk: v0.5.0/v0.5.4 governance & semantic specs/plans)

All entries: outcome `implemented` (durable content promoted), superseded by
`docs/architecture/agentic-docs-engine.md`; removal on branch
`docs/retire-implemented-specs`.

Plans retired + removed:
- `docs/plans/2026-06-26-status-conflict-detection.md` — arch § Governance & lifecycle engines (Field-conflict detection).
- `docs/plans/2026-06-26-field-conflict-last-verified-fix.md` — arch § Governance & lifecycle engines (Field-conflict detection).
- `docs/plans/2026-06-26-abandonment-detection.md` — arch § Governance & lifecycle engines (Abandonment detection).
- `docs/plans/2026-06-26-completion-gate.md` — arch § Governance & lifecycle engines (Completion-verification gate).
- `docs/plans/2026-06-26-semantic-serving-diagnosability-fix.md` — arch § Retrieval & semantic stack.

Specs retired + removed:
- `docs/specs/2026-06-26-status-conflict-detection-design.md` — arch § Governance & lifecycle engines (already covered; no new prose needed).
- `docs/specs/2026-06-26-field-conflict-last-verified-fix-design.md` — arch § Governance & lifecycle engines (Field-conflict bullet, temporal `last_verified` comparison).
- `docs/specs/2026-06-26-abandonment-detection-design.md` — arch § Governance & lifecycle engines (Abandonment detection).
- `docs/specs/2026-06-26-completion-gate-design.md` — arch § Governance & lifecycle engines (Completion-verification gate).
- `docs/specs/2026-06-26-semantic-serving-diagnosability-fix-design.md` — arch § Retrieval & semantic stack (no-empty-chunk, truthful/inert status, surfaced serving fallbacks, daemon reaper).

Remaining work: none.

### 2026-06-30 — Retire the implemented MCP/CLI parity plan

`docs/plans/2026-06-30-mcp-cli-parity.md` shipped in full: the handoff MCP tools
(`name`/`active`/`check-pointers`/`scan`/`retire`/`prune`), `agentic_docs_list_issues`,
and the prefer-MCP-with-CLI-fallback skill steering. Evidence-backed (commits
`202b7f0`..`c642f15`, 736 passing tests, whole-repo basedpyright clean). Durable
design promoted into [architecture](../architecture/agent-practice-docs-engine.md)
§ Governance & lifecycle engines (the MCP/CLI parity bullet); plan deleted with the
tombstone below. kind=plan needs no `## Adversarial Review`. One residual security
item (no path-traversal guard on handoff path args, consistent with the existing
read-only handoff tools) recorded in [intent-map](intent-map.md) § Deferred work.

## 2026-06-30 Doc Retirement

Outcome `implemented` (durable content promoted), superseded by
`docs/architecture/agentic-docs-engine.md`; removal on branch `main`.

Plans retired + removed:
- `docs/plans/2026-06-30-mcp-cli-parity.md` — arch § Governance & lifecycle engines (MCP/CLI parity bullet: handoff lifecycle tools, `list_issues`, confirm-gating, structured fields vs CLI exit codes, prefer-MCP steering).

Remaining work: none (one deferred security item tracked in intent-map § Deferred work).

### 2026-06-30 — Retire the implemented handoff-skills spec + plan

`docs/specs/2026-06-29-handoff-skills-design.md` (the handoff session-continuity
DESIGN) and `docs/plans/2026-06-29-handoff-skills.md` (its TDD implementation plan)
shipped in full: the `docs/handoff/` convention, the `agentic-docs handoff` CLI group +
`agentic_docs_handoff_*` MCP tools (`src/agentic_docs/handoff.py`, `src/agentic_docs/server.py`),
and the `create-handoff` / `pickup-handoff` skills. The spec sat at a stale
`Status: draft` despite being built (an authoring-lag, not a field-conflict — both
sources read `draft`); the implementation evidence governs. Durable design promoted
into [architecture](../architecture/agent-practice-docs-engine.md) § Session-continuity
handoffs (new section; the implementing tools were already in § Governance &
lifecycle engines, MCP/CLI parity bullet). The two skills' authority lines were
repointed from the dead spec `§2/§5/§6` to that architecture section. The plan
carried no durable design beyond the spec (TDD scaffolding + a plan-execution
red-team whose lessons are embodied in the shipped code/skills), so it is tombstoned
against the same architecture home. kind=plan needs no `## Adversarial Review`; the
spec had one, satisfying the kind=spec prerequisite. Both deleted.

## 2026-06-30 Doc Retirement

Outcome `implemented` (durable content promoted), superseded by
`docs/architecture/agentic-docs-engine.md`; removal on branch `main`.

Specs retired + removed:
- `docs/specs/2026-06-29-handoff-skills-design.md` — arch § Session-continuity handoffs (handoff document/lifecycle/skills design); implementing tools in § Governance & lifecycle engines.

Plans retired + removed:
- `docs/plans/2026-06-29-handoff-skills.md` — execution plan, no unique durable content; arch § Session-continuity handoffs.

Remaining work: none.

### 2026-06-30 — Close the handoff MCP tools' path-traversal gap

Closes the accepted-risk deferred item recorded when MCP/CLI parity shipped (was
`docs/context/intent-map.md` § Deferred work, "No path-traversal guard on handoff
MCP path args"). Every path-typed arg of `agentic_docs_handoff_active`/`_check_pointers`/
`_scan`/`_retire`/`_prune` is now validated repo-relative BEFORE the
`resolved_repo / <arg>` join, reusing the canonical `path_safety` guard
(`validate_repo_relative_path`) that `doc_retire`/`refactor_refs`/`plan_identity`/
`cleanup` already use. Directory-base args that legitimately default to the repo
root (`check_pointers root="."`, the `archive_dir`/`handoff_dir` defaults) use a new
sibling helper `validate_repo_relative_base`, which applies the same
absolute/drive/`..` rejection but permits `""`/`"."`. The shared lexical logic is
factored into a private `_check_absolute_and_traversal` (no copy-paste). Guards run
before any `read_text`/`prune_archive` and before the `confirm` check, so an
arbitrary-file read or arbitrary-dir delete is rejected unconditionally. The CLI
`agentic-docs handoff` group is intentionally left unguarded: it runs at the caller's own
shell privilege, whereas the MCP surface is the one a less-trusted agent drives.
- **Rationale:** the deferred note flagged "revisit if the args ever become untrusted
  input"; the MCP tools ARE the untrusted-agent surface, so the guard belongs there.
- **Evidence:** `src/agentic_docs/path_safety.py` (`validate_repo_relative_base`, shared
  `_check_absolute_and_traversal`); `src/agentic_docs/server.py` (handoff tool guards);
  `tests/core/test_path_safety.py` (5 base-validator tests) + `tests/interfaces/mcp/maintenance/test_handoff_tools.py`
  (17 guard tests, 4 existing handoff tests repointed to repo-relative paths); full
  suite 756 passed / 2 skipped, ruff + basedpyright clean, 2026-06-30.
- **Remaining work:** none.

### 2026-06-30 — Exclude the live handoff dir by a hard engine built-in (not per-repo config)

- **Context:** The handoff convention requires the live `docs/handoff/` dir to be
  agentic-docs-excluded (live handoffs use `kind: handoff`/`status: active`, not valid
  enums — harmless only because unindexed). This was opt-in per repo via
  `agentic-docs.toml` `exclude = ["docs/handoff/**"]`. The footgun already misfired in 2 of
  3 agentic-docs repos here — `detailed-notes` and `agentic-docs-mcp` itself (its live handoff
  surfaced as a perpetual advisory `orphan` in every `check`). Because the `exclude`
  config field REPLACES the default list when a repo sets it, listing any other exclude
  silently dropped the handoff one.
- **Decision:** Make live-handoff exclusion a **hard engine built-in**
  (`discover.HARD_EXCLUDE_GLOBS = ("docs/handoff/**",)`), applied unconditionally in
  `discover._excluded` independent of user `exclude` config — mirroring the existing
  always-on `DEFAULT_EXCLUDES` dir-name set. Scoped to the live dir only:
  `docs/_archive/handoff/` is a different path, NOT matched, so retired handoffs stay
  indexed/searchable. No change to `config.DEFAULT_EXCLUDE` (the built-in covers all
  repos regardless of config; duplicating it there would be redundant). Shipped in v0.5.7.
- **Rationale:** Exclusion is a *correctness requirement* of an agentic-docs-shipped feature,
  not a per-repo preference — so it belongs in the engine, not in every consumer's config.
  One built-in fixes all current and future repos with zero per-repo edits (verified: this
  repo's `check --strict` went from a standing advisory orphan to 0 issues after reindex,
  with no `agentic-docs.toml` change). Redundant `exclude = ["docs/handoff/**"]` entries left
  in consumer tomls (e.g. agentic-docs-maintainer) are harmless no-ops.
- **Evidence:** `src/agentic_docs/discover.py` (`HARD_EXCLUDE_GLOBS` + the unconditional check
  in `_excluded`); `tests/core/test_discover.py` (6 new tests, incl. the survives-custom-user-
  exclude regression + archive-stays-discoverable); full suite 762 passed / 2 skipped,
  ruff + basedpyright clean; live `agentic-docs check --strict` → 0 issues on this repo, 2026-06-30.
- **Remaining work:** none.

### 2026-06-30 — Decompose the architecture monolith + retire the third implemented spec/plan set

- **Context:** `docs/architecture/agentic-docs-engine.md` had grown to a ~320-line
  monolith covering six unevenly-sized subsystems, and three `draft` specs/plans
  still sat in `docs/specs/`/`docs/plans/` describing behavior whose code had since
  shipped — contradicting the architecture's own "historical sources retired" claim
  and a stale `current-state.md` (which asserted v0.5.4 + empty plans).
- **Decision:** (1) Decompose `agentic-docs-engine.md` into a C1 overview/map plus seven
  subsystem docs (retrieval-semantic, read-surface, discovery-indexing,
  lifecycle-engines, mcp-cli-parity, completion-gate, handoffs), content-preserving,
  each with its own Agent Index + Evidence; the overview keeps the original H2
  heading names so existing `§` references still resolve. (2) Verify implementation
  per cluster against code/tests, then promote-and-retire only the genuinely shipped
  set: the async-semantic-daemon spec (covered by `retrieval-semantic.md`) and the
  `agentic-docs check` reference-scan-gating spec + its P1/P2 plans (promoted into
  `discovery-indexing.md` § Check performance, newly authored from their durable
  content). (3) Mark the `agentic-docs check` fixed-cost issue `retired`/Resolved.
  (4) Leave the **Agent doc templates / taxonomy** spec + its P1 plan ACTIVE — only
  `docs/issues/TEMPLATE.md` exists; `agentic-docs new`, first-class `issue`/`decision`
  kinds, the per-kind template set, and the conformance validator are unbuilt
  (`scaffold.py` serves `context-init`, not this feature). Tracked in intent-map.
- **Rationale:** Smaller, well-bounded docs are easier to read and maintain, and the
  per-doc Evidence keeps each subsystem independently verifiable. Retiring only
  evidence-backed implemented docs (not the unbuilt design) follows the doc-retirer
  policy; leaving the templates work active prevents losing real deferred intent.
- **Evidence:** `docs/architecture/{agentic-docs-engine,retrieval-semantic,read-surface,discovery-indexing,lifecycle-engines,mcp-cli-parity,completion-gate,handoffs}.md`;
  implementing code under `src/agentic_docs/` (`embed_daemon.py`; `indexer.py`
  `reference_edges`, `cli.py` `--blocking-only`/`cache=True`, `checks.py`
  `blocking_capable_types`, `parse_cache.py`, `db_baseline.py`) + tests
  (`test_embed_daemon.py`, `test_checks.py`, `test_parse_cache.py`,
  `test_db_baseline.py`, `test_incremental_equivalence.py`, `test_hybrid_incremental.py`);
  the per-doc tombstones below.
- **Remaining work:** Agent doc templates / taxonomy (P1–P4) remains unbuilt; see
  intent-map § Active bets.

#### Doc Retirement (tombstones)

### 2026-06-30 Retired: Async Semantic via Background Daemon — Design
- Old path: `docs/specs/2026-06-26-async-semantic-daemon-design.md`
- Outcome: implemented (daemon shipped; `embed_daemon.py`, `AGENTIC_DOCS_SEMANTIC_MODE`, split extras)
- Superseded by: `docs/architecture/retrieval-semantic.md`
- Removal commit: branch `chore/retire-implemented-arch-source` (merged to `main`)
- Rationale kept: `docs/architecture/retrieval-semantic.md` (§ Single shared embedding daemon) + its Evidence block
- Remaining work: none (residual risks already in intent-map § Deferred work)

### 2026-06-30 Retired: Faster `agentic-docs check` — Reference-Scan Gating & Incremental CLI Build — Design
- Old path: `docs/specs/2026-06-27-agentic-docs-check-incremental-and-scan-gating-design.md`
- Outcome: implemented (reference_edges gate, `--blocking-only`, incremental parse-cache build)
- Superseded by: `docs/architecture/discovery-indexing.md` § Check performance
- Removal commit: branch `chore/retire-implemented-arch-source` (merged to `main`)
- Rationale kept: `docs/architecture/discovery-indexing.md` § Check performance + its Evidence block
- Remaining work: none

### 2026-06-30 Retired: P1 — Reference-Scan Gating & `--blocking-only` — Implementation Plan
- Old path: `docs/plans/2026-06-27-check-perf-p1.md`
- Outcome: implemented
- Superseded by: `docs/architecture/discovery-indexing.md` § Check performance
- Removal commit: branch `chore/retire-implemented-arch-source` (merged to `main`)
- Rationale kept: `docs/architecture/discovery-indexing.md` § Check performance (no plan-unique durable content beyond the spec)
- Remaining work: none

### 2026-06-30 Retired: P2 — Incremental CLI Build (Raw-Parse Cache) — Implementation Plan
- Old path: `docs/plans/2026-06-27-check-perf-p2.md`
- Outcome: implemented
- Superseded by: `docs/architecture/discovery-indexing.md` § Check performance
- Removal commit: branch `chore/retire-implemented-arch-source` (merged to `main`)
- Rationale kept: `docs/architecture/discovery-indexing.md` § Check performance (no plan-unique durable content beyond the spec)
- Remaining work: none

### 2026-06-30 Retired: P1 — Doc Templates, `agentic-docs new` & Routing — Implementation Plan
- Old path: `docs/plans/2026-06-27-doc-templates-p1.md`
- Outcome: implemented
- Superseded by: `docs/architecture/lifecycle-engines.md` § Engines
- Removal commit: branch `docs/post-merge-lifecycle`
- Rationale kept: `docs/architecture/lifecycle-engines.md` § Engines (authoring scaffolds) + Evidence; active remaining phases stay in `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`
- Remaining work: P3 advisory-capable conformance; P4 conformance migration; provisional `Audience` retrieval field

### 2026-06-30 Retired: Doc Templates P2 First-Class Kinds Implementation Plan
- Old path: `docs/plans/2026-06-30-doc-templates-p2-first-class-kinds.md`
- Outcome: implemented
- Superseded by: `docs/architecture/lifecycle-engines.md` § Engines
- Removal commit: branch `feat/doc-templates-p2`
- Rationale kept: `docs/architecture/lifecycle-engines.md` § Engines (first-class `issue`/`decision` kinds and default path inference) + Evidence; active remaining phases stay in `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`
- Remaining work: P3 advisory-capable conformance; P4 conformance migration; provisional `Audience` retrieval field

### 2026-07-01 Retired: Doc Templates P3 Advisory Conformance Implementation Plan
- Old path: `docs/plans/2026-07-01-doc-templates-p3-advisory-conformance.md`
- Outcome: implemented
- Superseded by: `docs/architecture/lifecycle-engines.md` § Engines
- Removal commit: branch `feat/doc-templates-p3`
- Rationale kept: `docs/architecture/lifecycle-engines.md` § Engines (required-section conformance, live advisory severity, repo/scaffold defaults) + Evidence; active remaining phases stay in `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`
- Remaining work: P4 conformance migration; provisional `Audience` retrieval field


## 2026-07-01 Doc Retirement

- Plan ID: `a81e06037187da79b324c1fc244c87be315e5104c8165d7a2056b9c7928c5b36`
- Retired: `docs/plans/2026-07-01-p4-conformance-migration-profile.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/lifecycle-engines.md`
- Decision: P4 conformance-migration profile shipped 2026-07-01; durable behavior promoted to docs/architecture/lifecycle-engines.md § Engines (Conformance-migration profile bullet) and locked by tests in tests/workflows/documents/checks/test_workflow_checks.py and tests/project/test_skills_present.py. Plan had no unique durable content beyond the promotion.
- Residual intent: Run the conformance-migration batches over this repo's 26 advisory missing_section findings (owner-gated per batch); decide build-vs-defer for the provisional Audience field (D7).
- Retained evidence: `docs/plans/skills/doc-migrator/SKILL.md`, `docs/plans/src/agentic_docs/checks.py`, `docs/architecture/lifecycle-engines.md`

## 2026-07-01 Conformance Migration & Severity Lock-in

- Ran the `doc-migrator` conformance-migration profile over the 26 advisory
  `missing_section` findings (queue re-derived from findings per batch; 6
  read-only analyzer subagents, one per doc; writes single-writer in the
  `conformance-migration` worktree; owner approved each batch).
- Batch 1 (kind=issue, 9 findings): canonical-title heading renames in the three
  issue docs (`Evidence — reproduction & diagnosis` → `Evidence`,
  `Root-cause hypotheses (ranked)` → `Root-cause hypotheses`,
  `Recommended next steps` → `Next steps`) plus one truthful
  `Root-cause hypotheses` stub where the existing section records confirmed
  causes. No inbound anchors referenced the old headings.
- Batch 2 (kind=research, 17 findings): additive 1–3-sentence stub sections
  (`Goal`/`Method`/`Evidence`/`Conclusions`/`Next steps`/`What this does NOT
  establish` as missing) summarizing what each research doc already establishes.
- Lock-in (owner-approved): flipped `required_section_live_status_severity` from
  `"advisory"` to `"error"` in `agentic-docs.toml`; verified `agentic-docs check
  --strict` reports 0 issues and `would_block_strict=false` after the flip. New
  live docs missing required sections now block strict. Generated-scaffold
  defaults for new repos stay advisory.


## 2026-07-01 Doc Retirement

- Plan ID: `920e597716ba922f0b768c42b6eaa97bd80271299c0dfd14d5bfae4a3621fb7a`
- Retired: `docs/plans/2026-07-01-audience-field.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/read-surface.md`
- Decision: implemented
- Residual intent: Audience stays provisional in use: cut the field later if corpus use shows it never diverges from Kind.
- Retained evidence: `docs/architecture/read-surface.md`


## 2026-07-01 Doc Retirement

- Plan ID: `920e597716ba922f0b768c42b6eaa97bd80271299c0dfd14d5bfae4a3621fb7a`
- Retired: `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/agentic-docs-engine.md`
- Decision: implemented
- Residual intent: Audience stays provisional in use: cut the field later if corpus use shows it never diverges from Kind.
- Retained evidence: `docs/architecture/agentic-docs-engine.md`


## 2026-07-01 D7 Audience Field Shipped

- **Decision:** Build (not cut) the provisional D7 `Audience` reader-need
  field, per the owner's go and the spec's own trigger: the agentic-docs-maintainer
  corpus organizes docs by reader need where `Kind` doesn't reach
  (`docs/manual/`, `docs/reference/`, `docs/walkthroughs/`, reference-used
  research packets).
- **What shipped:** optional UNVALIDATED string on the node (mirrors `owner`):
  parsed from Agent Index or frontmatter (Agent Index wins), `"audience"` in
  `CONFLICT_FIELDS` (advisory-only by construction), surfaced in every
  `find_docs` row and filterable via `audiences` (MCP) / `--audience` (CLI),
  five kind templates offer a suggested value with parse-safe guidance
  comments. No conformance finding, no default-injection, no inference.
- **Evidence:** `src/agentic_docs/{model,indexer,conflicts,search,server,cli}.py`;
  16 new tests across `tests/test_{parse,model,indexer,conflicts,search,server,cli}.py`;
  merge `c8b0efd`; full suite 846 passed / 2 skipped; `agentic-docs check --strict` 0.
  Durable behavior: `docs/architecture/read-surface.md`.
- **Residual:** the field stays provisional in use — cut it later if corpus
  use shows it never diverges from `Kind`.
- **Engine defects found during the retirement apply** (doc-retirer, plan
  `920e5977`, all hand-corrected in merge `b9186dc`; tracked in
  `docs/issues/2026-07-01-doc-retirer-apply-defects.md`):
  1. reference-rewrite byte offsets go stale after the same file's
     status-bullet edit, corrupting the spliced line;
  2. the status flip writes only the Agent Index bullet, not frontmatter,
     manufacturing a `status` `field_conflict`;
  3. a bare request (no replacement) plans clean (`retire_keep_file`, no
     blockers) but apply errors with "reference cannot be rewritten";
  4. rewrites also target `docs/_archive/**` history and provenance links
     whose prose then reads false — arguably rewrites should not fire at all
     for keep-in-place retirement.

### 2026-07-03 — Markdown worktree preflight and doctor shipped

- **Context:** Agents diagnosing strict-check failures could mistake a
  tracked-but-missing Markdown file for SQLite/cache corruption because
  Git-mode discovery saw the path and indexing crashed on file read.
- **Decision:** Ship a read-only Markdown state inspector, `agentic-docs doctor md`,
  and CLI/MCP preflight gates for Git-mode index builds. Keep untracked Markdown
  advisory-only, keep canonical-location findings from blocking normal indexing,
  and make all suggested mutating actions exact per-path argv arrays.
- **Rationale:** The tool can explain the actual Git/worktree problem before
  indexing, while preserving the safety boundary that agents must explicitly
  stage, move, ignore, or exclude files themselves.
- **Evidence:** `src/agentic_docs/md_state.py`, `src/agentic_docs/discover.py`,
  `src/agentic_docs/cli.py`, `src/agentic_docs/server.py`,
  `docs/architecture/discovery-indexing.md`,
  `docs/architecture/mcp-cli-parity.md`, `tests/index/test_md_state.py`,
  `tests/core/test_discover.py`, `tests/interfaces/cli/`, `tests/interfaces/mcp/`.
- **Remaining work:** None.

## 2026-07-03 Doc Retirement

Outcome `implemented` (durable behavior promoted), superseded by
`docs/architecture/discovery-indexing.md` and
`docs/architecture/mcp-cli-parity.md`; removal on branch `md-worktree-doctor`.

Specs retired + removed:
- `docs/specs/2026-07-03-md-worktree-preflight-and-doctor.md` — arch § Markdown
  state preflight plus MCP/CLI structured error parity.

Plans retired + removed:
- `docs/plans/2026-07-03-md-worktree-preflight-and-doctor.md` — execution plan;
  no unique durable content beyond the promoted architecture and the shipped
  tests/code.

Remaining work: none.

### 2026-08-09 — Report semantic-search configuration separately from runtime health

- **Context:** CLI and MCP status could report a bound lexical backend even when
  default search was configured to request hybrid retrieval, so clients could
  mistake cold runtime state for explicit semantic disablement.
- **Decision:** Add `semantic_search_configured`, `semantic_search_backend`,
  `semantic_mode`, `semantic_connect_only`, and `semantic_device_policy` to
  normal CLI and registered MCP status results. Derive them from environment
  configuration only. Keep `backend`, `embeddings_available`, and
  `semantic_error` as runtime or disk-health facts.
- **Rationale:** Configuration answers what search will request. Daemon
  reachability, model residency, and fallback answer whether that request can run
  semantically now. Mixing those questions made an unloaded or disconnected
  daemon look like semantic search was disabled.
- **Evidence:** `src/agentic_docs/embed.py`, `src/agentic_docs/cli.py`,
  `src/agentic_docs/server.py`, `tests/semantic/embedding/test_embed_mode_selection.py`, `tests/interfaces/cli/`,
  `tests/interfaces/mcp/`, and `docs/architecture/retrieval-semantic.md`; focused
  tests and live CLI/MCP mappings verified 2026-08-09.
- **Remaining work:** Integrate `feat/configured-semantic-status`, release the
  package/plugin, and reinstall clients before deployed status surfaces change.

### 2026-08-09 Retired: Report Configured Semantic Search in Status

- Old path: `docs/specs/2026-08-09-configured-semantic-search-status.md`
- Outcome: implemented
- Superseded by: `docs/architecture/retrieval-semantic.md`
- Removal commit: branch `feat/configured-semantic-status` (pending integration)
- Rationale kept: `docs/architecture/retrieval-semantic.md` and the decision above
- Remaining work: integration, release, and client reinstall

### 2026-08-09 Retired: Configured Semantic Search Status Implementation Plan

- Old path: `docs/plans/2026-08-09-configured-semantic-search-status.md`
- Outcome: implemented
- Superseded by: `docs/architecture/retrieval-semantic.md`
- Removal commit: branch `feat/configured-semantic-status` (pending integration)
- Rationale kept: `docs/architecture/retrieval-semantic.md` and the decision above
- Remaining work: integration, release, and client reinstall

### 2026-08-12 Retired: Embed Daemon Request Framing Implementation Plan

- **Old path:** `docs/plans/2026-08-12-embed-daemon-request-framing.md`
- **Outcome:** implemented.
- **Superseded by:** `docs/architecture/retrieval-semantic.md`.
- **Removal commit:** `0d223be4ad792541f75cc4210530db53b94495d7`.
- **Rationale kept:** `docs/architecture/retrieval-semantic.md` and
  `docs/specs/2026-08-12-embed-daemon-request-framing.md`.
- **Evidence:** v0.9.4 commit `6dd9e1d285ff8817863b796a0d67555cd4ab57fb`;
  1,158 tests passed and 3 skipped; the live household MCP build stored 1,502
  vectors for 1,502 chunks and reported `HybridBackend`.
- **Remaining work:** none.

### 2026-08-26 Keep-in-place retirement rewrites no inbound references

- **Decision:** when `doc-retirer` retires a document but leaves it at its
  original path, every inbound reference to it is report-only. Not just the
  archived ones — all of them.
- **Rationale:** the target stays resolvable at that path forever, so no
  reference to it can dangle. Rewriting one only makes accurate prose read
  false, including historical prose that was correct when written. The evidence
  in the defects issue bears this out: the wrongly rewritten links were in a
  research doc, an issue doc and a retired plan, and none of them was under
  `docs/_archive/`, so an archive-only carve-out would have missed all three.
- **Consequence:** move and delete still rewrite, because those retire the path
  itself, but never under `docs/_archive/`, which is frozen history. The
  `reference cannot be rewritten` crash on a bare keep-in-place request
  disappears as a consequence rather than through a new blocker.
- **Evidence:** commit `b87b5b9`;
  `docs/issues/2026-07-01-doc-retirer-apply-defects.md`;
  `tests/workflows/retire/apply/test_doc_retire_apply_defects.py::test_delete_after_retirement_never_rewrites_archived_history`.

### 2026-08-26 A connect-only client reports what it can attest to, and nothing else

- **Decision:** in connect-only mode, `daemon_status` returns `pid_alive` and
  `command_matches` as `null` rather than a boolean, takes `running` from socket
  connectability alone, and neither reaps nor probes the recorded pid.
  `reap_recorded_daemon_if_any` is a no-op there for the same reason.
- **Rationale:** the recorded pid belongs to the owner's PID namespace. That
  number can name an unrelated local process, so a liveness or command claim
  about it is not a fact this namespace can make. `null` says undetermined,
  which is true; `false` would say checked and negative, which is not.
  `stop_daemon` and `kill_daemon` already refuse outright in this mode on
  exactly this reasoning.
- **Consequence:** waiting on a foreign pid could otherwise reap a real child of
  the local FastMCP process, taking it from asyncio's SIGCHLD watcher. Owner-side
  behaviour is unchanged. `pid_alive` gains `null` as a legitimate value; no
  consumer reads it, so this reaches only JSON output.
- **Evidence:** commits `5ea73b8`, `624983a`, `8ed19a4`;
  `docs/architecture/retrieval-semantic.md` § shared embedding daemon.

### 2026-08-26 The metadata source check guards signalling, not reading

- **Decision:** `_metadata_binding_error` checks only that daemon metadata was
  written for this socket path. The `source` check moved to
  `_metadata_signal_binding_error`, used by `stop_daemon` and `kill_daemon`.
- **Rationale:** a connect-only client resolves the published wheel's path while
  the shared daemon runs from the owner's project venv, so the comparison never
  matches by design and a healthy daemon reported a binding error. Refusing to
  signal a pid recorded by a different installation is a real safety property;
  refusing to read state from it is not. Writing that metadata already requires
  local write access to a private, owner-checked runtime directory, and
  `SO_PEERCRED` independently gates every socket op.
- **Consequence:** stale or version-skewed metadata can now make `daemon_status`
  report a misleading `running` on the owner side. That is a diagnostic
  regression, not a new privilege.
- **Evidence:** commit `5ea73b8`; independent correctness review, 2026-08-26.

### 2026-08-26 Retired: the historical handoff archive

- **Old path:** `docs/_archive/handoff/*.md` (nine files, 1,029 lines).
- **Outcome:** superseded.
- **Superseded by:** `docs/architecture/handoffs.md` for how handoffs work, and
  this log plus [intent-map](intent-map.md) for what those sessions decided and
  shipped. Every outcome the nine recorded — MCP/CLI parity, the doc-template
  P1 through P4 phases, D7, the v0.5.6 and v0.5.7 releases — is already carried
  in one of those two.
- **Removal commit:** recorded below after commit.
- **Rationale kept:** the durable rationale was promoted before this deletion,
  and git history keeps the originals reachable.
- **Note on the delay:** this was planned on 2026-07-15 on branch
  `docs/retire-archive` and sat unmerged for six weeks. The deletion was applied
  by hand on 2026-08-26 rather than by cherry-picking that commit, because
  `decisions.md` had grown well past the line the old patch targeted.
- **The directory stays a live destination.** `docs/_archive/handoff/` is where
  `handoff retire` still moves a retired handoff. `skills/create-handoff`,
  `skills/pickup-handoff`, and `docs/architecture/handoffs.md` all name that
  path, and `agentic-docs.toml` still excludes it from the index. Emptying it does
  not retire the path.
- **Remaining work:** none.

### 2026-08-26 The decisions log is not legacy; supersession is what promotes a decision out of it

- **Decision:** `docs/context/decisions.md` and the per-decision `decision` kind
  in `docs/decisions/` both stay. Append to the log by default. Move a decision
  into its own governed doc when it is superseded or otherwise needs a status of
  its own.
- **Rationale:** the log is the right default for a repo this size because it
  costs no ceremony and a reader gets the whole history in one file. What it
  cannot do is give one decision a lifecycle. It is a single node with a single
  status, so a superseded entry has nowhere to carry `Superseded-by` and cannot
  be retired on its own. Supersession is therefore the natural promotion
  trigger, and it is the rule the shipped guidance already states.
- **Measured:** 626 lines and 32 entries after two months, written across 23
  commits. A search for the text of one entry returns the whole file as a single
  node scoring 0.811, so reaching one decision needs `body_mode="section"`. That
  is workable, and it is the cost the log carries.
- **Consequence:** the log will keep growing. Revisit if reaching a single
  decision through section mode stops being practical, which is a retrieval
  problem, not a line count.
- **Evidence:** `agentic-docs search` against this repo on 2026-08-26;
  `docs/issues/2026-08-13-decisions-append-only-guidance-contradicts-decision-kind.md`.

### 2026-08-26 `agentic-docs new` gains `decision`, and `issue` waits

- **Decision:** wire `decision` into `agentic-docs new`. Leave `issue` out.
- **Rationale:** everything `decision` needs already exists. Its template
  carries exactly the four placeholder tokens the renderer substitutes, the kind
  is first-class in `model.py`, and `config.py` already infers it for
  `decisions/**`. The change is two map entries. `docs/issues/TEMPLATE.md`
  carries no placeholder tokens at all, so wiring it would mean authoring the
  template first, which is a separate piece of work with its own choices.
- **Consequence:** filing an issue stays a copy-the-template job until someone
  decides what the issue template's tokens should be.
- **Evidence:** `src/agentic_docs/scaffold_doc.py` `KIND_DIRS` and
  `KIND_STATUS_DEFAULT`; `docs/decisions/TEMPLATE.md` versus
  `docs/issues/TEMPLATE.md`.


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/specs/2026-07-11-cross-container-embed-daemon-sharing.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Shipped in 0.7.0. The two-tier daemon lifecycle, the honest AGENTIC_DOCS_EMBED_DEVICE policy with CPU fallback, connect-only clients that never spawn a rogue model, and the AGENTIC_DOCS_EMBED_SOCKET_ID rendezvous pin are all durable behaviour in retrieval-semantic.md.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/plans/2026-07-11-cross-container-embed-daemon-sharing.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Implementation plan for the 0.7.0 cross-container sharing spec. Every task shipped; the behaviour it produced lives in retrieval-semantic.md.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/specs/2026-07-12-client-hybrid-search-sqlite-vec-and-daemon-env.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Shipped in 0.8.0. sqlite-vec is a base dependency and the client manifest carries the daemon-connect env, so a torch-free client reaches the shared daemon instead of falling back to lexical.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/specs/2026-07-12-daemon-pollable-status.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Shipped in 0.8.0. The pure status op, the ensure load-trigger, the daemon-written status file and PROTOCOL_VERSION 3 are documented in retrieval-semantic.md.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Combined implementation plan for the two 0.8.0 specs. Tasks 1 to 6 shipped and released.
- Residual intent: Task 7's host status-tray migration, reading embed-<digest>.sock.status.json instead of scraping nvidia-smi and pgrep, was never done and lives in a separate repository. Tracked in docs/process/2026-08-26-host-and-shared-devtools-work.md.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/specs/2026-07-18-shared-semantic-daemon-supervision.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Both phases deployed. The product phase shipped agentic-docs embed-daemon loader-status on 2026-07-19; the host phase runs as a user service in machine-configuration.
- Residual intent: Supervision, Docker, devcontainer and systemd behaviour stay out of this repository by design. The host side is not verifiable from here.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/plans/2026-07-18-shared-semantic-daemon-product-work.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Product-phase plan for the supervision design. Completed 2026-07-19: loader-status ships as a torch-free read that never spawns a daemon, loads the model, or kills anything.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/specs/2026-08-12-embed-daemon-request-framing.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/retrieval-semantic.md`
- Decision: Shipped in 0.9.4. Bounded document request framing keeps the 1 MiB limit, batches exact encoded frames, allows one logical recovery, and bounds server reads at 2 MiB under the original deadline.
- Retained evidence: `docs/architecture/retrieval-semantic.md`


## 2026-08-27 Doc Retirement

- Plan ID: `61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9`
- Retired: `docs/plans/2026-07-01-p4-conformance-migration-profile.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/lifecycle-engines.md`
- Decision: P4 shipped 2026-07-01. The conformance-migration profile lives in skills/doc-migrator/SKILL.md and its durable behaviour is in lifecycle-engines.md. The migration ran the same day, closing all 26 advisory missing_section findings.
- Retained evidence: `skills/doc-migrator/SKILL.md`, `tests/workflows/documents/checks/test_workflow_checks.py`, `tests/project/test_skills_present.py`, `docs/architecture/lifecycle-engines.md`


## 2026-08-27 Doc Retirement

- Plan ID: `c7c29c828fa4ac3164fa0fbc3be56927f881591d275c7d48bb645f7bcb4447a1`
- Retired: `docs/specs/2026-07-11-writing-standard-integration-design.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/writing-standard.md`
- Decision: Shipped July 2026. Durable behaviour now lives in docs/architecture/writing-standard.md, written on 2026-08-27 from the source rather than from this spec. Writing that doc corrected three claims this spec made: only writing standard reports standard_version, not every exposure; linked_heading is unreachable from every shipped surface, not best-effort; and compute_frozen_regions has a third keyword-only parameter this spec's signature predates.
- Residual intent: Task 7's cross-repo consumer, the writing-docs plugin in shared-devtools, is recorded as landed but could not be located on that repo's working tree. This repo contains no hash, gate or pin-checking test, so the pinned-consumer arrangement is documented intent rather than verified state. Tracked in docs/process/2026-08-26-host-and-shared-devtools-work.md.
- Retained evidence: `docs/architecture/writing-standard.md`


## 2026-08-27 Doc Retirement

- Plan ID: `c7c29c828fa4ac3164fa0fbc3be56927f881591d275c7d48bb645f7bcb4447a1`
- Retired: `docs/plans/2026-07-11-writing-standard-integration-plan.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/writing-standard.md`
- Decision: Implementation plan for the writing-standard design. Tasks 1 to 6 landed 2026-07-11 and every box is ticked; the plan's own status said draft until 2026-08-26. The behaviour it produced is in docs/architecture/writing-standard.md.
- Residual intent: Task 7 lives in the separate shared-devtools repo and is not verifiable from here.
- Retained evidence: `docs/architecture/writing-standard.md`


## 2026-08-27 Doc Retirement

- Plan ID: `c7c29c828fa4ac3164fa0fbc3be56927f881591d275c7d48bb645f7bcb4447a1`
- Retired: `docs/specs/2026-07-13-deferred-mcp-tool-discovery-design.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/mcp-cli-parity.md`
- Decision: Implemented 2026-08-26 in 5ee0c8b. The ordered discovery gate lives in skills/using-agentic-docs/SKILL.md and its durable contract is now recorded in docs/architecture/mcp-cli-parity.md: absence from the initial catalog is not evidence the server is down, and the CLI fallback is permitted only after deferred discovery returns nothing. Two tests pin it, one on the source skill and one on the packaged copy.
- Retained evidence: `docs/architecture/mcp-cli-parity.md`


### 2026-08-28 — Delete the retired doc corpus instead of leaving it in the tree

- **Context:** Twenty-two retired documents still sat at full length in `docs/`
  — eight specs, six plans, six resolved issue reports, one shipped feature
  request, and one archived handoff — about 4,500 lines of dead text competing
  with the architecture docs in every search. Each already had a tombstone in
  this log naming its replacement.
- **Decision:** delete all twenty-two. This is not a policy change: it restores
  the documented default. `docs/process/spec-lifecycle.md` § Archive Policy says
  "retirement is deletion. Archive is a last resort, not a default", and its
  step 6 says "delete spec (archive only if durable rationale present)". The
  earlier sweeps used the `retire_with_decision` keep-file action instead, which
  no decision ever called for.
- **This does not reverse the 2026-08-26 keep-in-place entry.** That entry
  decided what happens to inbound references *when* a retirement keeps a doc at
  its path, and says plainly that "move and delete still rewrite". Deleting is
  the branch it already anticipated, so every inbound reference here was
  rewritten by hand.
- **What was upgraded into architecture first.** Coverage was verified per
  document, not assumed from the tombstones, and four gaps were filled before
  anything was deleted:
  - `lifecycle-engines.md` said `agentic-docs new` was limited to the four P1 kinds
    and that the `decision` template had to be copied by hand. It scaffolds all
    six kinds; `KIND_DIRS` and `KIND_STATUS_DEFAULT` are the source of truth.
  - `lifecycle-engines.md` said this repo opts into
    `required_section_live_status_severity = "advisory"`. It has been locked at
    `"error"` since the 2026-07-01 conformance migration; advisory remains what
    generated `agentic-docs.toml` writes for a new repo.
  - `lifecycle-engines.md` gained § Link resolution stays inside the repo, the
    `_norm_join` leading-`/` and `_resolve_doc_link` `is_file()` behavior that
    previously existed only in the deleted link-resolution issue.
  - `handoffs.md` gained the two pieces the timing work deliberately did not
    build — a `context_state` field and a `agentic-docs handoff should-create`
    helper — and why, which previously existed only in the deleted feature
    request.
- **Removal commit:** the single commit on branch `docs/retire-and-remove`,
  merged to `master` on 2026-08-28. `git log --diff-filter=D -- docs/` finds it.
- **Rationale kept:** the per-document tombstones above this entry, unchanged;
  the architecture docs named in each; and git history, which holds every
  deleted file in full.
- **Remaining work:** none. The residual intent each tombstone recorded is
  already carried in `docs/context/intent-map.md` and
  `docs/process/2026-08-26-host-and-shared-devtools-work.md`.
- **Evidence:** `docs/process/spec-lifecycle.md` lines 132 and 158-162;
  the 2026-08-26 entry "Keep-in-place retirement rewrites no inbound
  references" above; `src/agentic_docs/scaffold_doc.py` (`KIND_DIRS`,
  `KIND_STATUS_DEFAULT`); `agentic-docs.toml`
  (`required_section_live_status_severity = "error"`);
  `src/agentic_docs/indexer.py` (`_norm_join`, `_resolve_doc_link`).

#### 2026-08-28 Deleted documents and where their content now lives

| Deleted | Content now in |
|---|---|
| `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` | `docs/architecture/lifecycle-engines.md`, `read-surface.md` |
| `docs/specs/2026-07-11-cross-container-embed-daemon-sharing.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/specs/2026-07-11-writing-standard-integration-design.md` | `docs/architecture/writing-standard.md` |
| `docs/specs/2026-07-12-client-hybrid-search-sqlite-vec-and-daemon-env.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/specs/2026-07-12-daemon-pollable-status.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/specs/2026-07-13-deferred-mcp-tool-discovery-design.md` | `docs/architecture/mcp-cli-parity.md` |
| `docs/specs/2026-07-18-shared-semantic-daemon-supervision.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/specs/2026-08-12-embed-daemon-request-framing.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/plans/2026-07-01-audience-field.md` | `docs/architecture/read-surface.md` |
| `docs/plans/2026-07-01-p4-conformance-migration-profile.md` | `docs/architecture/lifecycle-engines.md` |
| `docs/plans/2026-07-11-cross-container-embed-daemon-sharing.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/plans/2026-07-11-writing-standard-integration-plan.md` | `docs/architecture/writing-standard.md` |
| `docs/plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/plans/2026-07-18-shared-semantic-daemon-product-work.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/feature-requests/2026-07-03-context-aware-handoff-timing.md` | `docs/architecture/handoffs.md` § Timing |
| `docs/issues/2026-06-26-semantic-search-falls-back-to-lexical.md` | `docs/architecture/retrieval-semantic.md` |
| `docs/issues/2026-06-27-agentic-docs-check-fixed-cost-and-advisory-noise.md` | `docs/architecture/discovery-indexing.md` § Check performance |
| `docs/issues/2026-06-27-using-agentic-docs-no-fallback-when-agentic-docs-md-absent.md` | `AGENTIC-DOCS.md`; `skills/using-agentic-docs/SKILL.md` |
| `docs/issues/2026-07-01-doc-retirer-apply-defects.md` | `docs/architecture/lifecycle-engines.md` |
| `docs/issues/2026-07-14-link-resolution-absolute-target-probe.md` | `docs/architecture/lifecycle-engines.md` |
| `docs/issues/2026-08-13-decisions-append-only-guidance-contradicts-decision-kind.md` | `AGENTIC-DOCS.md` § Injected ground truth; the 2026-08-26 entry above |
| `docs/_archive/handoff/2026-07-02-102336-d7-shipped-and-closed-next-agentic-docs-maintainer-feature-request-migration.md` | git history (archive prune, per `docs/architecture/handoffs.md`) |


## 2026-10-16 — Retain bge-m3 CPU retrieval after measured candidate trials

Keep the shared bge-m3 CPU owner and current retrieval defaults. The [measured decision](../decisions/2026-10-16-retain-bge-cpu-retrieval.md) records the completed embedding/reranking comparisons, failed conversions, bounded torch-free daemon trials and cost limits. Replacement deployment is declined for this roadmap run; source release and consumer acceptance remain open.


### 2026-11-30 — Complete the Agent Practice Docs cutover
- **Context:** Earlier entries record the project and deployment identifiers used at the time.
- **Decision:** Use the Agent Practice Docs names for active source, documentation and installations.
- **Rationale:** The owner approved a direct cutover of the Agent Practices family.
- **Evidence:** `AGENT-PRACTICE-DOCS.md`, `docs/user-manual.md` and `release-pin.txt`.
- **Remaining work:** Use the installed runtime and published source to verify the same canonical names.

### 2026-12-18 Retired: docs/issues/2026-11-24-parser-slugs-raw-heading-source.md
- Retired: `docs/issues/2026-11-24-parser-slugs-raw-heading-source.md`
- Action: retire in place (inbound links from plans and process records kept)
- Outcome: Resolved in `cb88f9c`; checked against source `4b118f8` and the installed 0.15.1 runtime.
- Evidence: the report's `## Resolution` section.

### 2026-12-18 Retired: docs/issues/2026-11-24-parser-skips-html-links-and-encoded-fragments.md
- Retired: `docs/issues/2026-11-24-parser-skips-html-links-and-encoded-fragments.md`
- Action: retire in place (inbound links from plans and process records kept)
- Outcome: Resolved in `cb88f9c`, `4fbd10a`; checked against source `4b118f8` and the installed 0.15.1 runtime.
- Evidence: the report's `## Resolution` section.

### 2026-12-18 Retired: docs/issues/2026-11-24-self-links-produce-no-edge.md
- Retired: `docs/issues/2026-11-24-self-links-produce-no-edge.md`
- Action: retire in place (inbound links from plans and process records kept)
- Outcome: Resolved in `cb88f9c`; checked against source `4b118f8` and the installed 0.15.1 runtime.
- Evidence: the report's `## Resolution` section.

### 2026-12-18 Retired: docs/issues/2026-08-27-writing-scope-doc-shapes-diverge-across-cli-and-mcp.md
- Retired: `docs/issues/2026-08-27-writing-scope-doc-shapes-diverge-across-cli-and-mcp.md`
- Action: retire in place (inbound links from plans and process records kept)
- Outcome: Resolved in `ecd9f34`; checked against source `4b118f8` and the installed 0.15.1 runtime.
- Evidence: the report's `## Resolution` section.

### 2026-12-18 Retired: docs/issues/2026-08-27-doc-retirer-tombstone-format-breaks-heading-retrieval.md
- Retired: `docs/issues/2026-08-27-doc-retirer-tombstone-format-breaks-heading-retrieval.md`
- Action: retire in place (inbound links from plans and process records kept)
- Outcome: Resolved in `ecd9f34`; checked against source `4b118f8` and the installed 0.15.1 runtime.
- Evidence: the report's `## Resolution` section.
