---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: plan
Level: C1
---

# Abandonment Detection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Flag a live spec/plan as `abandonment_candidate` when the subject area it documents has churned substantially (velocity-aware) since the doc's `last_verified`, surfaced as an advisory `index_health` finding, with triage folded into `doc-retirer`.

**Architecture:** A pure compute (`src/docgraph/abandonment.py`) takes git-derived counts + config and returns a metric; thin git wrappers feed it; `build_index_health` computes subject velocity once, runs the per-doc metric for `kind ∈ {spec,plan}` whose status is not already a lifecycle candidate, and emits the finding. Triage is a new `doc-retirer` outcome — no new skill.

**Tech Stack:** Python 3, pydantic, git subprocess, pytest, ruff.

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** implementing abandonment detection.
- **Search terms:** abandonment, subject churn, velocity, abandonment.py, doc-retirer triage.

Implements [the spec](../specs/2026-06-26-abandonment-detection-design.md).

## Global Constraints

- **Subject-scoped**, not global: count non-merge commits touching the subject pathspec (repo minus docs roots) since the doc's `last_verified`.
- `min_age_days` effective value = `max(config.min_age_days, freshness_days)` — abandonment is never looser than `stale`.
- Flag only `kind ∈ {spec, plan}` AND status **not** in `_LIFECYCLE_CANDIDATE_STATUSES` (so implemented/dead docs are excluded; no co-fire with `lifecycle_candidate`).
- Finding is `severity="advisory"`; lives in `index_health` only (NOT `docgraph check`, which stays git-free).
- Degrade safe: no git / no doc history / shallow clone → not a candidate.
- `Node.field_conflicts`/abandonment are in-memory only; no DB schema change.
- New test imports at file top (ruff E402). Commit trailer:
  `Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>` / `Claude-Session: https://session.example.invalid/redacted`.

## File Structure

- Modify `src/docgraph/config.py` — `AbandonmentConfig` + `WorkflowConfig.abandonment`.
- Modify `src/docgraph/index_health.py` — `_DocHealth.kind`; compute velocity once; per-doc emission; `_empty_counts`/counts.
- Create `src/docgraph/abandonment.py` — git wrappers + pure `compute_abandonment`.
- Modify `skills/doc-retirer/SKILL.md` — abandonment-triage outcome.
- Tests: `tests/test_config.py`, `tests/test_index_health.py`, new `tests/test_abandonment.py`, `tests/test_skills_present.py`.

---

### Task 1: `AbandonmentConfig` in config

**Files:**
- Modify: `src/docgraph/config.py` (`WorkflowConfig`, ~line 84-89)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `config.workflow.abandonment` → `AbandonmentConfig(enabled: bool, commit_floor: int, commit_budget: int, velocity_window_days: int, min_age_days: int, max_age_days: int, subject_paths: list[str])`.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_config.py`:

```python
def test_workflow_abandonment_config_parses(tmp_path):
    from docgraph.config import load_config

    (tmp_path / "docgraph.toml").write_text(
        "[workflow.abandonment]\nenabled = true\ncommit_floor = 40\nmax_age_days = 200\n"
    )
    cfg = load_config(tmp_path)
    assert cfg.workflow.abandonment.enabled is True
    assert cfg.workflow.abandonment.commit_floor == 40
    assert cfg.workflow.abandonment.max_age_days == 200
    assert cfg.workflow.abandonment.commit_budget == 50  # default preserved
```

- [ ] **Step 2: Run — verify it fails**

Run: `uv run pytest tests/test_config.py::test_workflow_abandonment_config_parses -v`
Expected: FAIL — `AttributeError: 'WorkflowConfig' object has no attribute 'abandonment'` (Pydantic silently drops the unmodeled sub-table).

- [ ] **Step 3: Add the model**

In `src/docgraph/config.py`, before `class WorkflowConfig`:

```python
class AbandonmentConfig(BaseModel):
    enabled: bool = True
    commit_floor: int = 30
    commit_budget: int = 50
    velocity_window_days: int = 90
    min_age_days: int = 30
    max_age_days: int = 365
    subject_paths: list[str] = Field(default_factory=list)
```

Add to `WorkflowConfig`:

```python
    abandonment: AbandonmentConfig = Field(default_factory=AbandonmentConfig)
