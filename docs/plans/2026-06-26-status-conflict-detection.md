---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: plan
Level: C1
---

# Status / Field Conflict Detection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Detect frontmatter-vs-Agent-Index field conflicts deterministically, make lifecycle detection conflict-aware so a stale Agent Index status can no longer hide an implemented doc, and add a `status-reconciler` skill to resolve conflicts safely.

**Architecture:** One pure detector (`detect_field_conflicts`) is called from both the indexer (`_node_from`, populating `Node.field_conflicts` in memory) and `index_health` (`_doc_health`, which never builds a `Node`). Conflicts surface as advisory `field_conflict` findings in `docgraph check` and `index_health`. The real fix is conflict-aware lifecycle-candidate detection. An LLM `status-reconciler` skill proposes resolutions behind a human gate.

**Tech Stack:** Python 3, pydantic models, pytest, the docgraph CLI/MCP, docgraph skills (markdown).

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** implementing the status/field conflict detection feature.
- **Search terms:** status conflict plan, field_conflict, conflict-aware lifecycle, status-reconciler, detect_field_conflicts.

Implements [the design spec](../specs/2026-06-26-status-conflict-detection-design.md).

## Global Constraints

- The engine stays deterministic: **no LLM/ML call in `indexer.py`/`index_health.py`/`checks.py`**. All LLM work lives in the skill layer.
- Detection compares **normalized raw declared strings**, never coerced enums.
- `field_conflict` severity is **`"advisory"`** — never `"error"` (must not block `--strict`; `summarize_issues` blocks strict only on `"error"`).
- Detected fields are exactly **`status`, `kind`, `level`, `last_verified`**. Do **not** detect `owner`/`search_terms`.
- A `status` conflict is **suppressed** when either declared status is a dead status (`retired`/`superseded`/`abandoned`).
- `Node.field_conflicts` is **in-memory only**. Do **not** add a SQLite column or change `db_baseline` / the `docs` FTS schema.
- A doc is a lifecycle candidate when the **resolved status OR any declared status** is in `{implemented, retired, superseded, abandoned}`.
- Skill/plan/spec docs live under `docs/skills`-equivalent canonical folders: skills in `skills/<name>/SKILL.md`; never `docs/superpowers/`.
- Commit messages end with the repo trailer:
  `Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>` and the `Claude-Session:` line.

## File Structure

- Create `src/docgraph/conflicts.py` — the pure `detect_field_conflicts` detector + normalization helpers + `CONFLICT_FIELDS`.
- Modify `src/docgraph/model.py` — add `FieldConflict` model and `Node.field_conflicts`.
- Modify `src/docgraph/indexer.py` — call the detector in `_node_from`; set `field_conflicts`; append `conflict:` parse_warnings.
- Modify `src/docgraph/checks.py` — emit advisory `field_conflict` issues from `Node.field_conflicts`.
- Modify `src/docgraph/index_health.py` — add `field_conflicts` to `_DocHealth`; call detector in `_doc_health`; emit `field_conflict` finding + count; add `recommended_skill` to `IndexHealthFinding`; make lifecycle detection conflict-aware.
- Create `tests/test_conflicts.py` — detector unit matrix.
- Modify `tests/test_checks.py`, `tests/test_index_health.py` — integration + the lifecycle regression.
- Create `skills/status-reconciler/SKILL.md` — the reconciliation skill.
- Modify `tests/test_skills_present.py` — assert the new skill is packaged.
- Modify `docs/architecture/docgraph-engine.md` and the spec's Resolution section.

---

### Task 1: `FieldConflict` model + `Node.field_conflicts`

**Files:**
- Modify: `src/docgraph/model.py`
- Test: `tests/test_conflicts.py` (created here)

**Interfaces:**
- Produces: `FieldConflict(field: str, agent_index: str, frontmatter: str)` (pydantic `BaseModel`); `Node.field_conflicts: list[FieldConflict]` (default empty).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_conflicts.py
from __future__ import annotations

from docgraph.model import FieldConflict, Node


def test_field_conflict_model_fields():
    c = FieldConflict(field="status", agent_index="draft", frontmatter="implemented")
    assert (c.field, c.agent_index, c.frontmatter) == ("status", "draft", "implemented")


