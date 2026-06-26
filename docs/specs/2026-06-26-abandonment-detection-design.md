---
Status: implemented
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: C1
---

# Abandonment Detection — Design

## Agent Index

- **Kind:** spec
- **Status:** implemented
- **Level:** C1
- **Read when:** implementing git-velocity abandonment detection for specs/plans
  or the doc-retirer abandonment-triage outcome.
- **Last verified:** 2026-06-26
- **Search terms:** abandonment, subject churn, git velocity, commits since,
  last_verified, doc-retirer triage, lifecycle.

## Problem

Staleness today is a **fixed** 30-day calendar threshold (`freshness_days` →
`stale_since`). There is no signal for a spec/plan whose **subject moved on**
(code shipped/changed) while the doc itself was never updated or retired — the
real shape of an abandoned design doc.

The naive "commits since the doc was touched, repo-wide" metric is wrong: it
measures repo busyness, not abandonment. Measured on this repo, `0001-self.md`
(2 days old, fine) already had `commits_since = 132` of unrelated churn. The
metric must be scoped to the doc's **subject area**, anchored to when the doc was
last **verified**, and must not duplicate or invert the existing `stale` signal.

## Goals

- A deterministic, **subject-scoped**, velocity-aware metric that flags a
  live spec/plan as `abandonment_candidate` when the code/subject it documents
  moved on substantially while the doc sat unverified.
- Surface it as an **advisory** `index_health` finding (git-aware path; `check`
  stays git-free), recommending the **doc-retirer** abandonment-triage outcome.
- Fold triage into `doc-retirer` (no new skill).

## Non-goals

- Repo-wide (global-churn) counting. Subject-scoped only.
- Flagging dead (`retired`/`superseded`/`abandoned`) or already-`implemented`
  docs — those have `lifecycle_candidate`. Abandonment is for **live,
  not-yet-classified** docs (`active`/`draft`/`partial`/`built`/`stale`).
- A new skill, auto-editing, or auto-retirement. Triage is human-gated in
  doc-retirer.
- Replacing `stale`. `stale` ("re-verify a calendar-old doc") stays.

## Design

### Subject-scoped metric (engine, `index_health`, kind ∈ {spec, plan})

Definitions, per candidate doc:

- `subject_pathspec` = the repo minus the docs roots, e.g. git pathspec
  `. :(exclude)<docs_root>` for each configured docs root (config override:
  `subject_paths`). This is "the area the doc documents," not the docs tree.
- `doc_anchor` = the declared `last_verified` if present, else `git_mtime(doc)`
  (day-granular). Anchoring on the **declared** date (not the doc's last-commit
  SHA/date) means a typo/lint/rename commit to the doc itself does not reset the
  signal. (Implementation note: the literal `max(declared, git_mtime)` was
  rejected during implementation — `git_mtime` IS the doc's last-commit date, so
  `max` would reset the anchor on any touch, contradicting this rationale.)
- `subject_churn = git rev-list --count --no-merges --since=<doc_anchor> HEAD -- <subject_pathspec>`
  — non-merge commits to the subject area since the doc was last verified.
- `subject_velocity = (git rev-list --count --no-merges --since="<velocity_window_days> days ago" HEAD -- <subject_pathspec>) / min(velocity_window_days, repo_age_days)`
  (commits/day; `repo_age_days` from the first commit date, so a young repo isn't
  divided by a too-large window).
- `X_days = clamp(commit_budget / max(subject_velocity, ε), min_age_days, max_age_days)`.
- `age_days = (today − doc_anchor).days`.
- **`abandonment_candidate` ⇔** `enabled` AND `kind ∈ {spec, plan}` AND
  `status ∉ _LIFECYCLE_CANDIDATE_STATUSES` (i.e. not implemented/dead) AND
  `subject_churn > commit_floor` AND `age_days > X_days`.

`subject_velocity` is computed **once** per `build_index_health` (one git call),
not per doc. The git wrappers + pure compute live in a new
`src/docgraph/abandonment.py` (mirroring `infer.git_mtime`).

**Config** `[workflow.abandonment]` (new `AbandonmentConfig(BaseModel)` on
`WorkflowConfig`): `enabled` (default `true`), `commit_floor` (30),
`commit_budget` (50), `velocity_window_days` (90), `min_age_days` (**default
`max(freshness_days, 30)` — must be ≥ `freshness_days` so abandonment is stricter
than `stale`, not earlier**), `max_age_days` (365), `subject_paths` (default:
derived exclude-docs pathspec). Gated by `workflow.enabled AND
workflow.abandonment.enabled`.

**Finding:** `IndexHealthFinding(type="abandonment_candidate", path, detail="subject_churn=<n> (floor <f>); age=<a>d > X=<x>d at <v>/day", severity="advisory", recommended_skill="doc-retirer", status=<doc.status>)`,
plus `counts["abandonment_candidates"]`. Advisory; not emitted by `check`.