```

- [ ] **Step 4: Run — verify pass + lint**

Run: `uv run pytest tests/test_config.py -v`
Expected: PASS.
Run: `uv run ruff check src/docgraph/config.py tests/test_config.py`
Expected: clean.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/config.py tests/test_config.py
git commit -m "feat(config): AbandonmentConfig under [workflow.abandonment]

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 2: `_DocHealth.kind`

**Files:**
- Modify: `src/docgraph/index_health.py` (`_DocHealth` ~line 132-139; `_doc_health` ~line 396-418)
- Test: `tests/test_index_health.py`

**Interfaces:**
- Produces: `_DocHealth.kind: str | None`, resolved from block/frontmatter/inferred.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_index_health.py`:

```python
def test_doc_health_resolves_kind(tmp_path):
    from docgraph.config import Config
    from docgraph.index_health import _doc_health  # type: ignore[attr-defined]
    from docgraph.parse import parse_markdown

    parsed = parse_markdown("---\nKind: spec\nStatus: draft\n---\n# A\n")
    dh = _doc_health("docs/specs/a.md", parsed, tmp_path, Config(roots=["docs"]))
    assert dh.kind == "spec"
```

- [ ] **Step 2: Run — verify it fails**

Run: `uv run pytest tests/test_index_health.py::test_doc_health_resolves_kind -v`
Expected: FAIL — `_DocHealth` has no attribute `kind`.

- [ ] **Step 3: Implement**

In `_DocHealth` (frozen dataclass) add after `path`:

```python
    kind: str | None = None
```

In `_doc_health`, after the `block`/`metadata`/`inferred` are set, compute and pass it:

```python
    kind = _first_key("kind", block, metadata, inferred)
```

and add `kind=kind,` to the `_DocHealth(...)` constructor.

- [ ] **Step 4: Run — verify pass**

Run: `uv run pytest tests/test_index_health.py::test_doc_health_resolves_kind -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/index_health.py tests/test_index_health.py
git commit -m "feat(index_health): resolve kind on _DocHealth

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 3: `abandonment.py` — git wrappers + pure compute

**Files:**
- Create: `src/docgraph/abandonment.py`
- Test: `tests/test_abandonment.py`

**Interfaces:**
- Consumes: `AbandonmentConfig` (Task 1); `infer.git_mtime`.
- Produces:
  - `AbandonmentMetric(candidate: bool, subject_churn: int, x_days: int, age_days: int, velocity: float)` (dataclass).
  - `compute_abandonment(*, doc_anchor: date, age_days: int, subject_churn: int, subject_velocity: float, cfg: AbandonmentConfig, freshness_days: int) -> AbandonmentMetric` (pure).
  - thin git wrappers: `is_shallow(repo_root) -> bool`, `repo_age_days(repo_root, today) -> int | None`, `subject_commits_since(repo_root, since, subject_pathspec) -> int`, `subject_pathspec(roots) -> list[str]`.

- [ ] **Step 1: Write the failing unit tests (pure compute)**

Create `tests/test_abandonment.py`:

```python
from __future__ import annotations

from datetime import date

from docgraph.abandonment import AbandonmentMetric, compute_abandonment, subject_pathspec
from docgraph.config import AbandonmentConfig


def _m(**kw):
    base = dict(
        doc_anchor=date(2026, 1, 1),
        age_days=400,
        subject_churn=100,
        subject_velocity=10.0,
        cfg=AbandonmentConfig(),
        freshness_days=30,
    )
    base.update(kw)
    return compute_abandonment(**base)


def test_candidate_when_both_conditions_hold():
    m = _m()
    assert isinstance(m, AbandonmentMetric)
    assert m.candidate is True
    assert m.x_days == 14 or m.x_days >= 30  # clamped; see floor test below


def test_not_candidate_when_churn_below_floor():
    assert _m(subject_churn=5).candidate is False


def test_not_candidate_when_age_below_x():
    # high velocity -> small X, but age tiny
    assert _m(age_days=5, subject_velocity=10.0).candidate is False


def test_min_age_never_below_freshness():
    # velocity huge -> commit_budget/velocity ~0 -> clamps up to max(min_age, freshness)
    m = _m(subject_velocity=1000.0, freshness_days=30, age_days=20)
    assert m.x_days >= 30
    assert m.candidate is False  # age 20 < x 30