def test_node_field_conflicts_defaults_empty_and_serializes():
    node = Node(path="docs/a.md")
    assert node.field_conflicts == []
    node2 = Node(path="docs/a.md", field_conflicts=[c_status()])
    dumped = node2.model_dump(mode="json")
    assert dumped["field_conflicts"][0]["field"] == "status"


def c_status() -> FieldConflict:
    return FieldConflict(field="status", agent_index="draft", frontmatter="implemented")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_conflicts.py -v`
Expected: FAIL with `ImportError: cannot import name 'FieldConflict'`.

- [ ] **Step 3: Add the model and the Node field**

In `src/docgraph/model.py`, add after the `Provenance` enum (before `class Node`):

```python
class FieldConflict(BaseModel):
    field: str
    agent_index: str
    frontmatter: str
```

In `class Node`, add this field after `parse_warnings`:

```python
    field_conflicts: list[FieldConflict] = Field(default_factory=list)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_conflicts.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/model.py tests/test_conflicts.py
git commit -m "feat(model): add FieldConflict + Node.field_conflicts

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 2: `detect_field_conflicts` shared detector

**Files:**
- Create: `src/docgraph/conflicts.py`
- Test: `tests/test_conflicts.py`

**Interfaces:**
- Consumes: `FieldConflict` (Task 1); `AgentAttrs` from `docgraph.type_defs` (a `Mapping[str, str]`-like dict).
- Produces: `detect_field_conflicts(block: AgentAttrs | None, metadata: AgentAttrs | None) -> list[FieldConflict]`; `CONFLICT_FIELDS: tuple[str, ...]`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_conflicts.py`:

```python
from docgraph.conflicts import CONFLICT_FIELDS, detect_field_conflicts


def _fields(conflicts):
    return {c.field for c in conflicts}


def test_status_conflict_detected_case_insensitive():
    # stale capitalized Agent Index vs frontmatter — must still conflict
    assert _fields(detect_field_conflicts({"status": "Draft"}, {"status": "implemented"})) == {"status"}


def test_status_same_value_differing_case_is_not_a_conflict():
    assert detect_field_conflicts({"status": "Draft"}, {"status": "draft"}) == []


def test_no_conflict_when_field_declared_on_one_side_only():
    assert detect_field_conflicts({"status": "draft"}, {}) == []
    assert detect_field_conflicts({}, {"status": "draft"}) == []


def test_none_inputs_yield_no_conflicts():
    assert detect_field_conflicts(None, {"status": "draft"}) == []
    assert detect_field_conflicts({"status": "draft"}, None) == []


def test_dead_status_pair_is_suppressed():
    # retirement writer leaves frontmatter stale on purpose
    assert detect_field_conflicts({"status": "retired"}, {"status": "implemented"}) == []
    assert detect_field_conflicts({"status": "implemented"}, {"status": "superseded"}) == []


def test_both_unparseable_but_different_still_flagged():
    assert _fields(detect_field_conflicts({"status": "wip"}, {"status": "in-progress"})) == {"status"}


def test_level_range_equals_comma_form_no_conflict():
    assert detect_field_conflicts({"level": "C1-C2"}, {"level": "C1, C2"}) == []


def test_level_inverted_range_no_conflict():
    assert detect_field_conflicts({"level": "C2-C1"}, {"level": "C1-C2"}) == []


def test_level_different_sets_conflict():
    assert _fields(detect_field_conflicts({"level": "C1"}, {"level": "C1-C2"})) == {"level"}


def test_kind_conflict():
    assert _fields(detect_field_conflicts({"kind": "spec"}, {"kind": "plan"})) == {"kind"}


def test_last_verified_same_date_no_conflict():
    assert detect_field_conflicts({"last_verified": "2026-06-26"}, {"last_verified": "2026-06-26"}) == []


def test_last_verified_date_vs_datetime_conflicts():
    out = detect_field_conflicts(
        {"last_verified": "2026-06-26"}, {"last_verified": "2027-01-01T00:00:00"}
    )
    assert _fields(out) == {"last_verified"}


def test_owner_and_search_terms_are_not_detected():
    out = detect_field_conflicts(
        {"owner": "alice", "search_terms": "a, b"},
        {"owner": "bob", "search_terms": "x, y"},
    )
    assert out == []
    assert "owner" not in CONFLICT_FIELDS and "search_terms" not in CONFLICT_FIELDS


