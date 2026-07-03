---
Status: draft
Owner: docgraph
Created: 2026-07-03
Last verified: 2026-07-03
Kind: plan
Level: I1
---

# Markdown Worktree Preflight And Doctor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship read-only Markdown worktree diagnostics that prevent tracked-but-missing Markdown from producing indexing tracebacks, add `docgraph doctor md`, catch misplaced `docs/superpowers/**` docs, and document the shipped behavior.

**Architecture:** Add one shared existence-safe discovery classifier, one Markdown state inspection module, and thin CLI/MCP adapters. Normal index-build entrypoints call a preflight before reading Markdown in effective Git mode; `doctor md` uses the same state report proactively and remains read-only.

**Tech Stack:** Python 3.12+, Typer, FastMCP, Pydantic v2, pytest, ruff, basedpyright, docgraph MCP/CLI.

---

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** I1
- **Last verified:** 2026-07-03
- **Audience:** how-to
- **Read when:** implementing Markdown worktree preflight, `docgraph doctor md`, tracked-missing diagnostics, or canonical doc-location checks.
- **Search terms:** markdown preflight plan, doctor md implementation, tracked missing, docs superpowers cleanup, existence safe discovery, markdown state
- **Relates to:** [Markdown Worktree Preflight and Doctor](../specs/2026-07-03-md-worktree-preflight-and-doctor.md)
- **Evidence:** `src/docgraph/discover.py`, `src/docgraph/indexer.py`, `src/docgraph/cli.py`, `src/docgraph/server.py`, `src/docgraph/index_health.py`, `tests/test_discover.py`, `tests/test_cli.py`, `tests/test_server.py`

## Goal

Build the spec in [Markdown Worktree Preflight and Doctor](../specs/2026-07-03-md-worktree-preflight-and-doctor.md): existence-safe Markdown state inspection, blocking preflight for Git-mode index builds, read-only `doctor md`, CLI/MCP structured errors, canonical `docs/superpowers/**` diagnostics, tests, and architecture updates.

## Architecture

The plan starts by extracting path-only discovery classification from `discover.py` so missing files can be classified without reading them. `md_state.py` then consumes that classifier and Git path lists to produce typed findings and actions. CLI and MCP code render the same report as either human text or JSON, while `build_index` remains focused on indexing.

## Tech Stack

- **Language / runtime:** Python 3.12+, package supports Python 3.12+.
- **Key libraries:** Typer for CLI, FastMCP for MCP, Pydantic v2 models already in the repo, SQLite-backed index.
- **Test harness:** pytest with `typer.testing.CliRunner`, existing `make_git_repo` helper.
- **Other tooling:** ruff, basedpyright strict, `docgraph_check` MCP verification.

## Global Constraints

- Use TDD for every behavior-changing task: write the failing test, run it, then implement.
- Keep all new Python typed under basedpyright strict: no `Any`, no broad suppressions, no untyped public helpers.
- Do not mutate the repo from `doctor md`; recommended actions are data only.
- Do not stage or move files automatically.
- Do not change normal `mode = "git"` indexing semantics for untracked Markdown.
- Keep suggested mutating actions exact and per-path; never recommend directory-wide `git add -u`.
- Architecture docs are updated only after behavior is implemented and tests prove it.

---

## File Structure

- Create: `src/docgraph/md_state.py`
  Owns Markdown state dataclasses, Git path inspection, exact action payloads, report JSON conversion, and blocking/error helpers.
- Modify: `src/docgraph/discover.py`
  Adds an existence-safe path classifier used by `discover_docs`, `md_state`, and `index_health`.
- Modify: `src/docgraph/index_health.py`
  Reuses the shared classifier where it currently imports private discovery helpers directly.
- Modify: `src/docgraph/cli.py`
  Adds `doctor md`, CLI preflight helpers, JSON blocked-preflight envelope, and calls preflight from `check`, `status`, and effective-Git `reindex`.
- Modify: `src/docgraph/server.py`
  Adds MCP/server preflight handling for `docgraph_check`, `docgraph_status`, `docgraph_reindex`, and refresh paths that rebuild the index.
- Create: `tests/test_md_state.py`
  Unit tests for Markdown state findings, actions, exit classification, and non-Git behavior.
- Modify: `tests/test_discover.py`
  Tests the existence-safe classifier and proves included missing paths classify without file reads.
- Modify: `tests/test_index_health.py`
  Regression coverage that index health still reports existing cleanup findings and does not drift from discovery rules.
- Modify: `tests/test_cli.py`
  CLI tests for preflight failures, JSON envelopes, `doctor md`, exit codes, and `reindex --health`.
- Modify: `tests/test_server.py`
  MCP tests for structured Markdown-state responses and server refresh behavior.
- Modify: `docs/architecture/discovery-indexing.md`
  Shipped behavior for existence-safe classification and Markdown state inspection.