def test_zero_velocity_clamps_to_max():
    m = _m(subject_velocity=0.0)
    assert m.x_days == AbandonmentConfig().max_age_days


def test_subject_pathspec_excludes_docs_roots():
    spec = subject_pathspec(["docs"])
    assert ":(exclude)docs" in " ".join(spec)
```

- [ ] **Step 2: Run — verify it fails**

Run: `uv run pytest tests/test_abandonment.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'docgraph.abandonment'`.

- [ ] **Step 3: Implement `abandonment.py`**

Create `src/docgraph/abandonment.py`:

```python
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from docgraph.config import AbandonmentConfig

_EPSILON = 1e-9


@dataclass(frozen=True)
class AbandonmentMetric:
    candidate: bool
    subject_churn: int
    x_days: int
    age_days: int
    velocity: float


def compute_abandonment(
    *,
    doc_anchor: date,
    age_days: int,
    subject_churn: int,
    subject_velocity: float,
    cfg: AbandonmentConfig,
    freshness_days: int,
) -> AbandonmentMetric:
    effective_min = max(cfg.min_age_days, freshness_days)
    raw_x = cfg.commit_budget / max(subject_velocity, _EPSILON)
    x_days = int(min(max(raw_x, effective_min), cfg.max_age_days))
    candidate = subject_churn > cfg.commit_floor and age_days > x_days
    return AbandonmentMetric(
        candidate=candidate,
        subject_churn=subject_churn,
        x_days=x_days,
        age_days=age_days,
        velocity=subject_velocity,
    )


def subject_pathspec(roots: list[str]) -> list[str]:
    # "everything except the docs roots" — what the docs describe.
    docs_roots = [r.strip("/").split("/")[0] for r in roots if r not in (".", "")]
    excludes = [f":(exclude){d}" for d in dict.fromkeys(docs_roots)]
    return [".", *excludes]


def is_shallow(repo_root: Path) -> bool:
    out = _git(repo_root, ["rev-parse", "--is-shallow-repository"])
    return out.strip() == "true"


def repo_age_days(repo_root: Path, today: date) -> int | None:
    out = _git(repo_root, ["log", "--reverse", "--format=%cs", "--max-count=1"])
    # %cs of the *first* commit needs --reverse over full log; fall back below
    first = _git(repo_root, ["log", "--max-parents=0", "--format=%cs"]).strip().splitlines()
    if not first:
        return None
    try:
        return (today - date.fromisoformat(first[-1])).days
    except ValueError:
        return None


def subject_commits_since(repo_root: Path, since: date, pathspec: list[str]) -> int:
    out = _git(
        repo_root,
        ["rev-list", "--count", "--no-merges", f"--since={since.isoformat()}", "HEAD", "--", *pathspec],
    )
    try:
        return int(out.strip() or "0")
    except ValueError:
        return 0


def _git(repo_root: Path, args: list[str]) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout if result.returncode == 0 else ""
```

(Drop the unused `out`/first line in `repo_age_days` if ruff flags it — keep only the `--max-parents=0` query.)

- [ ] **Step 4: Run — verify pass + lint**

Run: `uv run pytest tests/test_abandonment.py -v`
Expected: PASS.
Run: `uv run ruff check src/docgraph/abandonment.py tests/test_abandonment.py`
Expected: clean (remove any unused variable ruff flags).

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/abandonment.py tests/test_abandonment.py
git commit -m "feat(abandonment): subject-scoped metric + git wrappers

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 4: Wire abandonment into `index_health`

**Files:**
- Modify: `src/docgraph/index_health.py` (`build_index_health` per-doc loop ~228-278; `_empty_counts` ~313-326; counts block ~295-302)
- Test: `tests/test_index_health.py`

**Interfaces:**
- Consumes: `compute_abandonment`, `subject_pathspec`, `subject_commits_since`, `is_shallow`, `repo_age_days` (Task 3); `git_mtime` (already imported); `_DocHealth.kind` (Task 2); `_LIFECYCLE_CANDIDATE_STATUSES`, `_DEAD_STATUSES`.
- Produces: advisory `abandonment_candidate` `IndexHealthFinding` + `counts["abandonment_candidates"]`.

- [ ] **Step 1: Write the failing integration test**

Add to `tests/test_index_health.py` (uses `make_git_repo` + commit helpers; `_finding_paths`/`_findings_of_type` already exist):

```python
def test_abandonment_candidate_for_churned_old_spec(tmp_path):
    import subprocess
    from docgraph.config import Config
    from docgraph.index_health import build_index_health

    repo = _repo(tmp_path, {
        "docs/specs/old.md": "---\nKind: spec\nStatus: active\nLast verified: 2024-01-01\n---\n# Old\n",
        "src/seed.py": "x = 1\n",
    })
    # churn the subject area well past the floor, after the spec's last_verified
    for i in range(35):
        (repo / "src" / f"f{i}.py").write_text("y = 1\n")
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-q", "-m", f"code {i}"], cwd=repo, check=True, capture_output=True)

    report = build_index_health(repo, Config(roots=["docs"]), tmp_path / "index.db")
    assert "docs/specs/old.md" in _finding_paths("abandonment_candidate", report.findings)
    assert report.counts["abandonment_candidates"] == 1


