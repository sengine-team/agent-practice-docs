---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-06-30
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/lifecycle-engines.md
Disposition: Active — implement P2 of the doc-templates design by promoting `issue` and `decision` to first-class kinds without adding required sections or changing `docgraph new`.
---

# Doc Templates P2 First-Class Kinds Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Promote `issue` and `decision` to first-class docgraph kinds, with path inference and context-init defaults, while preserving `docgraph check --strict` at 0.

**Architecture:** Extend the existing enum and config surfaces only: `Kind`, default inference map, and generated `docgraph.toml`. Parsing already uses `Kind` centrally via `_coerce_enum`, so adding enum values plus default path rules makes explicit `Kind: issue` docs parse cleanly and allows unmetadataed `docs/issues/**` / `docs/decisions/**` docs to infer the right kind. Do not add required sections, conformance severity knobs, or `docgraph new issue/decision` support in P2.

**Tech Stack:** Python 3.12, Pydantic models, stdlib `fnmatch` inference, Typer context-init scaffold strings, pytest, ruff, basedpyright, docgraph CLI.

---

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-30
- **Read when:** implementing P2 of the doc-templates design, specifically first-class `issue` and `decision` kinds.
- **Search terms:** doc templates P2, first-class issue kind, first-class decision kind, Kind enum, infer map, context-init scaffold.
- **Relates to:** [the design spec](../specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md) § D4; [lifecycle architecture](../architecture/lifecycle-engines.md) § Engines.
- **Evidence:** `src/docgraph/model.py`, `src/docgraph/config.py`, `src/docgraph/scaffold.py`, `src/docgraph/indexer.py`, `tests/test_model.py`, `tests/test_infer.py`, `tests/test_indexer.py`, `tests/test_scaffold.py`.

## Goal

Ship P2 of the active doc-templates design: `issue` and `decision` become real `Kind` enum members, default inference recognizes their folders, generated `docgraph.toml` carries those defaults, and existing `Kind: issue` docs no longer emit coerce warnings.

## Architecture

`Kind` is the source of truth for parse-time kind coercion. The indexer already calls `_coerce_enum(Kind, ...)`, so enum promotion is enough for explicit `Kind: issue` / `Kind: decision` metadata to parse without warnings. Path inference is separately controlled by `config._DEFAULT_INFER`; add `issues/**` and `decisions/**` with status `active`, matching the conventions that open issues and decision records are live unless a doc declares otherwise. `context-init` has an embedded generated `docgraph.toml`; update its `[infer]` block so new repos get the same default rules.

P2 deliberately does not modify `[workflow.required_sections]`, `checks.py`, or `docgraph new`. Required-section conformance is P3, and `docgraph new issue/decision` needs the issue template to adopt the `{{DATE}}`/`{{KIND}}`/`{{STATUS}}`/`{{TITLE}}` token contract before it can be safely wired.

## Tech Stack

- **Language / runtime:** Python 3.12+
- **Key libraries:** Pydantic, Typer, stdlib `fnmatch`
- **Test harness:** pytest
- **Other tooling:** ruff, basedpyright, `uv run docgraph`

## Global Constraints

- Do not add or change `workflow.required_sections`; P2 must not introduce new `missing_section` findings.
- Do not change `CheckConfig` or `checks.py`; advisory-capable conformance is P3.
- Do not add `docgraph new issue` or `docgraph new decision`; that is a separate token-contract follow-up.
- Keep frontmatter and Agent Index values unchanged in existing issue docs; the fix is code-side enum recognition, not doc rewrites.
- Run the writing-python gate on touched Python files, then `docgraph reindex && docgraph check --strict --summary`.

---

## Task 1 — Promote `issue` and `decision` in the model and parser coverage

**Files:**
- Modify: `src/docgraph/model.py`
- Modify: `tests/test_model.py`
- Modify: `tests/test_indexer.py`
- Reference: `src/docgraph/indexer.py`

**Interfaces:**
- In: `Kind` enum values consumed by `indexer._coerce_enum(Kind, ...)`.
- Out: explicit `Kind: issue` and `Kind: decision` docs produce `node.kind.value == "issue"` / `"decision"` and no kind coerce warning.

