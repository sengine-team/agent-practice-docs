---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: C1
---

# Doc Lifecycle Hygiene — Design

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** implementing git-velocity abandonment detection, the
  `verify-not-abandoned` skill, the field-conflict `last_verified` follow-ups, or
  the completion-verification docgraph gate.
- **Search terms:** abandonment detection, git velocity, commits since, stale,
  verify-not-abandoned, last_verified, completion gate, reindex hook.

## Problem

Three gaps in doc lifecycle hygiene:

1. **No abandonment signal.** Staleness is a **fixed** 30-day threshold
   (`freshness_days` → `stale_since`). A spec/plan that the repo has clearly moved
   past — many commits landed since it was last touched — is not surfaced as
   likely-dead. There is no measure of "how far git has got since the doc was
   built or last verified/edited." (`git_mtime` exists as a `last_verified`
   fallback but nothing exposes commits-since.)
2. **A field-conflict false positive.** The `last_verified` branch of
   `detect_field_conflicts` flags same-instant-different-format values
   (`2026-06-26` vs `2026-06-26T00:00:00`) as a conflict, and lacks tests for
   `abandoned` dead-status suppression and the same-date case.
3. **Completion ≠ graph freshness.** Tests can pass while the docgraph index is
   stale or a change introduced a dangling link / new conflict. "Done" should
   include "the graph reflects reality."

## Goals

- **Abandonment detection (A):** a deterministic, git-velocity-aware metric that
  flags spec/plan docs as `abandonment_candidate` when the repo has moved on AND
  the doc is calendar-stale, surfaced as an advisory `index_health` finding.
- **Resolution skill (B):** a `verify-not-abandoned` skill that adjudicates each
  candidate (refresh / retire / abandon) behind a human gate.
- **Field-conflict follow-ups (C):** fix the `last_verified` false positive and
  add the missing tests.
- **Completion gate (D):** make "reindex + graph check" part of
  verification-before-completion — block a completion claim on a *newly
  introduced* dangling link, surface new advisories — enforced by skill-wiring
  AND a `.md`-gated harness hook.

## Non-goals

- Auto-retiring or auto-editing any doc. The metric only *flags*; all writes are
  human-gated and routed through `doc-retirer`.