def test_implemented_doc_not_abandonment_candidate(tmp_path):
    import subprocess
    from docgraph.config import Config
    from docgraph.index_health import build_index_health

    repo = _repo(tmp_path, {
        "docs/specs/done.md": "---\nKind: spec\nStatus: implemented\nLast verified: 2024-01-01\n---\n# Done\n",
        "src/seed.py": "x = 1\n",
    })
    for i in range(35):
        (repo / "src" / f"f{i}.py").write_text("y = 1\n")
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-q", "-m", f"c{i}"], cwd=repo, check=True, capture_output=True)
    report = build_index_health(repo, Config(roots=["docs"]), tmp_path / "index.db")
    assert "docs/specs/done.md" not in _finding_paths("abandonment_candidate", report.findings)
```

- [ ] **Step 2: Run — verify it fails**

Run: `uv run pytest tests/test_index_health.py -k abandonment -v`
Expected: FAIL — no `abandonment_candidate` findings emitted yet.

- [ ] **Step 3: Implement**

In `index_health.py` imports add:

```python
from docgraph.abandonment import (
    compute_abandonment,
    is_shallow,
    repo_age_days,
    subject_commits_since,
    subject_pathspec,
)
```

In `build_index_health`, BEFORE the `for path, doc in docs.items():` loop, compute velocity once (guarded):

```python
    ab_cfg = config.workflow.abandonment
    ab_enabled = config.workflow.enabled and ab_cfg.enabled and not is_shallow(repo_root)
    ab_velocity = 0.0
    ab_pathspec = subject_pathspec(config.roots)
    if ab_enabled:
        today = date.today()
        window_start = today - timedelta(days=ab_cfg.velocity_window_days)
        age = repo_age_days(repo_root, today)
        window_commits = subject_commits_since(repo_root, window_start, ab_pathspec)
        divisor = min(ab_cfg.velocity_window_days, age) if age and age > 0 else ab_cfg.velocity_window_days
        ab_velocity = window_commits / max(divisor, 1)
```

Inside the loop, after the `field_conflict` emission block, add:

```python
        if (
            ab_enabled
            and doc.kind in ("spec", "plan")
            and doc.status is not None
            and doc.status not in _LIFECYCLE_CANDIDATE_STATUSES
        ):
            anchor = doc.last_verified
            mtime = git_mtime(repo_root, path)
            if mtime is not None and (anchor is None or mtime > anchor):
                anchor = mtime
            if anchor is not None:
                churn = subject_commits_since(repo_root, anchor, ab_pathspec)
                metric = compute_abandonment(
                    doc_anchor=anchor,
                    age_days=(date.today() - anchor).days,
                    subject_churn=churn,
                    subject_velocity=ab_velocity,
                    cfg=ab_cfg,
                    freshness_days=config.freshness_days,
                )
                if metric.candidate:
                    findings.append(
                        IndexHealthFinding(
                            type="abandonment_candidate",
                            path=path,
                            detail=(
                                f"subject_churn={metric.subject_churn} (floor {ab_cfg.commit_floor}); "
                                f"age={metric.age_days}d > X={metric.x_days}d at {metric.velocity:.2f}/day"
                            ),
                            severity="advisory",
                            recommended_skill="doc-retirer",
                            status=doc.status,
                        )
                    )