def test_multiple_conflicts_returned_in_field_order():
    out = detect_field_conflicts(
        {"status": "draft", "kind": "spec"}, {"status": "implemented", "kind": "plan"}
    )
    assert [c.field for c in out] == ["status", "kind"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_conflicts.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'docgraph.conflicts'`.

- [ ] **Step 3: Write the detector**

Create `src/docgraph/conflicts.py`:

```python
from __future__ import annotations

import re
from datetime import date

from docgraph.model import FieldConflict
from docgraph.type_defs import AgentAttrs

CONFLICT_FIELDS: tuple[str, ...] = ("status", "kind", "level", "last_verified")
_DEAD_STATUS_VALUES = {"retired", "superseded", "abandoned"}
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def _norm_scalar(raw: str) -> str:
    return raw.strip().strip("\"'").casefold()


def _level_set(raw: str) -> frozenset[str]:
    return frozenset(token.upper() for token in _TOKEN_RE.findall(raw))


def _status_is_dead(raw: str) -> bool:
    return any(token.lower() in _DEAD_STATUS_VALUES for token in _TOKEN_RE.findall(raw))


def _try_date(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _values_conflict(field: str, agent_index: str, frontmatter: str) -> bool:
    if field == "level":
        return _level_set(agent_index) != _level_set(frontmatter)
    if field == "last_verified":
        if _norm_scalar(agent_index) == _norm_scalar(frontmatter):
            return False
        a, b = _try_date(agent_index), _try_date(frontmatter)
        if a is not None and b is not None:
            return a != b
        return True
    return _norm_scalar(agent_index) != _norm_scalar(frontmatter)


def detect_field_conflicts(
    block: AgentAttrs | None, metadata: AgentAttrs | None
) -> list[FieldConflict]:
    if not block or not metadata:
        return []
    conflicts: list[FieldConflict] = []
    for field in CONFLICT_FIELDS:
        if field not in block or field not in metadata:
            continue
        raw_a, raw_b = block.get(field), metadata.get(field)
        if raw_a is None or raw_b is None:
            continue
        agent_index, frontmatter = str(raw_a), str(raw_b)
        if field == "status" and (_status_is_dead(agent_index) or _status_is_dead(frontmatter)):
            continue
        if _values_conflict(field, agent_index, frontmatter):
            conflicts.append(
                FieldConflict(field=field, agent_index=agent_index, frontmatter=frontmatter)
            )
    return conflicts
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_conflicts.py -v`
Expected: PASS (all detector tests green).

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/conflicts.py tests/test_conflicts.py
git commit -m "feat(conflicts): pure detect_field_conflicts detector

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 3: Wire detector into the indexer

**Files:**
- Modify: `src/docgraph/indexer.py` (`_node_from`, ~lines 76-147)
- Test: `tests/test_conflicts.py`

**Interfaces:**
- Consumes: `detect_field_conflicts` (Task 2); existing `_node_from` locals `block`, `metadata`, `warnings`.
- Produces: built `Node` objects carry `field_conflicts` + `conflict:`-prefixed `parse_warnings`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_conflicts.py`:

```python
from pathlib import Path

from docgraph.config import Config
from docgraph.indexer import build_index
from tests.conftest import make_git_repo

_CONFLICT_DOC = (
    "---\nStatus: implemented\n---\n\n"
    "# A\n\n## Agent Index\n\n- **Status:** draft\n"
)


def test_indexer_populates_field_conflicts(tmp_path: Path):
    repo = make_git_repo(tmp_path, {"docs/a.md": _CONFLICT_DOC})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    node = idx.graph.nodes["docs/a.md"]
    assert [c.field for c in node.field_conflicts] == ["status"]
    assert any(w.startswith("conflict:status") for w in node.parse_warnings)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_conflicts.py::test_indexer_populates_field_conflicts -v`
Expected: FAIL with `AssertionError` (empty `field_conflicts`).

- [ ] **Step 3: Wire the detector into `_node_from`**

In `src/docgraph/indexer.py`, add the import near the other `docgraph` imports:

```python
from docgraph.conflicts import detect_field_conflicts
```

In `_node_from`, immediately **before** the `return Node(` statement, add:

```python
    field_conflicts = detect_field_conflicts(block, metadata)
    for conflict in field_conflicts:
        warnings.append(
            f"conflict:{conflict.field} "
            f"agent_index={conflict.agent_index} frontmatter={conflict.frontmatter}"
        )
```

Then add this line inside the `Node(` constructor (next to `parse_warnings=warnings,`):

```python
        field_conflicts=field_conflicts,
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_conflicts.py::test_indexer_populates_field_conflicts -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/indexer.py tests/test_conflicts.py
git commit -m "feat(indexer): record field_conflicts on nodes

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 4: Emit `field_conflict` issues in `check`

**Files:**
- Modify: `src/docgraph/checks.py` (`list_issues`)
- Test: `tests/test_checks.py`

**Interfaces:**
- Consumes: `Node.field_conflicts` (Task 1/3).
- Produces: `Issue("field_conflict", path, detail, None, "advisory", target=<field>, rule="convention.field_conflict")`, one per conflict.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_checks.py`:

```python
_FM = "---\nStatus: implemented\nKind: spec\n---\n"
_AI = "\n# A\n\n## Agent Index\n\n- **Status:** draft\n- **Kind:** plan\n"


def test_field_conflict_issue_emitted_advisory_with_target(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["field_conflict"])
    fields = sorted(i.target for i in issues)
    assert fields == ["kind", "status"]
    assert all(i.severity == "advisory" for i in issues)
    assert all(i.rule == "convention.field_conflict" for i in issues)


def test_field_conflict_issue_ids_unique_per_field(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["field_conflict"])
    ids = {make_issue_id(i) for i in issues}
    assert len(ids) == len(issues) == 2


def test_field_conflict_does_not_block_strict(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["field_conflict"])
    assert has_blocking(issues) is False


def test_field_conflict_surfaces_in_cli(tmp_path: Path):
    # CLI parity (spec §Testing). CliRunner pattern per tests/test_dogfood.py.
    from typer.testing import CliRunner

    from docgraph.cli import app

    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    result = CliRunner().invoke(app, ["check", "--types", "field_conflict", "--repo", str(repo)])
    assert result.exit_code == 0, result.stdout  # advisory => non-blocking
    assert "field_conflict" in result.stdout


def test_field_conflict_surfaces_in_mcp(tmp_path: Path):
    # MCP parity (spec §Testing). build_tools(...) setup per tests/test_server.py;
    # Tools.check returns {"issues": [issue_to_json(...)], ...} (server.py:301-305).
    from docgraph.server import build_tools

    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    tools = build_tools(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    result = tools.check(types=["field_conflict"])
    assert any(issue["type"] == "field_conflict" for issue in result["issues"])
```

(If `build_tools`'s exact constructor differs, mirror the instantiation in `tests/test_server.py` — the assertion on `result["issues"]` is stable.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_checks.py -k field_conflict -v`
Expected: FAIL (no `field_conflict` issues produced).

- [ ] **Step 3: Add the emission block**

In `src/docgraph/checks.py` `list_issues`, add after the `if want("orphan"):` block:

```python
    if want("field_conflict"):
        for path, node in g.nodes.items():
            for conflict in node.field_conflicts:
                out.append(
                    Issue(
                        "field_conflict",
                        path,
                        (
                            f"{conflict.field}: agent_index={conflict.agent_index!r} "
                            f"vs frontmatter={conflict.frontmatter!r}"
                        ),
                        None,
                        "advisory",
                        target=conflict.field,
                        rule="convention.field_conflict",
                    )
                )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_checks.py -k field_conflict -v`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/checks.py tests/test_checks.py
git commit -m "feat(checks): emit advisory field_conflict issues

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 5: Detector + finding in `index_health`

**Files:**
- Modify: `src/docgraph/index_health.py` (`IndexHealthFinding`, `_DocHealth`, `_doc_health`, `_empty_counts`, `build_index_health` emission loop)
- Test: `tests/test_index_health.py`

**Interfaces:**
- Consumes: `detect_field_conflicts` (Task 2).
- Produces: `IndexHealthFinding(type="field_conflict", ..., recommended_skill="status-reconciler")`; `counts["field_conflicts"]`; `_DocHealth.field_conflicts`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_index_health.py`:

```python
_CONFLICT_FM_AI = (
    "---\nStatus: implemented\n---\n\n# A\n\n## Agent Index\n\n- **Status:** draft\n"
)


def test_index_health_emits_field_conflict_with_recommended_skill(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _CONFLICT_FM_AI})
    report = build_index_health(repo, Config(roots=["docs"]), tmp_path / "index.db")
    findings = _findings_of_type("field_conflict", report.findings)
    assert {f.path for f in findings} == {"docs/a.md"}
    assert findings[0].recommended_skill == "status-reconciler"
    assert report.counts["field_conflicts"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_index_health.py::test_index_health_emits_field_conflict_with_recommended_skill -v`
Expected: FAIL — no `field_conflict` findings exist pre-implementation (AssertionError on the path-set assertion).

- [ ] **Step 3: Implement**

In `src/docgraph/index_health.py`:

(a) Add the import near the other `docgraph` imports:

```python
from docgraph.conflicts import detect_field_conflicts
```

(b) Add the `FieldConflict` import:

```python
from docgraph.model import FieldConflict
```

(c) Add `recommended_skill` to `IndexHealthFinding` (after `recommended_tool`):

```python
    recommended_skill: str | None = None
```

and in `IndexHealthFinding.to_json`, after the `recommended_tool` block:

```python
        if self.recommended_skill is not None:
            data["recommended_skill"] = self.recommended_skill
```

(d) Add to `_DocHealth` (after `stale_since`):

```python
    field_conflicts: tuple[FieldConflict, ...] = ()
```

(e) In `_doc_health`, compute conflicts and pass them:

```python
    field_conflicts = tuple(detect_field_conflicts(block, metadata))
```

and add `field_conflicts=field_conflicts,` to the `_DocHealth(` constructor.

(f) In `_empty_counts` (the dict of zeroed counts), add:

```python
        "field_conflicts": 0,
```

(g) In `build_index_health`, inside the existing `for path, doc in docs.items():` loop, add (alongside the lifecycle/stale handling):

```python
        for conflict in doc.field_conflicts:
            findings.append(
                IndexHealthFinding(
                    type="field_conflict",
                    path=path,
                    detail=(
                        f"{conflict.field}: agent_index={conflict.agent_index!r} "
                        f"vs frontmatter={conflict.frontmatter!r}"
                    ),
                    severity="advisory",
                    recommended_skill="status-reconciler",
                )
            )
```

(h) Add the count after the existing `counts[...] = _count_type(...)` lines:

```python
    counts["field_conflicts"] = _count_type(findings, "field_conflict")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_index_health.py::test_index_health_emits_field_conflict_with_recommended_skill -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/index_health.py tests/test_index_health.py
git commit -m "feat(index_health): field_conflict findings + recommended_skill

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 6: Conflict-aware lifecycle detection (the fix)

**Files:**
- Modify: `src/docgraph/index_health.py` (`build_index_health` lifecycle-candidate emission)
- Test: `tests/test_index_health.py`

**Interfaces:**
- Consumes: `_DocHealth` (`doc.status`, `doc.parsed.agent_index`, `doc.parsed.metadata`, `doc.field_conflicts`), `_coerce_status`, `_LIFECYCLE_CANDIDATE_STATUSES`.
- Produces: a `lifecycle_candidate` finding when the resolved **or any declared** status is a lifecycle status.

- [ ] **Step 1: Write the failing regression test**

Append to `tests/test_index_health.py`:

```python
def test_unreconciled_conflict_doc_is_lifecycle_candidate(tmp_path: Path):
    # frontmatter=implemented but stale Agent Index=draft (the original bug).
    # draft wins resolution, but the doc must STILL be a lifecycle candidate.
    repo = _repo(tmp_path, {"docs/a.md": _CONFLICT_FM_AI})
    report = build_index_health(repo, Config(roots=["docs"]), tmp_path / "index.db")
    candidates = _finding_paths("lifecycle_candidate", report.findings)
    assert "docs/a.md" in candidates
    lc = _findings_of_type("lifecycle_candidate", report.findings)[0]
    assert lc.status == "implemented"
    assert "conflict" in lc.detail
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_index_health.py::test_unreconciled_conflict_doc_is_lifecycle_candidate -v`
Expected: FAIL — under current logic `doc.status == "draft"` is not a candidate.

- [ ] **Step 3: Make lifecycle detection conflict-aware**

In `src/docgraph/index_health.py`, add this helper near `_coerce_status`:

```python
def _lifecycle_candidate_status(doc: _DocHealth, config: Config) -> str | None:
    block = doc.parsed.agent_index if config.convention == "agent-index" else None
    declared = []
    for source in (block, doc.parsed.metadata):
        if source is not None and "status" in source:
            coerced = _coerce_status(source.get("status"))
            if coerced is not None:
                declared.append(coerced)
    for candidate in (doc.status, *declared):
        if candidate in _LIFECYCLE_CANDIDATE_STATUSES:
            return candidate
    return None
```

Replace the existing lifecycle block in the `for path, doc in docs.items():` loop:

```python
        if doc.status in _LIFECYCLE_CANDIDATE_STATUSES:
            action_targets.add(path)
            findings.append(
                IndexHealthFinding(
                    type="lifecycle_candidate",
                    path=path,
                    detail=f"{doc.status} lifecycle candidate",
                    recommended_tool="docgraph_doc_retirer_plan",
                    requires_confirmation=True,
                    status=doc.status,
                )
            )
```

with:

```python
        candidate_status = _lifecycle_candidate_status(doc, config)
        if candidate_status is not None:
            action_targets.add(path)
            detail = f"{candidate_status} lifecycle candidate"
            if any(c.field == "status" for c in doc.field_conflicts):
                detail += " (status conflict — reconcile before acting)"
            findings.append(
                IndexHealthFinding(
                    type="lifecycle_candidate",
                    path=path,
                    detail=detail,
                    recommended_tool="docgraph_doc_retirer_plan",
                    requires_confirmation=True,
                    status=candidate_status,
                )
            )
```

- [ ] **Step 4: Run the regression test + the full index_health suite**

Run: `uv run pytest tests/test_index_health.py -v`
Expected: PASS (new regression green; no existing test regressed).

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/index_health.py tests/test_index_health.py
git commit -m "fix(index_health): conflict-aware lifecycle candidates

A stale Agent Index status no longer hides an implemented doc from the
lifecycle sweep; any declared lifecycle status makes the doc a candidate.

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 7: `status-reconciler` skill

**Files:**
- Create: `skills/status-reconciler/SKILL.md`
- Test: `tests/test_skills_present.py`

**Interfaces:**
- Consumes: `field_conflict` findings from `docgraph check` / `index_health`; `doc-retirer`, `context-curator` skills.
- Produces: a packaged skill the plugin build includes.

- [ ] **Step 1: Write the failing substantive test**

`tests/test_skills_present.py` is a single `test_skills_present_and_substantive()` with per-skill substring assertions (no `EXPECTED_SKILLS` set or loop). Add a `status-reconciler` block to that function, mirroring the existing `doc-retirer`/`doc-migrator` style:

```python
    sr = (skills / "status-reconciler" / "SKILL.md").read_text().lower()
    assert "field_conflict" in sr
    assert "resolved_value" in sr  # constrained to declared values or null
    assert "needs-owner-decision" in sr  # non-status routing
    assert "decisions.md" in sr  # originals preserved on every resolution
    assert "isolated worktree" in sr  # write-safety
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_skills_present.py::test_status_reconciler_skill_present -v`
Expected: FAIL (file absent).

- [ ] **Step 3: Author the skill**

Create `skills/status-reconciler/SKILL.md`:

```markdown
---
name: status-reconciler
description: Use to resolve docgraph field_conflict findings — a doc whose frontmatter and Agent Index disagree on status (or kind/level/last_verified). Adjudicates the authoritative status from evidence and writes it to both sources behind a human gate. Routes non-status conflicts to needs-owner-decision.
---

# status-reconciler

Use when `docgraph check` / `index_health` report `field_conflict` findings, or a
lifecycle candidate is flagged "status conflict — reconcile before acting".

## Preconditions

1. Isolated worktree for any write. `git status --porcelain` must be clean;
   refuse to modify dirty files not created by this task.
2. Read `DOCGRAPH.md`, the target doc, and its evidence.
3. Use `docgraph check` / `index_health` as the source of truth for conflicts —
   never hand-list them.

## Scope

- The LLM adjudicates **`status`** only (it has code/tests/git evidence).
- `kind` / `level` / `last_verified` conflicts are routed to
  `docs/context/intent-map.md` § Needs owner decision via `context-curator` —
  not LLM-guessed.

## Flow

1. Collect `field_conflict` findings.
2. For each status-conflicted doc, dispatch one **read-only** analyzer subagent.
   It reads the doc body, both metadata sources, linked code/tests, the doc's own
   status prose, and `git log -- <path>`, and returns
   `{path, resolved_value, rationale, evidence}` where
   **`resolved_value` is one of the two declared values, or `null`**. It returns
   `null` whenever the signals conflict or are silent.
3. Emit a proposal manifest (per doc: both declared values, proposed value,
   evidence). **Write nothing until a human approves** — the post-write
   `docgraph check` is green by construction and is NOT the correctness gate.
4. On approval, write the resolved value to BOTH the YAML frontmatter line and the
   Agent Index `- **Status:**` bullet at the parser-identified positions (assert
   exactly one match outside fenced blocks; verify it round-trips through
   `parse_markdown`). Record the resolution AND the losing value in
   `docs/context/decisions.md` for every doc. Reindex; re-check with a bounded
   loop (max 3 iterations) whose success condition is that both sources normalize
   to the same non-null value.
5. Hand retire-eligible docs to `doc-retirer` as a SEPARATE serial wave after all
   reconciliation writes settle. Do not re-run reconciliation during retirement.

## Manifest

Emit per doc: path, field, declared agent_index value, declared frontmatter value,
resolved value (or null), evidence, files changed, checker result.

## Routing

- Status conflicts → adjudicate here.
- Non-status conflicts, or `resolved_value=null` → `context-curator` adds a
  `needs-owner-decision` entry to `intent-map.md`; leave the doc untouched.
```

- [ ] **Step 4: Register the skill in the packaging guards**

So the skill is guaranteed to keep shipping, add `"skills/status-reconciler/SKILL.md"` to `REQUIRED_SKILL_FILES` in `scripts/validate_plugin_artifacts.py`, and add `status-reconciler` to `WORKFLOW_SKILLS` in `tests/test_plugin_packaging.py` (match each file's existing collection shape).

- [ ] **Step 5: Run tests + plugin packaging check**

Run: `uv run pytest tests/test_skills_present.py tests/test_plugin_packaging.py -v`
Expected: PASS.
Run: `make plugin-check`
Expected: exit 0 (plugin artifacts build + validate with the new skill). The repo's own validators use allowlists, not a closed skill set, so the new skill passes; the deeper skill quality bar is a `superpowers:writing-skills` baseline+application eval, run separately.

- [ ] **Step 6: Commit**

```bash
git add skills/status-reconciler/SKILL.md tests/test_skills_present.py scripts/validate_plugin_artifacts.py tests/test_plugin_packaging.py
git commit -m "feat(skill): add status-reconciler

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 8: Wire the trigger into existing governance skills

**Files:**
- Modify: `skills/doc-retirer/SKILL.md`, `skills/doc-migrator/SKILL.md`, `skills/superpowers-adapter/SKILL.md`
- Test: none (markdown skills); covered by `make plugin-check` + `docgraph check`.

**Interfaces:**
- Consumes: `field_conflict` finding type (Tasks 4-5), `status-reconciler` (Task 7).
- Produces: governance skills that consult `field_conflict` before classifying/retiring.

- [ ] **Step 1: doc-retirer + doc-migrator detection step**

In each of `skills/doc-retirer/SKILL.md` and `skills/doc-migrator/SKILL.md`, in the preconditions/detection section that already runs `index_health` / `docgraph check`, add a bullet:

```markdown
- If `index_health`/`docgraph check` reports a `field_conflict` on `status` for a
  candidate doc, do NOT classify or retire it. Run `status-reconciler` first; a
  status-conflicted doc's resolved status is unreliable.
```

- [ ] **Step 2: superpowers-adapter postflight**

In `skills/superpowers-adapter/SKILL.md`, in the governance postflight sequence (currently doc-retirer → context-curator → `docgraph check`), add `status-reconciler` before `doc-retirer`:

```markdown
- Run `status-reconciler` if `field_conflict` findings exist, before doc-retirer,
  so retirement decisions use reconciled statuses.
```

- [ ] **Step 3: Point the entrypoints at the skill (discoverability)**

In `skills/using-docgraph/SKILL.md` (and `DOCGRAPH.md` § Workflow skill routing), add a one-line route so an agent that sees the finding knows where to go:

```markdown
- A `field_conflict` finding (frontmatter vs Agent Index disagree) routes to `status-reconciler`.
```

- [ ] **Step 4: Validate packaging + governance**

Run: `make plugin-check`
Expected: exit 0.
Run: `uv run docgraph check --strict` (from repo root)
Expected: 0 blocking issues.

- [ ] **Step 5: Commit**

```bash
git add skills/doc-retirer/SKILL.md skills/doc-migrator/SKILL.md skills/superpowers-adapter/SKILL.md skills/using-docgraph/SKILL.md DOCGRAPH.md
git commit -m "feat(skills): consult field_conflict before retire/migrate

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 9: Architecture doc, spec Resolution, final verification

**Files:**
- Modify: `docs/architecture/docgraph-engine.md`, `docs/specs/2026-06-26-status-conflict-detection-design.md`

- [ ] **Step 1: Promote behavior to the architecture doc**

In `docs/architecture/docgraph-engine.md` § Governance & lifecycle engines, add a bullet:

```markdown
- **Field-conflict detection.** `src/docgraph/conflicts.py` `detect_field_conflicts`
  flags when the Agent Index and frontmatter disagree on `status`/`kind`/`level`/
  `last_verified` (normalized raw comparison; dead statuses excluded). Surfaced as
  a node `parse_warning` and an advisory `field_conflict` finding in `check` and
  `index_health`. Lifecycle-candidate detection is conflict-aware: any *declared*
  lifecycle status makes a doc a candidate, so a stale Agent Index status cannot
  hide it. The `status-reconciler` skill resolves conflicts behind a human gate.
```

Update the § Lifecycle model sentence about status precedence to note the conflict
finding now surfaces disagreements.

- [ ] **Step 2: Complete the spec Resolution section**

In `docs/specs/2026-06-26-status-conflict-detection-design.md`, replace the
`## Resolution` body with:

```markdown
## Resolution

Implemented 2026-06-26. Detector `src/docgraph/conflicts.py`; surfaced via
`checks.py` + `index_health.py`; conflict-aware lifecycle detection added;
`status-reconciler` skill authored and wired into doc-retirer/doc-migrator/
superpowers-adapter. Tests: `tests/test_conflicts.py`, plus additions to
`tests/test_checks.py` and `tests/test_index_health.py`.
```

Set both the frontmatter `Status:` and the Agent Index `- **Status:**` of the spec
to `implemented` (keep them in agreement — do not create the very conflict this
feature detects).

- [ ] **Step 3: Full test suite + reindex + strict check**

Run: `uv run pytest -q`
Expected: all pass.
Run: `uv run docgraph reindex && uv run docgraph check --strict`
Expected: 0 blocking issues.
Run: `uv run docgraph check --types field_conflict --repo .`
Expected: **no `field_conflict` issues listed** — a hard guard that this feature's
own spec/plan docs did not introduce a self-conflict (their frontmatter and Agent
Index status must agree). If any appear, fix the offending doc so its two status
sources match before committing.

- [ ] **Step 4: Commit**

```bash
git add docs/architecture/docgraph-engine.md docs/specs/2026-06-26-status-conflict-detection-design.md
git commit -m "docs: promote field-conflict detection; mark spec implemented

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

## Self-Review

- **Spec coverage:** shared detector (T2) ✓; both call sites — indexer (T3) + index_health (T5) ✓; normalized-raw comparison + dead-status exclusion (T2) ✓; in-memory `field_conflicts` (T1) ✓; advisory finding in check (T4) + index_health (T5) ✓; per-field unique issue id (T4) ✓; CLI + MCP parity tests (T4) ✓; `show` surfacing via `payload["node"]` = `node.model_dump` (serialization tested T1; `build_doc_payload` returns it) ✓; `recommended_skill` (T5) ✓; conflict-aware lifecycle + regression (T6) ✓; field scope status/kind/level/last_verified (T2) ✓; reconciler skill with value-constraint/human-gate/null-routing + substantive test + packaging guard (T7) ✓; trigger wiring + entrypoint discoverability (T8) ✓; architecture promotion + spec Resolution + self-conflict guard (T9) ✓.
- **Red-team applied (2026-06-26):** dropped the misleading `status=conflict.field` finding field; added the spec-mandated CLI/MCP parity tests; corrected Task 7's test to substantive assertions + packaging-guard registration; added the Task 9 self-conflict guard and entrypoint discoverability. No blockers were found; the parser lowercases keys (`_normalize_key`), so the fixtures parse as assumed.
- **Placeholder scan:** every code step has concrete code; commands have expected output.
- **Type consistency:** `detect_field_conflicts(block, metadata) -> list[FieldConflict]` used identically in T3/T5; `FieldConflict(field, agent_index, frontmatter)` consistent T1→T9; `field_conflict` issue/finding type string consistent T4/T5/T6/T8.