**Steps:**
- [ ] **Step 1: Add failing enum assertions**

  Add this to `tests/test_model.py`:

  ```python
  def test_kind_includes_issue_and_decision():
      assert Kind.issue.value == "issue"
      assert Kind.decision.value == "decision"
  ```

- [ ] **Step 2: Add failing parser regression tests**

  Add these tests to `tests/test_indexer.py` near `test_annotated_agent_index_coerces`:

  ```python
  def test_issue_kind_coerces_without_warning(tmp_path: Path):
      make_git_repo(
          tmp_path,
          {
              "docs/issues/a.md": (
                  "# Issue\n\n## Agent Index\n\n"
                  "- **Kind:** issue\n"
                  "- **Status:** active\n"
                  "- **Level:** I1\n"
              ),
          },
      )

      idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
      node = idx.graph.nodes["docs/issues/a.md"]

      assert node.kind is not None
      assert node.kind.value == "issue"
      assert not any("kind:" in warning for warning in node.parse_warnings)
  ```

  ```python
  def test_decision_kind_coerces_without_warning(tmp_path: Path):
      make_git_repo(
          tmp_path,
          {
              "docs/decisions/a.md": (
                  "# Decision\n\n## Agent Index\n\n"
                  "- **Kind:** decision\n"
                  "- **Status:** active\n"
                  "- **Level:** I1\n"
              ),
          },
      )

      idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
      node = idx.graph.nodes["docs/decisions/a.md"]

      assert node.kind is not None
      assert node.kind.value == "decision"
      assert not any("kind:" in warning for warning in node.parse_warnings)
  ```

- [ ] **Step 3: Run the failing tests**

  Run:

  ```bash
  uv run pytest -q tests/test_model.py::test_kind_includes_issue_and_decision tests/test_indexer.py::test_issue_kind_coerces_without_warning tests/test_indexer.py::test_decision_kind_coerces_without_warning
  ```

  Expected: failures showing `Kind` has no `issue` / `decision` members or parser nodes cannot coerce those kinds.

- [ ] **Step 4: Implement the enum promotion**

  Change `src/docgraph/model.py`:

  ```python
  class Kind(str, Enum):
      architecture = "architecture"
      spec = "spec"
      plan = "plan"
      process = "process"
      research = "research"
      runbook = "runbook"
      issue = "issue"
      decision = "decision"
      archive = "archive"
  ```

- [ ] **Step 5: Verify Task 1 tests pass**

  Run:

  ```bash
  uv run pytest -q tests/test_model.py::test_kind_includes_issue_and_decision tests/test_indexer.py::test_issue_kind_coerces_without_warning tests/test_indexer.py::test_decision_kind_coerces_without_warning
  ```

  Expected: all selected tests pass.

- [ ] **Step 6: Commit Task 1**

  Run:

  ```bash
  git add src/docgraph/model.py tests/test_model.py tests/test_indexer.py
  git commit -m "feat(model): add issue and decision kinds"
  ```

---

## Task 2 — Add default inference and context-init scaffold rules

**Files:**
- Modify: `src/docgraph/config.py`
- Modify: `src/docgraph/scaffold.py`
- Modify: `tests/test_infer.py`
- Modify: `tests/test_scaffold.py`
- Reference: `docgraph.toml`

**Interfaces:**
- In: `Config().infer_map`, `infer_attrs(rel_path, infer_map)`, generated `DOCGRAPH_TOML`.
- Out: default configs infer `issues/**` as `kind=issue,status=active` and `decisions/**` as `kind=decision,status=active`; `docgraph context-init` writes those same rules for new repos.

**Steps:**
- [ ] **Step 1: Add failing inference tests**

  Add these to `tests/test_infer.py`:

  ```python
  def test_infer_issue_from_path():
      cfg = Config()
      got = infer_attrs("docs/issues/open.md", cfg.infer_map)
      assert got["kind"] == "issue"
      assert got["status"] == "active"
      assert got["provenance"] == "inferred"
  ```

  ```python
  def test_infer_decision_from_path():
      cfg = Config()
      got = infer_attrs("docs/decisions/adr.md", cfg.infer_map)
      assert got["kind"] == "decision"
      assert got["status"] == "active"
      assert got["provenance"] == "inferred"
  ```