```

Add to `_empty_counts`: `"abandonment_candidates": 0,`. Add to the counts block:

```python
    counts["abandonment_candidates"] = _count_type(findings, "abandonment_candidate")
```

(`date`/`timedelta` are already imported in index_health.py.)

- [ ] **Step 4: Run — full file + lint**

Run: `uv run pytest tests/test_index_health.py -v`
Expected: PASS (new tests green; existing tests unaffected — the abandonment block only ADDS findings for live non-lifecycle specs/plans, and existing fixtures don't trigger 35-commit churn).
Run: `uv run ruff check src/docgraph/index_health.py tests/test_index_health.py`
Expected: clean.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/index_health.py tests/test_index_health.py
git commit -m "feat(index_health): emit advisory abandonment_candidate

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 5: doc-retirer abandonment-triage outcome

**Files:**
- Modify: `skills/doc-retirer/SKILL.md`
- Test: `tests/test_skills_present.py`

**Interfaces:**
- Consumes: the `abandonment_candidate` finding + `recommended_skill="doc-retirer"`.

- [ ] **Step 1: Write the failing substantive test**

Add to `test_skills_present_and_substantive()` in `tests/test_skills_present.py` (after the existing `dr = ...` block):

```python
    assert "abandonment_candidate" in dr
    assert "refresh" in dr and "last_verified" in dr  # still-active outcome
    assert "needs-owner-decision" in dr  # uncertain routing
```

- [ ] **Step 2: Run — verify it fails**

Run: `uv run pytest tests/test_skills_present.py -v`
Expected: FAIL — `abandonment_candidate` not in doc-retirer SKILL.md.

- [ ] **Step 3: Add the triage section to `skills/doc-retirer/SKILL.md`**

Add a new section (after the existing Policy Profiles):

```markdown
## Abandonment triage (kind=abandonment_candidate)

Triggered by `abandonment_candidate` findings from `index_health` (the subject
area moved on while a live spec/plan sat unverified). Findings are the source of
truth — never hand-list. For each candidate, gather read-only evidence (the doc,
`git log -- <path>`, the subject churn, the relevant code/specs), then choose one
outcome, behind the standard isolated-worktree + clean-tree preconditions:

- **still-active** — the doc is still correct: refresh `last_verified` to today in
  BOTH the YAML frontmatter AND the Agent Index bullet (same date in both, so no
  `field_conflict` is created). No status change.
- **implemented / superseded** — route to the existing promote-then-retire profile.
- **abandoned** — set status `abandoned` and write a tombstone (existing dead-doc
  closure).
- **uncertain** — record a needs-owner-decision entry in `docs/context/intent-map.md`
  via `context-curator`; leave the doc untouched.

Deletion and tombstones remain this skill's existing machinery; only the triage
decision is new.
```

- [ ] **Step 4: Run — verify pass + packaging**

Run: `uv run pytest tests/test_skills_present.py -v`
Expected: PASS.
Run: `make plugin-check`
Expected: exit 0 (report DONE_WITH_CONCERNS only if an unrelated external validator fails).

- [ ] **Step 5: Commit**

```bash
git add skills/doc-retirer/SKILL.md tests/test_skills_present.py
git commit -m "feat(doc-retirer): abandonment-triage outcome

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

## Self-Review

- **Spec coverage:** subject-scoped metric (T3 `subject_commits_since` + `subject_pathspec`) ✓; velocity once + young-repo divisor (T4) ✓; `min_age ≥ freshness` (T3 `compute_abandonment`) ✓; `--no-merges` (T3) ✓; dead/implemented excluded (T4 status filter) ✓; kind scope (T2 + T4) ✓; advisory finding + count, index_health-only (T4) ✓; config (T1) ✓; shallow/no-git degrade (T4 `ab_enabled`) ✓; doc-anchor = max(declared, git_mtime) (T4) ✓; triage folded into doc-retirer (T5) ✓.
- **Placeholder scan:** all steps have concrete code + expected output.
- **Type consistency:** `compute_abandonment(*, doc_anchor, age_days, subject_churn, subject_velocity, cfg, freshness_days) -> AbandonmentMetric` used identically in T3 tests + T4 wiring; `subject_pathspec(roots) -> list[str]`, `subject_commits_since(repo_root, since, pathspec) -> int` consistent T3↔T4.