- Modify: `docs/architecture/mcp-cli-parity.md`
  Shipped behavior for CLI/MCP doctor/preflight parity.
- Modify conditionally: `docs/architecture/completion-gate.md`, `DOCGRAPH.md`, `skills/using-docgraph/SKILL.md`
  Edit these only when the implementation changes hook behavior or durable
  operator guidance; otherwise leave them untouched.

---

## Task 1 — Existence-Safe Discovery Classifier

**Files:**
- Modify: `src/docgraph/discover.py`
- Modify: `tests/test_discover.py`

**Interfaces:**
- in: current `discover_docs`, `_under_roots`, `_matches_any`, `_excluded`, `_has_ignore_marker`
- out: shared classifier that applies path-only rules without reading the candidate file

**Steps:**

- [ ] **Step 1: Add failing classifier tests**

Add these tests near the discovery tests in `tests/test_discover.py`:

```python
def test_classify_doc_candidate_does_not_read_missing_included_file(tmp_path: Path) -> None:
    from docgraph.discover import classify_doc_candidate

    rel = Path("docs/missing.md")
    result = classify_doc_candidate(
        tmp_path,
        rel,
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        exclude=[],
        check_ignore_marker=True,
    )

    assert result.in_scope is True
    assert result.exists is False
    assert result.ignored is False
    assert result.excluded is False


def test_classify_doc_candidate_excludes_missing_archived_file(tmp_path: Path) -> None:
    from docgraph.discover import classify_doc_candidate

    result = classify_doc_candidate(
        tmp_path,
        Path("docs/_archive/old.md"),
        roots=["."],
        include=["*.md", "docs/**/*.md"],
        exclude=["docs/_archive/**"],
        check_ignore_marker=True,
    )

    assert result.in_scope is False
    assert result.exists is False
    assert result.excluded is True
```

- [ ] **Step 2: Run the failing classifier tests**

Run:

```bash
uv run pytest tests/test_discover.py -q -k 'classify_doc_candidate'
```

Expected: fails because `classify_doc_candidate` is not defined.

- [ ] **Step 3: Add classifier dataclass and helper**

In `src/docgraph/discover.py`, add this dataclass near the helper functions:

```python
@dataclass(frozen=True)
class DocCandidateClassification:
    path: Path
    in_scope: bool
    exists: bool
    included: bool
    excluded: bool
    ignored: bool
```

Add `from dataclasses import dataclass` at the top.

Add this helper below `_has_ignore_marker`:

```python
def classify_doc_candidate(
    repo_root: Path,
    rel: Path,
    *,
    roots: list[str],
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    check_ignore_marker: bool = True,
) -> DocCandidateClassification:
    include_patterns = _normalize_patterns(
        include if include is not None else ["**/*.md"], "include"
    )
    extra = set(_normalize_patterns(exclude or [], "exclude"))
    rel_posix = rel.as_posix()
    exists = (repo_root / rel).exists()
    under_roots = _under_roots(rel, roots)
    included = bool(include_patterns) and _matches_any(rel_posix, include_patterns)
    excluded = _excluded(rel, extra)
    ignored = False
    if check_ignore_marker and exists and under_roots and included and not excluded:
        ignored = _has_ignore_marker(repo_root / rel)
    return DocCandidateClassification(
        path=rel,
        in_scope=under_roots and included and not excluded and not ignored,
        exists=exists,
        included=included,
        excluded=excluded,
        ignored=ignored,
    )
```

- [ ] **Step 4: Refactor `discover_docs` to use the classifier**

Replace the list comprehension in `discover_docs` with an explicit loop:

```python
    if include is not None and not _normalize_patterns(include, "include"):
        return []

    out: list[Path] = []
    for rel in candidates:
        classification = classify_doc_candidate(
            repo_root,
            rel,
            roots=roots,
            include=include,
            exclude=exclude,
            check_ignore_marker=True,
        )
        if classification.in_scope:
            out.append(rel)
    return sorted(out)
```

Remove the local `include_patterns` and `extra` variables from `discover_docs`;
the classifier owns pattern normalization for this slice. The explicit empty
`include=[]` check preserves the current behavior where an empty include list
indexes nothing.

- [ ] **Step 5: Run discovery tests**

Run:

```bash
uv run pytest tests/test_discover.py -q
```

Expected: all `test_discover.py` tests pass.

- [ ] **Step 6: Commit**

```bash
git add src/docgraph/discover.py tests/test_discover.py
git commit -m "feat: add existence-safe doc discovery classifier"
```

---

## Task 2 — Markdown State Report Module

**Files:**
- Create: `src/docgraph/md_state.py`
- Create: `tests/test_md_state.py`

**Interfaces:**
- in: `Config`, `classify_doc_candidate`, Git `ls-files`
- out: typed `MarkdownStateReport` with findings, counts, blocking status, and exact actions

**Steps:**