- Replacing the existing `stale`/`freshness_days` signal. `stale` ("re-verify a
  calendar-old doc") stays; `abandonment_candidate` is a distinct,
  velocity-aware, spec/plan-scoped signal with a different remediation
  ("repo moved on → decide retire/abandon").
- Putting git/velocity computation into `docgraph check` (the fast graph-integrity
  path stays git-free). Abandonment lives in `index_health`, which already does
  per-doc git calls.
- Blocking completion on pre-existing graph debt — only on issues the change
  introduced.

## Design

### Part A — abandonment metric (engine, `index_health`, kind ∈ {spec, plan})

Per spec/plan doc (skip any doc with no git history — untracked / unmerged):

- `doc_last_sha = git rev-list -1 HEAD -- <path>`.
- `commits_since = git rev-list --count <doc_last_sha>..HEAD` — commits to the
  repo since the doc was last touched ("how far git has got").
- `repo_velocity = (git rev-list --count --since="<velocity_window_days> days ago" HEAD)
  / velocity_window_days` (commits/day).
- `X_days = clamp(commit_budget / max(repo_velocity, ε), min_age_days, max_age_days)`
  — the days it would take the repo to accrue `commit_budget` commits at current
  pace. Fast repo → short X; quiet repo → long X (up to the clamp).
- `doc_anchor = max(declared last_verified, git_mtime(doc))`;
  `age_days = (today − doc_anchor).days`.
- **`abandonment_candidate` ⇔ enabled AND `commits_since > commit_floor` AND
  `age_days > X_days`.** The commit floor guarantees the repo genuinely moved; the
  age floor guarantees calendar-staleness (a same-day commit burst alone won't
  trip it).

`repo_velocity` is computed **once per `build_index_health`** and passed to the
per-doc check (not recomputed per doc). The metric helper lives in a new pure-ish
module `src/docgraph/abandonment.py` that takes already-fetched git counts +
config and returns an `AbandonmentMetric | None`; the git subprocess calls are
thin wrappers (mirroring `infer.git_mtime`).

**Config** `[workflow.abandonment]` in `docgraph.toml` (all tunable):
`enabled` (default `true`), `commit_floor` (30), `commit_budget` (50),
`velocity_window_days` (90), `min_age_days` (14), `max_age_days` (365).

**Finding:** `IndexHealthFinding(type="abandonment_candidate", path, detail="commits_since=<n> (floor <f>); age=<a>d > X=<x>d at <v>/day", severity="advisory", recommended_skill="verify-not-abandoned", status=<doc.status>)`,
plus `counts["abandonment_candidates"]`. Advisory → never blocks `--strict`. Not
emitted by `docgraph check` (git-free path).

### Part B — `verify-not-abandoned` skill

Trigger: `abandonment_candidate` findings from `index_health`. Preconditions
mirror `doc-retirer`/`status-reconciler` (isolated worktree, `git status
--porcelain` clean, refuse to modify dirty files not touched here; findings are
the source of truth — never hand-listed).

Per candidate, a **read-only** analyzer reads the doc, its `git log -- <path>`,
and the relevant code/specs, and proposes exactly one of:
- **still-active** → refresh `last_verified` to today in BOTH frontmatter and the
  Agent Index bullet (keep them in agreement — do not create a field conflict);
- **implemented / superseded** → hand to `doc-retirer` (promote-then-retire);
- **abandoned** → hand to `doc-retirer` to set `abandoned` + tombstone;
- **uncertain** → route to `intent-map.md` needs-owner-decision via
  `context-curator`; leave the doc untouched.

Writes are human-gated (the manifest of proposals is reviewed before write-back);
deletion/tombstone is always `doc-retirer`'s job, run as a serial wave after
refresh writes settle. Only the analyzer fans out.

### Part C — field-conflict `last_verified` follow-ups (`src/docgraph/conflicts.py`)

Replace the `last_verified` branch of `_values_conflict` so it does not flag
same-instant-different-format:

- `na, nb = _norm_scalar(a), _norm_scalar(b)`; if `na == nb` → no conflict.
- `da, db = _parse_temporal(a), _parse_temporal(b)` where `_parse_temporal` tries
  `date.fromisoformat`, then `datetime.fromisoformat(...).date()`.
- If both parse → conflict iff `da != db` (so `2026-06-26` == `2026-06-26T00:00:00`
  → no conflict; genuinely different dates still conflict).
- Else → raw compare (already differs, so conflict) — preserves the "both
  unparseable but different still surfaces" guarantee.

Add tests: `abandoned` dead-status suppression (parallel to the existing
`retired`/`superseded` test); same-date-different-format → no conflict;
different-date-different-format → still a conflict.

### Part D — completion-verification docgraph gate (new-vs-baseline)

**Rule:** a completion claim must (1) reindex same-turn after any `.md` change,
(2) re-run the graph checks, (3) classify issues vs a baseline of what existed
before the change: a **newly introduced `dangling`** (strict-blocking) **blocks**
the completion claim; **new advisories** (`field_conflict`,
`abandonment_candidate`, `orphan`, `legacy_unverified`) are **surfaced and must be
acknowledged**, not silently passed; **pre-existing issues never block**.

Enforced two ways:

- **Skill-wiring (primary):** `superpowers-adapter`'s context preflight snapshots
  `docgraph check` + `index_health` issue ids to a scratch file; its governance
  postflight (the completion gate) reindexes, re-checks, and **diffs vs the
  snapshot** to compute new-vs-known with no committed baseline. A DOCGRAPH.md
  "completion verification" clause documents the rule so any agent following the
  skills performs it.
- **Harness hook (backstop):** a docgraph **plugin** `Stop` hook (NOT a per-repo
  `.claude/settings.json` entry — `.claude/` is gitignored, so settings wiring
  would not travel; the plugin hook ships with the install). The hook runs a
  tracked script `scripts/completion_gate.py` that:
  1. computes changed markdown: `git status --porcelain` filtered to `*.md`
     (staged ∪ unstaged ∪ untracked). **If none → exit 0 silently** (pure-code
     work is unaffected).
  2. otherwise `docgraph reindex` then `docgraph check` — using
     `check --baseline <path>` if a tracked baseline file is configured, else a
     plain check.
  3. **blocks** the stop (block decision + reason) on a new `dangling`; prints an
     advisory summary otherwise.
  4. degrades safe: missing git / missing baseline / docgraph error → surface a
     warning, do not hard-fail.
  `plugin.json` declares the hook; `scripts/build_plugin.py` packages the script
  into the plugin artifact.

## Error handling

- **A:** doc with no git history (`doc_last_sha` empty) → not a candidate.
  `repo_velocity == 0` (no commits in window) → `X_days = max_age_days`. Shallow
  clone (rev-list truncated) → treat counts as lower bounds; if unreliable, skip
  (not a candidate) rather than false-flag. `git` absent → abandonment section
  skipped, `counts["abandonment_candidates"] = 0`, no findings.
- **B:** analyzer cannot decide → `uncertain` → needs-owner-decision, doc
  untouched. Bounded; never auto-writes.
- **C:** neither side parses as a date → raw-string comparison (unchanged
  guarantee).
- **D:** no `.md` changed → no-op. docgraph/git failure in the hook → non-blocking
  warning. The hook only hard-blocks on a *new* `dangling`.

## Testing

- **A:** unit-test `abandonment.py` over synthetic git counts — candidate when
  both conditions hold; not when only one holds; clamp behavior; zero-velocity →
  max X; no-history → None. An `index_health` integration test builds a tiny git
  repo, makes N commits after a spec's last touch, and asserts the
  `abandonment_candidate` finding + `counts`. Assert process/architecture/research
  docs are NOT flagged (kind scope).
- **B:** skill present + substantive assertions (`test_skills_present.py`); a
  baseline failing case + application test per `superpowers:writing-skills`;
  packaging guards (`REQUIRED_SKILL_FILES`, `WORKFLOW_SKILLS`).
- **C:** the three detector tests above; full `tests/test_conflicts.py` green.
- **D:** unit-test `completion_gate.py` — no-md → exit 0 silent; new-dangling →
  block; advisory-only → pass with summary; missing baseline/git → non-blocking
  warning. A test that `plugin.json` declares the hook and the build packages the
  script.

## Adversarial Review

- **Abandonment false positives on finished-but-correct docs.** A done spec that
  is still accurate gets flagged just because the repo moved on. Mitigation:
  scope to `spec`/`plan` only (process/architecture/research excluded); the
  finding is advisory; the skill is human-gated and "refresh `last_verified`" is a
  first-class outcome — flagging ≠ retiring.
- **Per-doc git-call cost.** Mitigation: scoped to specs/plans (a small set);
  velocity computed once per run; degrade-skip if git is unavailable.
- **Velocity instability** (shallow clones, brand-new repos, monorepo bursts).
  Mitigation: ε-guarded division, `min/max_age_days` clamp, lower-bound treatment
  + skip on unreliable rev-list.
- **`.claude/` is gitignored, so a settings.json hook wouldn't be shared.**
  Mitigation: ship the gate as a *plugin* hook (the chosen mechanism); the script
  is tracked and packaged by the build; document a manual `.claude/settings.json`
  fallback for non-plugin installs.
- **Hook blocking UX.** A Stop hook that blocks wrongly is costly. Mitigation:
  only a *new* `dangling` blocks (advisories never do); `.md`-gated so pure-code
  work is untouched; degrade-safe on any tooling error.
- **Reindex-on-every-stop cost.** Mitigation: the `.md`-changed gate makes the
  hook a no-op for non-doc changes.
- **Redundant governance** (skill-wiring + hook both run). Accepted: the hook is
  the backstop for when skills are skipped; both are idempotent and cheap on a
  clean tree.
- **`abandonment_candidate` vs `stale` overlap.** A doc can be both. Accepted:
  distinct findings, distinct remediation; the skill consults both.
- **New `verify-not-abandoned` + existing `status-reconciler`/`doc-retirer`
  proliferation.** Mitigation: `verify-not-abandoned` owns only the
  abandonment-candidate triage and delegates all deletion/tombstone to
  `doc-retirer` — no overlapping write authority.

## Resolution

_To be completed when implemented._
