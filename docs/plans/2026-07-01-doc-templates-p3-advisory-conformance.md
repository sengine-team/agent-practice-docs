---
Status: active
Owner: CT
Created: 2026-07-01
Last verified: 2026-07-01
Kind: plan
Level: I1
---

# Doc Templates P3 Advisory Conformance Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-07-01
- **Read when:** implementing the P3 advisory-capable required-section conformance validator for docgraph templates.
- **Search terms:** doc templates P3, advisory conformance, required_section_live_status_severity, missing_section, required_sections.
- **Relates to:** [Agent Document Templates, Taxonomy & Conformance - Design](../specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md)
- **Evidence:** `src/docgraph/config.py`, `src/docgraph/checks.py`, `src/docgraph/scaffold.py`, `tests/test_config.py`, `tests/test_workflow_checks.py`, `tests/test_scaffold.py`

## Goal

Ship P3 from the active design spec: make live-doc missing-section severity configurable, then enable advisory required-section conformance for `research`, `plan`, `runbook`, `decision`, and `issue` without making `docgraph check --strict` fail.

## Architecture

P3 extends the existing workflow check path rather than introducing a new finding type. `CheckConfig` gets a live-status severity knob that mirrors the existing dead-status knob; `checks.list_issues` selects live or dead severity before emitting `missing_section`; repo defaults and generated `docgraph.toml` set live missing sections to advisory before adding broader required sections.

The load-bearing invariant is phase order: tests and implementation first prove the default remains `error`, then repo/scaffold defaults opt into advisory required sections. Dead-status behavior, exclude matching, and strict-blocking semantics stay unchanged.

## Tech Stack

- **Language / runtime:** Python 3.12
- **Key libraries:** Pydantic, Typer, pytest
- **Test harness:** pytest via `uv run pytest` / `make test`
- **Other tooling:** ruff, basedpyright, `uv run docgraph check --strict --summary`

## Global Constraints

- Preserve current default behavior: live missing sections remain `error` unless `required_section_live_status_severity` is configured.
- Do not create a new finding type; reuse `missing_section`.
- Do not start P4 migration work in this plan.
- Use test-first implementation for every behavior change.
- Keep this repo's strict docgraph check non-blocking after the advisory defaults
  land; normal summaries may show advisory `missing_section` findings.
- Do not modify or revert unrelated dirty plugin-packaging changes in the main checkout.

---

## Task 1 - Add the Live Severity Knob

**Files:**
- modified: `tests/test_config.py`
- modified: `tests/test_workflow_checks.py`
- modified: `src/docgraph/config.py`
- modified: `src/docgraph/checks.py`

**Interfaces:**
- in: existing `CheckSeverity = IssueSeverity | Literal["ignore"]`
- out: `CheckConfig.required_section_live_status_severity`, consumed by `list_issues`

**Steps:**
- [ ] Extend `tests/test_config.py::test_checks_config_parsed_from_toml` with a failing parse assertion:

```python
def test_checks_config_parsed_from_toml(tmp_path: Path):
    (tmp_path / "docgraph.toml").write_text(
        "[checks]\n"
        'required_section_exclude = ["docs/tmp/**"]\n'
        'required_section_dead_status_severity = "ignore"\n'
        'required_section_live_status_severity = "advisory"\n'
        'orphan_exclude = ["README.md", "docs/context/**"]\n'
    )
    cfg = load_config(tmp_path)
    assert cfg.checks.required_section_exclude == ["docs/tmp/**"]
    assert cfg.checks.required_section_dead_status_severity == "ignore"
    assert cfg.checks.required_section_live_status_severity == "advisory"
    assert cfg.checks.orphan_exclude == ["README.md", "docs/context/**"]
```

- [ ] Add this failing workflow test to `tests/test_workflow_checks.py`:

```python
def test_missing_section_live_advisory_is_not_blocking(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/specs/a.md": (
                "# A\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n\n## Body\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
        checks=CheckConfig(required_section_live_status_severity="advisory"),
    )
    idx = build_index(repo, cfg, repo / "i.db", semantic=False)
    issues = list_issues(idx, types=["missing_section"])
    assert any(
        i.type == "missing_section" and i.path == "docs/specs/a.md" and i.severity == "advisory"
        for i in issues
    )
    assert not has_blocking(issues)
```
- [ ] Verify red:

```bash
uv run pytest tests/test_config.py::test_checks_config_parsed_from_toml tests/test_workflow_checks.py::test_missing_section_live_advisory_is_not_blocking -q
```

Expected: fail because `required_section_live_status_severity` is not defined.

- [ ] Add `required_section_live_status_severity: CheckSeverity = "error"` to `src/docgraph/config.py::CheckConfig`:

```python
class CheckConfig(BaseModel):
    required_section_exclude: list[str] = Field(default_factory=lambda: ["docs/_archive/**"])
    required_section_dead_status_severity: CheckSeverity = "advisory"
    required_section_live_status_severity: CheckSeverity = "error"
    orphan_exclude: list[str] = Field(
        default_factory=lambda: [
            "README.md",
            "docs/context/**",
            "docs/runbooks/**",
            "docs/process/**",
        ]
    )
```

- [ ] In `src/docgraph/checks.py`, read both dead and live severities:

```python
dead_section_severity = cfg.checks.required_section_dead_status_severity
live_section_severity = cfg.checks.required_section_live_status_severity
```

Then replace the live-doc hard-coded error with:

```python
severity = dead_section_severity if is_dead else live_section_severity
```
- [ ] Verify green:

```bash
uv run pytest tests/test_config.py::test_checks_config_parsed_from_toml tests/test_workflow_checks.py::test_required_section_missing tests/test_workflow_checks.py::test_missing_section_live_advisory_is_not_blocking tests/test_workflow_checks.py::test_missing_section_dead_default_advisory tests/test_workflow_checks.py::test_missing_section_dead_ignore -q
```

Expected: all selected tests pass; `test_required_section_missing` proves the default live severity remains `error`.

---

## Task 2 - Add Advisory Required Sections to Repo Defaults and Scaffolds

**Files:**
- modified: `docgraph.toml`
- modified: `src/docgraph/scaffold.py`
- modified: `tests/test_scaffold.py`
- modified: `tests/test_workflow_checks.py`

**Interfaces:**
- in: Task 1 live severity knob
- out: repository and `context-init` defaults that surface broader conformance as advisory

**Steps:**
- [ ] Add this failing workflow regression test to `tests/test_workflow_checks.py`:

```python
def test_advisory_required_sections_for_authored_kinds_do_not_block(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/research/a.md": "# A\n\n## Agent Index\n- **Kind:** research\n- **Status:** active\n\n## Summary\n",
            "docs/plans/a.md": "# A\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\n## Goal\n",
            "docs/runbooks/a.md": "# A\n\n## Agent Index\n- **Kind:** runbook\n- **Status:** active\n\n## Steps\n",
            "docs/decisions/a.md": "# A\n\n## Agent Index\n- **Kind:** decision\n- **Status:** active\n\n## Context\n",
            "docs/issues/a.md": "# A\n\n## Agent Index\n- **Kind:** issue\n- **Status:** active\n\n## Summary\n",
        },
    )
    cfg = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True,
            required_sections={
                "research": [
                    "Goal",
                    "Method",
                    "Evidence",
                    "Conclusions",
                    "Next steps",
                    "What this does NOT establish",
                ],
                "plan": ["Goal", "Architecture", "Tech Stack", "Global Constraints"],
                "runbook": ["Trigger", "Preconditions", "Steps", "Verification", "Rollback"],
                "decision": ["Context", "Decision", "Consequences", "Supersedes / Superseded-by"],
                "issue": [
                    "Summary",
                    "Impact",
                    "Environment / versions",
                    "Evidence",
                    "Root-cause hypotheses",
                    "Defects to fix",
                    "Next steps",
                    "Resolution",
                ],
            },
        ),
        checks=CheckConfig(required_section_live_status_severity="advisory"),
    )
    idx = build_index(repo, cfg, repo / "i.db", semantic=False)
    issues = list_issues(idx, types=["missing_section"])
    assert issues
    assert {i.severity for i in issues} == {"advisory"}
    assert not has_blocking(issues)
```
- [ ] Verify red:

```bash
uv run pytest tests/test_workflow_checks.py::test_advisory_required_sections_for_authored_kinds_do_not_block -q
```

Expected: fail until the live severity knob exists and the test is wired to the new config field.

- [ ] Update `docgraph.toml` with:

```toml
[checks]
required_section_live_status_severity = "advisory"

[workflow.required_sections]
spec = ["Adversarial Review"]
research = ["Goal", "Method", "Evidence", "Conclusions", "Next steps", "What this does NOT establish"]
plan = ["Goal", "Architecture", "Tech Stack", "Global Constraints"]
runbook = ["Trigger", "Preconditions", "Steps", "Verification", "Rollback"]
decision = ["Context", "Decision", "Consequences", "Supersedes / Superseded-by"]
issue = ["Summary", "Impact", "Environment / versions", "Evidence", "Root-cause hypotheses", "Defects to fix", "Next steps", "Resolution"]
```

- [ ] Update `src/docgraph/scaffold.py` `DOCGRAPH_TOML` with the same `[checks]` field and `[workflow.required_sections]` entries:

```python
[checks]
required_section_live_status_severity = "advisory"

[workflow.required_sections]
spec = ["Adversarial Review"]
research = ["Goal", "Method", "Evidence", "Conclusions", "Next steps", "What this does NOT establish"]
plan = ["Goal", "Architecture", "Tech Stack", "Global Constraints"]
runbook = ["Trigger", "Preconditions", "Steps", "Verification", "Rollback"]
decision = ["Context", "Decision", "Consequences", "Supersedes / Superseded-by"]
issue = ["Summary", "Impact", "Environment / versions", "Evidence", "Root-cause hypotheses", "Defects to fix", "Next steps", "Resolution"]
```

- [ ] Update `tests/test_scaffold.py::test_context_init_writes_expected_docgraph_config` to assert generated config includes:

```python
assert cfg.checks.required_section_live_status_severity == "advisory"
assert cfg.workflow.required_sections == {
    "spec": ["Adversarial Review"],
    "research": ["Goal", "Method", "Evidence", "Conclusions", "Next steps", "What this does NOT establish"],
    "plan": ["Goal", "Architecture", "Tech Stack", "Global Constraints"],
    "runbook": ["Trigger", "Preconditions", "Steps", "Verification", "Rollback"],
    "decision": ["Context", "Decision", "Consequences", "Supersedes / Superseded-by"],
    "issue": ["Summary", "Impact", "Environment / versions", "Evidence", "Root-cause hypotheses", "Defects to fix", "Next steps", "Resolution"],
}
```
- [ ] Verify green:

```bash
uv run pytest tests/test_workflow_checks.py::test_advisory_required_sections_for_authored_kinds_do_not_block tests/test_scaffold.py -q
```

Expected: all selected tests pass.

---

## Task 3 - Verify This Repo Stays Strict-Clean

**Files:**
- modified: `docgraph.toml`
- referenced: `docs/research/`, `docs/plans/`, `docs/runbooks/`, `docs/issues/`, `docs/decisions/`

**Interfaces:**
- in: Task 2 advisory defaults
- out: proof that this repo's new conformance findings do not block strict

**Steps:**
- [ ] Run the P3-focused tests:

```bash
uv run pytest tests/test_config.py tests/test_workflow_checks.py tests/test_scaffold.py -q
```

Expected: pass.

- [ ] Run the Python gate for touched source/tests:

```bash
uv run ruff check src/docgraph/config.py src/docgraph/checks.py src/docgraph/scaffold.py tests/test_config.py tests/test_workflow_checks.py tests/test_scaffold.py
uv run basedpyright src/docgraph/config.py src/docgraph/checks.py src/docgraph/scaffold.py tests/test_config.py tests/test_workflow_checks.py tests/test_scaffold.py
```

Expected: both pass.

- [ ] Reindex and run strict docgraph check:

```bash
git add docs/plans/2026-07-01-doc-templates-p3-advisory-conformance.md docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md docgraph.toml src/docgraph/config.py src/docgraph/checks.py src/docgraph/scaffold.py tests/test_config.py tests/test_workflow_checks.py tests/test_scaffold.py
uv run docgraph reindex --repo "$(pwd -P)"
uv run docgraph check --repo "$(pwd -P)" --strict --summary
```

Expected: exit code 0. If advisory `missing_section` findings are present, confirm
JSON summary reports `"would_block_strict": false`.

---

## Task 4 - Promote P3 and Retire This Plan

**Files:**
- modified: `docs/architecture/lifecycle-engines.md`
- modified: `docs/context/current-state.md`
- modified: `docs/context/intent-map.md`
- modified: `docs/context/decisions.md`
- modified: `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`
- retired/deleted: `docs/plans/2026-07-01-doc-templates-p3-advisory-conformance.md`

**Interfaces:**
- in: verified P3 implementation
- out: durable docs record P3 shipped; active spec remains only for P4 and provisional `Audience`

**Steps:**
- [ ] After code verification, promote durable P3 behavior into `docs/architecture/lifecycle-engines.md`.
- [ ] Update `docs/context/current-state.md` and `docs/context/intent-map.md` so remaining work no longer lists P3.
- [ ] Append the P3 retirement decision/tombstone to `docs/context/decisions.md`.
- [ ] Update the active design spec disposition/resolution so P3 is shipped and only P4 plus provisional `Audience` remain active.
- [ ] Retire this plan via the docgraph retirement flow rather than leaving an implemented plan active.
- [ ] Run final verification:

```bash
uv run pytest tests/test_config.py tests/test_workflow_checks.py tests/test_scaffold.py -q
make test
uv run docgraph check --repo "$(pwd -P)" --strict --summary
```

Expected: full test suite passes and strict docgraph check exits 0. Advisory
`missing_section` findings may remain as the D6 migration work-list; they must not
block strict.