- [ ] **Step 1: Write failing tracked-missing and untracked tests**

Create `tests/test_md_state.py`:

```python
from __future__ import annotations

from pathlib import Path

from docgraph.config import Config
from docgraph.md_state import inspect_markdown_state
from tests.conftest import git_run, make_git_repo


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def test_tracked_missing_markdown_reports_exact_git_action(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n", "docs/b.md": "# B\n"})
    (repo / "docs" / "a.md").unlink()

    report = inspect_markdown_state(repo, Config(roots=["docs"]))

    assert report.ok is False
    finding = report.findings[0]
    assert finding.type == "tracked_missing_from_worktree"
    assert finding.path == "docs/a.md"
    assert finding.severity == "error"
    assert finding.actions[0].argv == ["git", "add", "-u", "--", "docs/a.md"]
    assert finding.actions[0].mutates == "git_index"
    assert finding.actions[0].requires_confirmation is True


def test_untracked_markdown_is_advisory_and_does_not_block(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = inspect_markdown_state(repo, Config(roots=["docs"]))

    assert report.ok is True
    finding = report.findings[0]
    assert finding.type == "untracked_markdown_not_indexed"
    assert finding.path == "docs/new.md"
    assert finding.severity == "advisory"
    labels = [action.label for action in finding.actions]
    assert "Stage authored documentation" in labels
    assert "Ignore generated or scratch Markdown" in labels


def test_mixed_missing_and_untracked_reports_both_without_traceback(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "a.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = inspect_markdown_state(repo, Config(roots=["docs"]))

    assert {finding.type for finding in report.findings} == {
        "tracked_missing_from_worktree",
        "untracked_markdown_not_indexed",
    }
    assert report.counts["tracked_missing_from_worktree"] == 1
    assert report.counts["untracked_markdown_not_indexed"] == 1
```

- [ ] **Step 2: Run failing state tests**

Run:

```bash
uv run pytest tests/test_md_state.py -q
```

Expected: fails because `docgraph.md_state` does not exist.

- [ ] **Step 3: Implement typed state dataclasses**

Create `src/docgraph/md_state.py`:

```python
from __future__ import annotations

import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from docgraph.config import Config
from docgraph.discover import classify_doc_candidate
from docgraph.type_defs import JsonObject, JsonValue

MarkdownStateSeverity = Literal["error", "warning", "advisory"]
MarkdownStateMutation = Literal["git_index", "filesystem", "none"]


@dataclass(frozen=True)
class MarkdownStateAction:
    label: str
    argv: list[str]
    mutates: MarkdownStateMutation
    requires_confirmation: bool

    def to_json(self) -> JsonObject:
        return {
            "label": self.label,
            "argv": list(self.argv),
            "mutates": self.mutates,
            "requires_confirmation": self.requires_confirmation,
        }


@dataclass(frozen=True)
class MarkdownStateFinding:
    type: str
    path: str
    severity: MarkdownStateSeverity
    detail: str
    actions: list[MarkdownStateAction] = field(default_factory=list)
    proposed_path: str | None = None

    def to_json(self) -> JsonObject:
        payload: JsonObject = {
            "type": self.type,
            "path": self.path,
            "severity": self.severity,
            "detail": self.detail,
            "actions": [action.to_json() for action in self.actions],
        }
        if self.proposed_path is not None:
            payload["proposed_path"] = self.proposed_path
        return payload


@dataclass(frozen=True)
class MarkdownStateReport:
    ok: bool
    repo: str
    mode: str
    counts: dict[str, int]
    findings: list[MarkdownStateFinding]

    def to_json(self) -> JsonObject:
        return {
            "ok": self.ok,
            "repo": self.repo,
            "mode": self.mode,
            "counts": dict(self.counts),
            "findings": [finding.to_json() for finding in self.findings],
        }
```

- [ ] **Step 4: Implement Git listing and report construction**

Continue in `src/docgraph/md_state.py`:

```python
class MarkdownStateInspectionError(RuntimeError):
    """Raised when Markdown state cannot be inspected reliably."""


def _git_lines(repo_root: Path, args: list[str]) -> list[Path]:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "git command failed"
        raise MarkdownStateInspectionError(detail)
    return [Path(line) for line in result.stdout.splitlines() if line]


def _stage_deletion_action(path: str) -> MarkdownStateAction:
    return MarkdownStateAction(
        label="Stage this deletion",
        argv=["git", "add", "-u", "--", path],
        mutates="git_index",
        requires_confirmation=True,
    )


def _stage_authored_action(path: str) -> MarkdownStateAction:
    return MarkdownStateAction(
        label="Stage authored documentation",
        argv=["git", "add", "--", path],
        mutates="git_index",
        requires_confirmation=True,
    )


def _ignore_generated_action(path: str) -> MarkdownStateAction:
    return MarkdownStateAction(
        label="Ignore generated or scratch Markdown",
        argv=[],
        mutates="filesystem",
        requires_confirmation=True,
    )
```