### Precedence (no signal pile-up)

A doc with a dead or `implemented` status is already a `lifecycle_candidate`; the
abandonment metric's status filter excludes those, so `lifecycle_candidate` and
`abandonment_candidate` never co-fire on one doc. `stale` (calendar) may co-occur
with `abandonment_candidate` (velocity) — distinct remediation; doc-retirer
triage consults both.

### doc-retirer abandonment-triage (folds Part B; no new skill)

Add an abandonment-triage outcome set to `skills/doc-retirer/SKILL.md`. Trigger:
`abandonment_candidate` findings (source of truth — never hand-listed). Per
candidate, read-only evidence (doc body, `git log -- <path>`, the subject churn,
relevant code/specs), then one of:

- **still-active** → refresh `last_verified` to today in **both** the YAML
  frontmatter and the Agent Index bullet (same date in both → no `field_conflict`);
  no status change.
- **implemented / superseded** → the existing promote-then-retire profile.
- **abandoned** → set `abandoned` + tombstone (existing dead-doc closure).
- **uncertain** → `intent-map.md` needs-owner-decision via `context-curator`;
  doc untouched.

Human-gated, isolated worktree (already doc-retirer's model). Update
`test_skills_present.py` substantive assertions for the new outcome.

### Engine buildability (from red-team)

- Add `kind: str | None` to `_DocHealth`; in `_doc_health` resolve
  `kind = _first_key("kind", block, metadata, inferred)` and pass it.
- Add `AbandonmentConfig` to `config.py` (Pydantic silently drops unmodeled
  sub-tables, so this is required) + a round-trip `test_config.py` test.
- Add `"abandonment_candidates": 0` to `_empty_counts` and the `_count_type` line.
- `doc_anchor` = declared `last_verified` if present, else `git_mtime(doc)`
  (`_DocHealth.last_verified` already encodes this fallback; the per-candidate
  `git_mtime` call covers the no-declared-date path; specs/plans only).

## Error handling

- No git / no doc history / **shallow clone** (`git rev-parse
  --is-shallow-repository` → `true`) → not a candidate (degrade, don't false-flag).
- `subject_velocity == 0` → `X_days = max_age_days`.
- Renames reset `git_mtime`/history under the path; the `last_verified`-date
  anchor mitigates (declared dates survive a move) — documented limitation.
- Declared `last_verified` in the future → `age_days ≤ 0` → not a candidate
  (author asserted freshness; accepted).

## Testing

- `abandonment.py` unit over synthetic git counts: candidate iff both conditions;
  clamp; zero-velocity → max X; young-repo velocity divisor; shallow → skip;
  `--no-merges` respected; status filter (implemented/dead excluded); kind filter.
- `index_health` integration: build a tiny git repo, commit code after a spec's
  `last_verified`, assert `abandonment_candidate` + `counts`; assert
  process/architecture/research and implemented/retired docs are **not** flagged.
- `config.py`: `[workflow.abandonment]` round-trips into `AbandonmentConfig`.
- `doc-retirer` triage: skill-present substantive assertions; the "still-active →
  refresh both sources" path writes the same date to both (no field_conflict).

## Adversarial Review

- **Subject scope is still coarse** — a spec about feature X can be flagged by
  unrelated feature Y churn in the same subject tree. Mitigation: far better than
  global; `subject_paths` is config-narrowable; advisory + human-gated triage;
  "refresh `last_verified`" is a first-class outcome. (A per-doc subject mapping
  is future work, not v1.)
- **Renames / bulk moves** reset path history. Mitigation: anchor on declared
  `last_verified` date (survives moves); documented.
- **Shallow clones** undercount silently. Mitigation: detect and skip (not a
  candidate) rather than false-flag.
- **min_age vs freshness inversion** (the original bug). Mitigation: default
  `min_age_days ≥ freshness_days`, validated.
- **Signal proliferation.** Mitigation: status filter excludes lifecycle docs so
  abandonment and lifecycle_candidate never co-fire; doc-retirer owns both.
- **Per-doc git cost.** Mitigation: specs/plans only; velocity computed once;
  degrade-skip without git.
- **Folding into doc-retirer vs a new skill.** Keeps single write authority for
  "what do we keep"; no skill proliferation; the triage is read-only evidence +
  the existing retire/abandon machinery.

## Resolution

Implemented 2026-06-26. `src/docgraph/abandonment.py` (subject-scoped metric +
git wrappers); `AbandonmentConfig` in `config.py`; `_DocHealth.kind`; advisory
`abandonment_candidate` emitted by `index_health` (gated by `workflow.enabled AND
abandonment.enabled AND not is_shallow`, status/kind filtered, velocity computed
once); triage folded into `doc-retirer`. `doc_anchor` ships as
declared-`last_verified`-else-`git_mtime` (see § Subject-scoped metric). Tests:
`tests/test_abandonment.py` + additions to `test_index_health.py`,
`test_config.py`, `test_skills_present.py`.