- [ ] **Step 2: Add a failing build-index path inference test**

  Add this to `tests/test_indexer.py`:

  ```python
  def test_issue_and_decision_paths_infer_first_class_kinds(tmp_path: Path):
      make_git_repo(
          tmp_path,
          {
              "docs/issues/open.md": "# Open issue\n",
              "docs/decisions/adr.md": "# Decision record\n",
          },
      )

      idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")

      issue = idx.graph.nodes["docs/issues/open.md"]
      decision = idx.graph.nodes["docs/decisions/adr.md"]
      assert issue.kind is not None
      assert issue.kind.value == "issue"
      assert issue.status is not None
      assert issue.status.value == "active"
      assert decision.kind is not None
      assert decision.kind.value == "decision"
      assert decision.status is not None
      assert decision.status.value == "active"
  ```

- [ ] **Step 3: Add failing context-init scaffold assertions**

  In `tests/test_scaffold.py`, extend the existing `[infer] section` assertions in
  `test_context_init_omits_archive_conventions`:

  ```python
  assert "issues/**" in cfg.infer_map
  assert cfg.infer_map["issues/**"]["kind"] == "issue"
  assert cfg.infer_map["issues/**"]["status"] == "active"
  assert "decisions/**" in cfg.infer_map
  assert cfg.infer_map["decisions/**"]["kind"] == "decision"
  assert cfg.infer_map["decisions/**"]["status"] == "active"
  ```

- [ ] **Step 4: Run the failing tests**

  Run:

  ```bash
  uv run pytest -q tests/test_infer.py::test_infer_issue_from_path tests/test_infer.py::test_infer_decision_from_path tests/test_indexer.py::test_issue_and_decision_paths_infer_first_class_kinds tests/test_scaffold.py::test_context_init_omits_archive_conventions
  ```

  Expected: inference/scaffold assertions fail until defaults are added.

- [ ] **Step 5: Implement default inference**

  Change `_DEFAULT_INFER` in `src/docgraph/config.py`:

  ```python
  _DEFAULT_INFER: InferMap = {
      "specs/**": {"kind": "spec", "status": "active"},
      "plans/**": {"kind": "plan", "status": "active"},
      "architecture/**": {"kind": "architecture", "status": "built"},
      "process/**": {"kind": "process", "status": "active"},
      "research/**": {"kind": "research", "status": "active"},
      "runbooks/**": {"kind": "runbook", "status": "active"},
      "issues/**": {"kind": "issue", "status": "active"},
      "decisions/**": {"kind": "decision", "status": "active"},
      "archive/**": {"kind": "archive", "status": "retired"},
  }
  ```

- [ ] **Step 6: Implement generated config defaults**

  Change the `[infer]` block in `src/docgraph/scaffold.py` `DOCGRAPH_TOML`:

  ```toml
  [infer]
  "specs/**" = { kind = "spec", status = "active" }
  "plans/**" = { kind = "plan", status = "active" }
  "architecture/**" = { kind = "architecture", status = "built" }
  "process/**" = { kind = "process", status = "active" }
  "research/**" = { kind = "research", status = "active" }
  "runbooks/**" = { kind = "runbook", status = "active" }
  "issues/**" = { kind = "issue", status = "active" }
  "decisions/**" = { kind = "decision", status = "active" }
  ```

- [ ] **Step 7: Verify Task 2 tests pass**

  Run:

  ```bash
  uv run pytest -q tests/test_infer.py tests/test_indexer.py::test_issue_and_decision_paths_infer_first_class_kinds tests/test_scaffold.py::test_context_init_writes_docgraph_toml
  ```

  Expected: all selected tests pass.

- [ ] **Step 8: Commit Task 2**

  Run:

  ```bash
  git add src/docgraph/config.py src/docgraph/scaffold.py tests/test_infer.py tests/test_indexer.py tests/test_scaffold.py
  git commit -m "feat(config): infer issue and decision docs"
  ```