Then implement `inspect_markdown_state`:

```python
def inspect_markdown_state(repo_root: Path, config: Config) -> MarkdownStateReport:
    findings: list[MarkdownStateFinding] = []
    if config.mode == "git":
        cached = _git_lines(repo_root, ["ls-files", "--cached"])
        untracked = _git_lines(repo_root, ["ls-files", "--others", "--exclude-standard"])
        for rel in cached:
            classification = classify_doc_candidate(
                repo_root,
                rel,
                roots=config.roots,
                include=config.include,
                exclude=config.exclude,
                check_ignore_marker=True,
            )
            if classification.in_scope and not classification.exists:
                path = rel.as_posix()
                findings.append(
                    MarkdownStateFinding(
                        type="tracked_missing_from_worktree",
                        path=path,
                        severity="error",
                        detail=(
                            "tracked in Git but missing from the worktree; "
                            "stage the deletion before docgraph indexes"
                        ),
                        actions=[_stage_deletion_action(path)],
                    )
                )
        for rel in untracked:
            classification = classify_doc_candidate(
                repo_root,
                rel,
                roots=config.roots,
                include=config.include,
                exclude=config.exclude,
                check_ignore_marker=True,
            )
            if classification.in_scope:
                path = rel.as_posix()
                findings.append(
                    MarkdownStateFinding(
                        type="untracked_markdown_not_indexed",
                        path=path,
                        severity="advisory",
                        detail=(
                            "untracked Markdown is not indexed in git mode; "
                            "stage it if authored, otherwise ignore or exclude it"
                        ),
                        actions=[_stage_authored_action(path), _ignore_generated_action(path)],
                    )
                )
    findings.extend(_misplaced_superpowers_findings(repo_root, config))
    counts = Counter(finding.type for finding in findings)
    ok = not any(finding.severity == "error" for finding in findings)
    return MarkdownStateReport(
        ok=ok,
        repo=str(repo_root),
        mode=config.mode,
        counts=dict(counts),
        findings=findings,
    )
```

- [ ] **Step 5: Add misplaced Superpowers findings and non-Git test**

Add tests:

```python
def test_misplaced_superpowers_doc_reports_canonical_target(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/foo.md": "# Foo\n"})

    report = inspect_markdown_state(repo, Config(roots=["docs"], mode="git"))

    finding = next(item for item in report.findings if item.type == "misplaced_superpowers_doc")
    assert finding.path == "docs/superpowers/plans/foo.md"
    assert finding.proposed_path == "docs/plans/foo.md"
    assert finding.severity == "error"
    assert finding.actions[0].argv == [
        "git",
        "mv",
        "--",
        "docs/superpowers/plans/foo.md",
        "docs/plans/foo.md",
    ]


def test_filesystem_mode_skips_git_specific_findings(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "a.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = inspect_markdown_state(repo, Config(roots=["docs"], mode="filesystem"))

    assert report.ok is True
    assert report.findings == []
```

Add helper:

```python
def _misplaced_superpowers_findings(
    repo_root: Path, config: Config
) -> list[MarkdownStateFinding]:
    findings: list[MarkdownStateFinding] = []
    base = repo_root / "docs" / "superpowers"
    if not base.exists():
        return findings
    for path in sorted(base.rglob("*.md")):
        rel = path.relative_to(repo_root).as_posix()
        proposed = rel.replace("docs/superpowers/", "docs/", 1)
        classification = classify_doc_candidate(
            repo_root,
            Path(rel),
            roots=config.roots,
            include=config.include,
            exclude=config.exclude,
            check_ignore_marker=True,
        )
        if not classification.in_scope:
            continue
        findings.append(
            MarkdownStateFinding(
                type="misplaced_superpowers_doc",
                path=rel,
                severity="error",
                detail=f"non-canonical docs/superpowers path; move to {proposed}",
                proposed_path=proposed,
                actions=[
                    MarkdownStateAction(
                        label="Move to canonical docs folder",
                        argv=["git", "mv", "--", rel, proposed],
                        mutates="filesystem",
                        requires_confirmation=True,
                    )
                ],
            )
        )
    return findings
```

- [ ] **Step 6: Run module tests**

Run:

```bash
uv run pytest tests/test_md_state.py tests/test_discover.py -q
```

Expected: all selected tests pass.

- [ ] **Step 7: Commit**

```bash
git add src/docgraph/md_state.py tests/test_md_state.py
git commit -m "feat: inspect markdown worktree state"
```

---

## Task 3 — CLI Doctor And Blocking Preflight

**Files:**
- Modify: `src/docgraph/cli.py`
- Modify: `tests/test_cli.py`

**Interfaces:**
- in: `inspect_markdown_state`, `MarkdownStateReport`, `MarkdownStateInspectionError`
- out: `docgraph doctor md`, blocked-preflight envelope for `check --json`, and clean CLI errors for `check`, `status`, `reindex`

**Steps:**

- [ ] **Step 1: Write failing CLI tests**

Add to `tests/test_cli.py`:

```python
def test_check_tracked_missing_markdown_reports_preflight_error(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "a.md").unlink()

    result = runner.invoke(app, ["check", "--strict", "--repo", str(repo)])

    assert result.exit_code == 1
    assert "Markdown worktree state blocks docgraph indexing" in result.output
    assert "git add -u -- docs/a.md" in result.output
    assert "Traceback" not in result.output


def test_check_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "a.md").unlink()

    result = runner.invoke(app, ["check", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["error"] == "markdown_state_blocked"
    assert payload["markdown_state"]["counts"] == {"tracked_missing_from_worktree": 1}
```

- [ ] **Step 2: Write failing doctor tests**

Add to `tests/test_cli.py`:

```python
def test_doctor_md_json_reports_misplaced_superpowers_doc(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/plans/foo.md": "# Foo\n"})

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    payload = json.loads(result.output)
    finding = payload["findings"][0]
    assert finding["type"] == "misplaced_superpowers_doc"
    assert finding["path"] == "docs/superpowers/plans/foo.md"
    assert finding["proposed_path"] == "docs/plans/foo.md"


def test_doctor_md_advisory_only_exits_zero(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--repo", str(repo)])

    assert result.exit_code == 0
    assert "untracked Markdown is not indexed" in result.output
    assert "if this is authored documentation" in result.output
```

- [ ] **Step 3: Run failing CLI tests**

Run:

```bash
uv run pytest tests/test_cli.py -q -k 'tracked_missing_markdown or doctor_md'
```

Expected: fails because CLI wiring does not exist.

- [ ] **Step 4: Add CLI doctor app and render helpers**

In `src/docgraph/cli.py`, add `doctor_app` next to the other Typer groups and register it:

```python
doctor_app = typer.Typer(help="Read-only diagnostics for docgraph-managed files.")
app.add_typer(doctor_app, name="doctor")
```

Import from `docgraph.md_state`:

```python
from docgraph.md_state import (
    MarkdownStateInspectionError,
    MarkdownStateReport,
    inspect_markdown_state,
)
```

Add helpers near `_echo_json`:

```python
def _markdown_state_blocked_payload(report: MarkdownStateReport) -> JsonObject:
    return {
        "ok": False,
        "error": "markdown_state_blocked",
        "message": "Markdown worktree state blocks docgraph indexing",
        "markdown_state": report.to_json(),
    }


def _markdown_state_text(report: MarkdownStateReport) -> str:
    lines = ["Markdown worktree state blocks docgraph indexing", ""]
    for finding in report.findings:
        if finding.severity != "error":
            continue
        lines.append(f"{finding.path}: {finding.detail}")
        for action in finding.actions:
            if action.argv:
                lines.append("Suggested next command:")
                lines.append("  " + " ".join(action.argv))
        lines.append("")
    return "\n".join(lines).rstrip()
```

- [ ] **Step 5: Add preflight helper**

Add:

```python
def _preflight_markdown_state(
    repo_root: Path,
    cfg: Config,
    *,
    json_output: bool,
    output: Path | None = None,
) -> None:
    if cfg.mode != "git":
        return
    try:
        report = inspect_markdown_state(repo_root, cfg)
    except MarkdownStateInspectionError as exc:
        _fail(f"markdown state inspection failed: {exc}", code=2)
    if report.ok:
        return
    payload = _markdown_state_blocked_payload(report)
    if output is not None:
        output.write_text(_json.dumps(payload, indent=2), encoding="utf-8")
    if json_output:
        _echo_json(payload)
    else:
        typer.echo(_markdown_state_text(report), err=True)
    raise typer.Exit(code=1)
```

- [ ] **Step 6: Call preflight from `check`, `status`, and Git-mode `reindex`**

In `check`, resolve repo/config before `_load`:

```python
    repo_root = _resolve_repo(repo)
    cfg = load_config(repo_root)
    _preflight_markdown_state(repo_root, cfg, json_output=json_output, output=output)
```

Replace the issue-loading call with the resolved repo:

```python
    issues = list_issues(
        _load(repo_root, semantic=False, reference_edges=want_orphan, cache=True),
        types=effective_types,
    )
```

In `status`, load config once and call:

```python
        repo_root = _resolve_repo(repo)
        cfg = _load_config(repo_root)
        _preflight_markdown_state(repo_root, cfg, json_output=True)
        idx = _build_index(repo_root, cfg, db, semantic=False)
```

In `reindex`, call preflight only when `health` is false, because `health=True` uses filesystem mode for the final build:

```python
        cfg = load_config(repo_root)
        if not health:
            _preflight_markdown_state(repo_root, cfg, json_output=True)
```