---

## Task 3 — Verify repo behavior and update durable docs

**Files:**
- Modify: `docs/architecture/lifecycle-engines.md`
- Modify: `docs/context/current-state.md`
- Modify: `docs/context/intent-map.md`
- Modify: `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`
- Reference: `docs/issues/2026-06-27-using-docgraph-no-fallback-when-docgraph-md-absent.md`

**Interfaces:**
- In: completed Task 1 and Task 2 commits.
- Out: P2 is recorded as shipped, D4 no longer reads as future work, and the existing active issue doc has `kind="issue"` with no kind parse warning.

**Steps:**
- [ ] **Step 1: Run the Python quality gate**

  Run:

  ```bash
  uv run ruff check src/docgraph/model.py src/docgraph/config.py src/docgraph/scaffold.py tests/test_model.py tests/test_infer.py tests/test_indexer.py tests/test_scaffold.py
  uv run basedpyright src/docgraph/model.py src/docgraph/config.py src/docgraph/scaffold.py tests/test_model.py tests/test_infer.py tests/test_indexer.py tests/test_scaffold.py
  uv run pytest -q tests/test_model.py tests/test_infer.py tests/test_indexer.py tests/test_scaffold.py
  ```

  Expected: ruff passes, basedpyright reports 0 errors, selected tests pass.

- [ ] **Step 2: Verify the live issue doc parses as a first-class issue**

  Run:

  ```bash
  uv run docgraph reindex
  uv run docgraph show docs/issues/2026-06-27-using-docgraph-no-fallback-when-docgraph-md-absent.md --body-mode agent_index+headings --json
  ```

  Expected: JSON `node.kind` is `"issue"` and `node.parse_warnings` does not contain `kind: cannot coerce 'issue' to Kind`.

- [ ] **Step 3: Verify strict stays clean**

  Run:

  ```bash
  uv run docgraph check --strict --summary
  ```

  Expected: `total=0`.

- [ ] **Step 4: Update durable docs**

  Update the docs as follows:

  - `docs/architecture/lifecycle-engines.md`: add to the authoring-scaffolds / lifecycle evidence that `issue` and `decision` are first-class `Kind` values and default inference covers `docs/issues/**` / `docs/decisions/**`.
  - `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`: mark P2 as shipped in the Phasing section; keep P3/P4/Audience active.
  - `docs/context/current-state.md`: change the doc-templates status from "P2 pending" to "P2 shipped"; leave P3/P4/Audience as remaining active phases.
  - `docs/context/intent-map.md`: remove P2 from the remaining active phases; keep P3/P4/Audience.

- [ ] **Step 5: Reindex and strict-check after docs**

  Stage the doc edits, then run:

  ```bash
  git add docs/architecture/lifecycle-engines.md docs/context/current-state.md docs/context/intent-map.md docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md
  uv run docgraph reindex
  uv run docgraph check --strict --summary
  ```

  Expected: reindex succeeds and `total=0`.

- [ ] **Step 6: Run the full suite**

  Run:

  ```bash
  make test
  ```

  Expected: full suite passes with the existing semantic-env skips.

- [ ] **Step 7: Commit Task 3**

  Run:

  ```bash
  git add docs/architecture/lifecycle-engines.md docs/context/current-state.md docs/context/intent-map.md docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md
  git commit -m "docs: record doc-templates p2 shipped"
  ```

## Self-Review

- **Spec coverage:** Covers D4 only: `model.py` enum, `config.py` defaults, `scaffold.py` generated defaults, parse-warning removal, and strict-clean verification. D5-D7 remain out of scope.
- **Placeholder scan:** This plan contains no placeholder fields; every task names exact files, code snippets, commands, and expected results.
- **Type consistency:** All snippets use existing names: `Kind`, `Config`, `infer_attrs`, `build_index`, `make_git_repo`, `DOCGRAPH_TOML`, and `tests/test_scaffold.py::test_context_init_writes_docgraph_toml`.