- [ ] **Step 7: Add doctor command**

Add:

```python
@doctor_app.command("md")
def doctor_md(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    repo_root = _resolve_repo(repo)
    try:
        report = inspect_markdown_state(repo_root, load_config(repo_root))
    except MarkdownStateInspectionError as exc:
        _fail(f"markdown state inspection failed: {exc}", code=2)
    payload = report.to_json()
    if json_output:
        _echo_json(payload)
    else:
        if report.findings:
            for finding in report.findings:
                typer.echo(f"{finding.severity.upper()} {finding.type} {finding.path} {finding.detail}")
                for action in finding.actions:
                    if action.argv:
                        typer.echo("  " + " ".join(action.argv))
        else:
            typer.echo("ok")
    if not report.ok:
        raise typer.Exit(code=1)
```

Use ruff to wrap the long `typer.echo` line after implementation.

- [ ] **Step 8: Add `check --json --output` test**

Add:

```python
def test_check_json_output_writes_markdown_state_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "a.md").unlink()
    out = tmp_path / "report.json"

    result = runner.invoke(app, ["check", "--json", "--output", str(out), "--repo", str(repo)])

    assert result.exit_code == 1
    assert json.loads(result.output)["error"] == "markdown_state_blocked"
    assert json.loads(out.read_text(encoding="utf-8"))["error"] == "markdown_state_blocked"
```

- [ ] **Step 9: Run CLI tests**

Run:

```bash
uv run pytest tests/test_cli.py -q -k 'tracked_missing_markdown or doctor_md or markdown_state_envelope'
```

Expected: selected CLI tests pass.

- [ ] **Step 10: Commit**

```bash
git add src/docgraph/cli.py tests/test_cli.py
git commit -m "feat: add markdown doctor cli preflight"
```

---

## Task 4 — MCP And Server Preflight Parity

**Files:**
- Modify: `src/docgraph/server.py`
- Modify: `tests/test_server.py`

**Interfaces:**
- in: `inspect_markdown_state`, `MarkdownStateReport`
- out: structured Markdown-state objects from MCP check/status/reindex and clean server refresh handling

**Steps:**

- [ ] **Step 1: Write failing MCP tests**

Add to `tests/test_server.py`:

```python
def test_mcp_check_tracked_missing_markdown_returns_structured_error(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "a.md").unlink()
    tools = build_tools(repo, preflight=False)

    result = tools.check(strict=True)

    assert result["ok"] is False
    assert result["error"] == "markdown_state_blocked"
    markdown_state = json_object(result["markdown_state"])
    assert markdown_state["counts"] == {"tracked_missing_from_worktree": 1}


def test_mcp_reindex_tracked_missing_markdown_returns_structured_error(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path, {"docs/a.md": "# A\n"})
    tools = build_tools(repo)
    (repo / "docs" / "a.md").unlink()

    result = tools.reindex()

    assert result["ok"] is False
    assert result["error"] == "markdown_state_blocked"


def test_mcp_doctor_md_reports_misplaced_superpowers_doc(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path, {"docs/superpowers/plans/foo.md": "# Foo\n"})
    tools = build_tools(repo, preflight=False)

    result = tools.doctor_md()

    assert result["ok"] is False
    findings = json_list(result["findings"])
    finding = json_object(findings[0])
    assert finding["type"] == "misplaced_superpowers_doc"
    assert finding["path"] == "docs/superpowers/plans/foo.md"
    assert finding["proposed_path"] == "docs/plans/foo.md"
```

The `preflight=False` constructor flag does not exist yet; this test drives the smallest test seam for a server object that can be created before simulating the broken worktree.

- [ ] **Step 2: Run failing MCP tests**

Run:

```bash
uv run pytest tests/test_server.py -q -k 'tracked_missing_markdown_returns_structured_error'
```

Expected: fails because `preflight` is not a valid `build_tools` parameter or because the methods traceback.

- [ ] **Step 3: Add server Markdown-state helpers**

In `src/docgraph/server.py`, import:

```python
from docgraph.md_state import MarkdownStateInspectionError, MarkdownStateReport, inspect_markdown_state
```

Add helpers near `_as_mcp_object`:

```python
def _markdown_state_blocked_payload(report: MarkdownStateReport) -> McpObject:
    return {
        "ok": False,
        "error": "markdown_state_blocked",
        "message": "Markdown worktree state blocks docgraph indexing",
        "markdown_state": cast(McpObject, report.to_json()),
    }


def _markdown_state_preflight(repo: Path, cfg: Config) -> McpObject | None:
    if cfg.mode != "git":
        return None
    try:
        report = inspect_markdown_state(repo, cfg)
    except MarkdownStateInspectionError as exc:
        return {
            "ok": False,
            "error": "markdown_state_inspection_failed",
            "message": str(exc),
        }
    if report.ok:
        return None
    return _markdown_state_blocked_payload(report)
```

- [ ] **Step 4: Add preflight to `build_tools`**

Change signature:

```python
def build_tools(repo: Path, *, semantic: bool = False, preflight: bool = True) -> Tools:
```

Before `build_index`, add:

```python
    if preflight:
        blocked = _markdown_state_preflight(repo, cfg)
        if blocked is not None:
            raise ValueError(json.dumps(blocked))
```

Keep `preflight=False` only for tests that need to instantiate a tool object before breaking the worktree.

- [ ] **Step 5: Guard `Tools` refresh paths**

Add a private method on `Tools`:

```python
    def _markdown_state_blocked(self) -> McpObject | None:
        return _markdown_state_preflight(self.repo, self.index.config)
```

At the beginning of `status`, `check`, and `reindex`, call it and return the payload when present:

```python
        blocked = self._markdown_state_blocked()
        if blocked is not None:
            return blocked
```

For `_ensure_fresh` and `_ensure_graph_fresh`, call `_markdown_state_preflight` before `build_index` and raise `RuntimeError(json.dumps(blocked))` if blocked. This avoids raw file-read tracebacks for search/show/graph refresh paths even though those tool return types are not all object-shaped.

- [ ] **Step 6: Add MCP tool surface for doctor**

Add a `Tools.doctor_md` method:

```python
    def doctor_md(self) -> McpObject:
        return cast(McpObject, inspect_markdown_state(self.repo, self.index.config).to_json())
```

Register a `docgraph_doctor_md` MCP tool in `build_server`:

```python
    @mcp.tool()
    def docgraph_doctor_md(repo: str | None = None) -> McpObject:
        """Read-only Markdown worktree diagnostics."""
        return lazy_tools.get(repo).doctor_md()
```

Add `"docgraph_doctor_md"` to `CANONICAL_MCP_TOOLS` in
`tests/test_server.py` and to the callable assertion tuple in
`src/docgraph/server.py`.

- [ ] **Step 7: Run server tests**

Run:

```bash
uv run pytest tests/test_server.py -q -k 'tracked_missing_markdown_returns_structured_error or mcp_doctor_md or CANONICAL_MCP_TOOLS'
```

Expected: selected server tests pass.

- [ ] **Step 8: Commit**

```bash
git add src/docgraph/server.py tests/test_server.py
git commit -m "feat: return markdown state errors from mcp"
```

---

## Task 5 — Index Health And Discovery Drift Guard

**Files:**
- Modify: `src/docgraph/index_health.py`
- Modify: `tests/test_index_health.py`

**Interfaces:**
- in: shared discovery classifier from Task 1
- out: index health still reports cleanup findings while using the same path rules as `doctor md`

**Steps:**

- [ ] **Step 1: Add regression test for classifier agreement**

Add to `tests/test_index_health.py`:

```python
def test_index_health_uses_discovery_classifier_for_misplaced_superpowers_doc(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/index.md": "# Index\n\n[move](superpowers/plans/move.md)\n",
            "docs/superpowers/plans/move.md": "# Move\n",
            "docs/handoff/live.md": "# Handoff\n",
        },
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/index.md"])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    misplaced = _findings_of_type("misplaced_superpowers_doc", report.findings)
    assert [finding.path for finding in misplaced] == ["docs/superpowers/plans/move.md"]
    assert "docs/handoff/live.md" not in _finding_paths("misplaced_superpowers_doc", report.findings)
```

- [ ] **Step 2: Run failing/confirming index health test**

Run:

```bash
uv run pytest tests/test_index_health.py -q -k 'discovery_classifier_for_misplaced'
```

Expected: may pass before refactor if behavior already matches; keep it as a regression.

- [ ] **Step 3: Refactor index health imports**

In `src/docgraph/index_health.py`, stop importing private `_under_roots`, `_matches_any`, and `_excluded` for any logic now covered by `classify_doc_candidate`. Keep imports that are still necessary for unrelated health checks.

Where `_safe_discover_docs` or misplaced-doc logic repeats path filtering, call `classify_doc_candidate` instead. The intended pattern is:

```python
classification = classify_doc_candidate(
    repo_root,
    Path(path),
    roots=config.roots,
    include=config.include,
    exclude=config.exclude,
    check_ignore_marker=True,
)
if not classification.in_scope:
    continue
```

- [ ] **Step 4: Run index health tests**

Run:

```bash
uv run pytest tests/test_index_health.py -q
```

Expected: all index health tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/index_health.py tests/test_index_health.py
git commit -m "refactor: share markdown discovery classification"
```

---

## Task 6 — Architecture And Workflow Documentation

**Files:**
- Modify: `docs/architecture/discovery-indexing.md`
- Modify: `docs/architecture/mcp-cli-parity.md`
- Modify if behavior changes: `docs/architecture/completion-gate.md`
- Modify if operator guidance changes: `DOCGRAPH.md`, `skills/using-docgraph/SKILL.md`

**Interfaces:**
- in: implemented behavior from Tasks 1-5
- out: architecture docs describe shipped behavior, not planned behavior

**Steps:**

- [ ] **Step 1: Update discovery architecture after tests pass**

In `docs/architecture/discovery-indexing.md`, add a short section after “What is indexed”:

```markdown
- **Markdown state preflight.** Git-mode index builds run an existence-safe
  Markdown state preflight before reading candidate files. The preflight uses the
  same roots/include/exclude/hard-exclude/ignore-marker classifier as normal
  discovery, but it can classify tracked paths that are missing from the worktree
  without opening them. Blocking findings such as
  `tracked_missing_from_worktree` return exact per-file Git actions; advisory
  findings such as `untracked_markdown_not_indexed` explain why new authored docs
  are not searchable until staged. `docgraph doctor md` exposes the same report
  proactively and also flags non-canonical `docs/superpowers/**` Markdown.
```

Update the Evidence block to include `src/docgraph/md_state.py` and `tests/test_md_state.py`.

- [ ] **Step 2: Update MCP/CLI parity docs**

Update `docs/architecture/mcp-cli-parity.md` with:

```markdown
Markdown-state failures use the same structured shape on CLI JSON paths and MCP
object-returning tools: `{ok:false, error:"markdown_state_blocked", message,
markdown_state}`. CLI text renders the exact same actions for humans. MCP check,
status, reindex, and doctor-md return the structured object rather than
surfacing raw file-read tracebacks when Git-tracked Markdown is missing from the
worktree.
```

Update the Evidence block with the exact tests added in Task 4.

- [ ] **Step 3: Update completion-gate docs only if hooks changed**

If no hook behavior changed, do not edit `docs/architecture/completion-gate.md`.

If a hook was added or changed during implementation, add a short bullet describing only the shipped hook behavior and add tests/evidence.

- [ ] **Step 4: Update operator guidance only if user-facing workflow changed**

If implementation adds durable workflow guidance beyond CLI help, update `DOCGRAPH.md` or `skills/using-docgraph/SKILL.md` with one concise bullet telling agents to run:

```bash
docgraph doctor md --repo .
```

before diagnosing Markdown/Git state manually. Do not copy implementation internals into the skill.

- [ ] **Step 5: Run doc checks**

Run:

```bash
git diff --check
```

Expected: no whitespace errors.

- [ ] **Step 6: Commit**

```bash
git add docs/architecture/discovery-indexing.md docs/architecture/mcp-cli-parity.md docs/architecture/completion-gate.md DOCGRAPH.md skills/using-docgraph/SKILL.md
git diff --cached --name-only
git commit -m "docs: document markdown state preflight"
```

Before committing, remove any unchanged paths from `git add` if they were not edited.

---

## Task 7 — Full Verification And Cleanup

**Files:**
- Reference: all files touched in Tasks 1-6

**Interfaces:**
- in: completed implementation and docs
- out: verified branch ready for review or merge

**Steps:**

- [ ] **Step 1: Run focused tests**

Run:

```bash
uv run pytest tests/test_md_state.py tests/test_discover.py tests/test_index_health.py tests/test_cli.py tests/test_server.py -q
```

Expected: all selected tests pass.

- [ ] **Step 2: Run lint and format checks**

Run:

```bash
uv run ruff check .
uv run ruff format --check .
```

Expected: both commands exit 0.

- [ ] **Step 3: Run typecheck**

Run:

```bash
uv run basedpyright --threads
```

Expected: exits 0.

- [ ] **Step 4: Run full tests**

Run:

```bash
uv run pytest -q
```

Expected: full suite passes; existing semantic-env-gated skips are acceptable only if they match the current repo baseline.

- [ ] **Step 5: Run docgraph strict check**

Run the MCP tool if available, or CLI fallback:

```bash
uv run docgraph check --strict --summary --repo .
```

Expected: strict check exits 0 and reports no blocking issues.

- [ ] **Step 6: Inspect status and commit verification notes if needed**

Run:

```bash
git status --porcelain
```

Expected: clean after all commits. If verification updated generated files or docs, inspect the diff, commit only intentional changes, and rerun the relevant verification.

---

## Self-Review

- **Spec coverage:** The plan covers existence-safe classification, tracked-missing preflight, `doctor md`, untracked advisories, misplaced `docs/superpowers/**`, exact structured actions, CLI JSON/text contracts, MCP/server parity, non-Git behavior, architecture docs, and final verification.
- **Placeholder scan:** No placeholder values are intentionally left for implementers; optional docs are explicitly conditional on actual behavior.
- **Type consistency:** The plan uses `MarkdownStateAction`, `MarkdownStateFinding`, `MarkdownStateReport`, and `MarkdownStateInspectionError` consistently across module, CLI, and server tasks.
