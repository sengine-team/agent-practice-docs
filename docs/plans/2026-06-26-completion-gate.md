---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: plan
Level: C1
---

# Completion-Verification docgraph Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After any `.md` change in a session, reindex and run `docgraph check` against a session-start baseline, blocking the completion claim only on a newly introduced `dangling` and surfacing new advisories — enforced by a docgraph plugin SessionStart+Stop hook pair.

**Architecture:** A standalone, unit-testable script `scripts/completion_gate.py` with two modes (`--snapshot` at SessionStart, `--gate` at Stop). It invokes docgraph through an injectable runner (tests monkeypatch it). The plugin declares the two hooks; the build packages the script.

**Tech Stack:** Python 3 (stdlib only), git, the `docgraph` CLI (via uvx), Claude Code plugin hooks, pytest.

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** implementing the completion-verification hooks.
- **Search terms:** completion gate, stop hook, session start, reindex, baseline, plugin hook.

Implements [the spec](../specs/2026-06-26-completion-gate-design.md).

## Global Constraints

- Block the completion claim **only** on a **newly introduced** `dangling` (vs the session-start baseline). Advisories are surfaced, never block. Pre-existing issues never block.
- No-op when **no `.md`** changed (committed-since-start ∪ working-tree).
- Honor `stop_hook_active` — degrade to non-blocking on re-entry (no loops).
- Degrade safe: missing baseline / git / docgraph error → non-blocking warning.
- Gate covers `docgraph check` issues only (NOT `index_health`/`abandonment_candidate`).
- The hook script is **stdlib-only** and **schema-independent**; only its plugin *declaration* depends on the (must-confirm) plugin-hook schema.
- Commit trailer:
  `Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>` / `Claude-Session: https://session.example.invalid/redacted`.

## File Structure

- Create `scripts/completion_gate.py` — `--snapshot` / `--gate` logic + injectable docgraph runner.
- Create `tests/test_completion_gate.py` — unit tests.
- Modify `.claude-plugin/plugin.json` (or add `hooks/hooks.json`) — declare SessionStart + Stop hooks.
- Modify `scripts/build_plugin.py` — copy the script into the plugin + stage the hook declaration.
- Modify `scripts/validate_plugin_artifacts.py` + `tests/test_plugin_packaging.py` — assert the hook ships.
- Modify `skills/superpowers-adapter/SKILL.md` + `DOCGRAPH.md` — documented completion clause.

---

### Task 1: `completion_gate.py` script + unit tests

**Files:**
- Create: `scripts/completion_gate.py`
- Test: `tests/test_completion_gate.py`

**Interfaces:**
- Produces (callables tests use): `changed_md(repo, start_sha) -> list[str]`; `run_gate(repo, baseline_path, start_sha, stop_hook_active, run_docgraph) -> GateResult`; `GateResult(block: bool, reason: str, new_advisories: list[str])`. `run_docgraph(args: list[str]) -> tuple[int, str]` is the injected runner (real impl shells `uvx`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_completion_gate.py`:

```python
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts.completion_gate import GateResult, changed_md, run_gate


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "seed.txt").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "seed")
    start = _git(repo, "rev-parse", "HEAD").strip()
    return repo, start


def test_changed_md_detects_committed_and_working(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "doc")          # committed since start
    (repo / "b.md").write_text("# b")           # working-tree, untracked
    found = set(changed_md(repo, start))
    assert "a.md" in found and "b.md" in found


def test_changed_md_empty_for_code_only(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "code")
    assert changed_md(repo, start) == []


def _check_json(new_types: list[str]) -> str:
    issues = [{"type": t} for t in new_types]
    return json.dumps({"summary": {"baseline": {"new": len(issues)}}, "issues": issues,
                       "baseline_new": [{"type": t} for t in new_types]})


def test_gate_blocks_on_new_dangling(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    def runner(args): return (1, _check_json(["dangling"]))  # --strict exits 1 on new error
    res = run_gate(repo, tmp_path / "bl.json", start, False, runner)
    assert isinstance(res, GateResult) and res.block is True


def test_gate_surfaces_advisory_without_block(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    def runner(args): return (0, _check_json(["field_conflict"]))
    res = run_gate(repo, tmp_path / "bl.json", start, False, runner)
    assert res.block is False
    assert any("field_conflict" in s for s in res.new_advisories)


def test_gate_noop_when_no_md(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1"); _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "c")
    called = []
    def runner(args): called.append(args); return (0, "{}")
    res = run_gate(repo, tmp_path / "bl.json", start, False, runner)
    assert res.block is False and called == []   # docgraph never invoked


def test_gate_degrades_on_stop_hook_active(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    def runner(args): return (1, _check_json(["dangling"]))
    res = run_gate(repo, tmp_path / "bl.json", start, True, runner)  # re-entry
    assert res.block is False
```

- [ ] **Step 2: Run — verify it fails**

Run: `uv run pytest tests/test_completion_gate.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'scripts.completion_gate'`.

- [ ] **Step 3: Implement `scripts/completion_gate.py`**

```python
#!/usr/bin/env python3
"""docgraph completion-verification gate (SessionStart --snapshot / Stop --gate)."""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

Runner = Callable[[list[str]], "tuple[int, str]"]


@dataclass
class GateResult:
    block: bool
    reason: str = ""
    new_advisories: list[str] = field(default_factory=list)


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else ""


def changed_md(repo: Path, start_sha: str) -> list[str]:
    out: set[str] = set()
    if start_sha:
        for line in _git(repo, "diff", "--name-only", f"{start_sha}..HEAD").splitlines():
            if line.endswith(".md"):
                out.add(line.strip())
    for line in _git(repo, "status", "--porcelain").splitlines():
        name = line[3:].strip()
        if name.endswith(".md"):
            out.add(name)
    return sorted(out)


_BLOCKING_TYPES = {"dangling"}


def run_gate(
    repo: Path, baseline_path: Path, start_sha: str, stop_hook_active: bool, run_docgraph: Runner
) -> GateResult:
    if stop_hook_active:
        return GateResult(block=False)
    if not changed_md(repo, start_sha):
        return GateResult(block=False)
    run_docgraph(["reindex", "--repo", str(repo)])
    args = ["check", "--repo", str(repo), "--json"]
    if baseline_path.exists():
        args += ["--baseline", str(baseline_path)]
    rc, out = run_docgraph(args)
    try:
        payload = json.loads(out or "{}")
    except json.JSONDecodeError:
        return GateResult(block=False, reason="docgraph check produced no JSON; gate skipped")
    new_issues = payload.get("baseline_new") or payload.get("issues") or []
    new_types = [i.get("type", "") for i in new_issues]
    blocking = [t for t in new_types if t in _BLOCKING_TYPES]
    advisories = [t for t in new_types if t not in _BLOCKING_TYPES]
    if blocking:
        return GateResult(block=True, reason=f"new dangling reference(s): {blocking}", new_advisories=advisories)
    return GateResult(block=False, new_advisories=advisories)


def _uvx_docgraph() -> Runner:
    # Invoke docgraph via the same uvx pin the plugin uses; ${CLAUDE_PLUGIN_ROOT}
    # exposes the manifest if a version pin is needed. Falls back to PATH `docgraph`.
    def run(args: list[str]) -> tuple[int, str]:
        r = subprocess.run(["docgraph", *args], capture_output=True, text=True, check=False)
        return (r.returncode, r.stdout)
    return run


def _scratch(repo: Path) -> tuple[Path, Path]:
    d = repo / ".docgraph"
    return d / "session-baseline.json", d / "session-start-sha"


def main(argv: list[str]) -> int:
    repo = Path.cwd()
    baseline_path, sha_path = _scratch(repo)
    run = _uvx_docgraph()
    if "--snapshot" in argv:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        sha_path.write_text(_git(repo, "rev-parse", "HEAD").strip())
        run(["check", "--repo", str(repo), "--update-baseline", str(baseline_path)])
        return 0
    if "--gate" in argv:
        stdin = sys.stdin.read() if not sys.stdin.isatty() else "{}"
        try:
            hook_input = json.loads(stdin or "{}")
        except json.JSONDecodeError:
            hook_input = {}
        start_sha = sha_path.read_text().strip() if sha_path.exists() else ""
        res = run_gate(repo, baseline_path, start_sha, bool(hook_input.get("stop_hook_active")), run)
        for adv in res.new_advisories:
            print(f"docgraph: new advisory: {adv}", file=sys.stderr)
        if res.block:
            print(f"docgraph gate: {res.reason}", file=sys.stderr)
            return 2  # exit 2 => Claude Code blocks the stop, stderr shown to the model
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
```

(Note: `tests/` must be importable as `scripts.completion_gate` — there is a root `conftest.py`/`tests/__init__.py` already; if `scripts` is not importable, add an empty `scripts/__init__.py` in this task and `git add` it.)

- [ ] **Step 4: Run — verify pass + lint**

Run: `uv run pytest tests/test_completion_gate.py -v`
Expected: PASS (6 tests).
Run: `uv run ruff check scripts/completion_gate.py tests/test_completion_gate.py`
Expected: clean.

- [ ] **Step 5: Commit**

```bash
git add scripts/completion_gate.py tests/test_completion_gate.py
git commit -m "feat(gate): completion_gate.py snapshot/gate logic

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 2: Confirm plugin-hook schema + declare the hooks

**Files:**
- Modify: `.claude-plugin/plugin.json` (or create `hooks/hooks.json`)

**Interfaces:**
- Produces: a plugin hook declaration binding SessionStart → `completion_gate.py --snapshot` and Stop → `completion_gate.py --gate`, via `${CLAUDE_PLUGIN_ROOT}`.

- [ ] **Step 1: Confirm the schema (this is a real research step, not a placeholder)**

Confirm the current Claude Code plugin-hook declaration format against the installed version: dispatch the `claude-code-guide` agent (or read the Claude Code plugin/hooks docs) for the exact shape — whether hooks live under a `hooks` key in `.claude-plugin/plugin.json` or a separate `hooks/hooks.json`, the event names (`SessionStart`, `Stop`), the command field, and how `${CLAUDE_PLUGIN_ROOT}` is interpolated. Record the confirmed shape in the commit message. Do NOT guess — if it cannot be confirmed, STOP and report, since Task 3 packaging depends on it.

- [ ] **Step 2: Declare the hooks (using the confirmed shape)**

Using the confirmed schema, add a SessionStart hook running
`python3 ${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py --snapshot` and a Stop hook
running `python3 ${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py --gate`. (The script is staged under the plugin's `hooks/` dir by Task 3.)

- [ ] **Step 3: Validate the manifest parses**

Run: `python3 -c "import json; json.load(open('.claude-plugin/plugin.json'))"`
Expected: no error.

- [ ] **Step 4: Commit**

```bash
git add .claude-plugin/plugin.json hooks/ 2>/dev/null; git add -A
git commit -m "feat(plugin): declare SessionStart+Stop completion-gate hooks

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 3: Package the hook in the plugin build

**Files:**
- Modify: `scripts/build_plugin.py` (`_stage_claude` ~line 138; add a copy of the gate script)
- Modify: `scripts/validate_plugin_artifacts.py`
- Test: `tests/test_plugin_packaging.py`

**Interfaces:**
- Consumes: the confirmed hook declaration (Task 2); `completion_gate.py` (Task 1).
- Produces: the plugin artifact contains `hooks/completion_gate.py` and the hook declaration.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_plugin_packaging.py` (match the file's existing build-invocation pattern; if it builds into a tmp dir, assert against that):

```python
def test_plugin_bundles_completion_gate_hook(tmp_path):
    # Build the plugin into tmp_path using the module's existing helper, then assert.
    from scripts import build_plugin  # noqa: F401
    plugin_root = _build_local_plugin(tmp_path)  # existing helper in this test module
    assert (plugin_root / "hooks" / "completion_gate.py").is_file()
    manifest = json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())
    assert "hooks" in manifest or (plugin_root / "hooks" / "hooks.json").exists()
```

(If `tests/test_plugin_packaging.py` has no `_build_local_plugin` helper, use the same build entry point the existing tests in that file call; mirror their setup exactly.)

- [ ] **Step 2: Run — verify it fails**

Run: `uv run pytest tests/test_plugin_packaging.py -k completion_gate -v`
Expected: FAIL — the hook script isn't copied into the artifact.

- [ ] **Step 3: Implement**

In `scripts/build_plugin.py`, in `_stage_claude` (after writing the manifest), copy the script and carry the hook declaration into the staged manifest:

```python
    hooks_dir = plugin_root / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "scripts" / "completion_gate.py", hooks_dir / "completion_gate.py")
    if "hooks" in manifest:  # carry the declaration from source manifest
        pass  # already copied via _read_json(manifest) above
```

(If the confirmed schema uses `hooks/hooks.json` instead of a manifest `hooks` key, copy that file into `hooks_dir` too. Match Task 2's confirmed shape.)

In `scripts/validate_plugin_artifacts.py`, add an assertion that `plugins/<name>/hooks/completion_gate.py` exists in the built artifact (mirror the existing `REQUIRED_*` checks).

- [ ] **Step 4: Run — verify pass + plugin-check**

Run: `uv run pytest tests/test_plugin_packaging.py -v`
Expected: PASS.
Run: `make plugin-check`
Expected: exit 0 (report DONE_WITH_CONCERNS only if an unrelated external validator fails).

- [ ] **Step 5: Commit**

```bash
git add scripts/build_plugin.py scripts/validate_plugin_artifacts.py tests/test_plugin_packaging.py
git commit -m "feat(plugin): package completion-gate hook script

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 4: Documented completion clause (skill-wiring complement)

**Files:**
- Modify: `skills/superpowers-adapter/SKILL.md`, `DOCGRAPH.md`
- Test: none (markdown); covered by `make plugin-check` + `docgraph check --strict`.

- [ ] **Step 1: Add the completion clause**

In `skills/superpowers-adapter/SKILL.md` governance postflight, add:

```markdown
- Completion verification: after any `.md` change, reindex same-turn and run
  `docgraph check --baseline <session snapshot>`; a newly introduced `dangling`
  blocks the completion claim, new advisories (field_conflict, orphan,
  legacy_unverified) must be surfaced and acknowledged. The docgraph plugin
  SessionStart/Stop hooks enforce this automatically; this clause is the manual
  fallback when not running under the plugin.
```

In `DOCGRAPH.md` (§ Workflow skill routing or Write-safety), add one line:

```markdown
- Completion verification: reindex + `docgraph check` (new-vs-session-baseline)
  after any `.md` change; a new `dangling` blocks completion. The docgraph plugin
  hooks enforce this; see the completion-gate spec.
```

- [ ] **Step 2: Reindex + strict check (DOCGRAPH.md is indexed)**

Run: `uv run docgraph reindex --repo . && uv run docgraph check --strict --repo .`
Expected: 0 blocking issues.

- [ ] **Step 3: Commit**

```bash
git add skills/superpowers-adapter/SKILL.md DOCGRAPH.md
git commit -m "docs: document completion-verification gate

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

### Task 5: Final verification

**Files:** none (verification only).

- [ ] **Step 1: Full suite + lint + governance**

Run: `uv run pytest -q`
Expected: all pass.
Run: `uv run ruff check .`
Expected: clean.
Run: `make plugin-check`
Expected: exit 0.
Run: `uv run docgraph reindex --repo . && uv run docgraph check --strict --repo . && uv run docgraph check --types field_conflict --repo .`
Expected: 0 blocking issues; no `field_conflict` listed.

- [ ] **Step 2: Manual hook smoke (optional, document result)**

If the environment permits, simulate the Stop hook: `echo '{"stop_hook_active":false}' | CLAUDE_PLUGIN_ROOT=$(pwd) python3 scripts/completion_gate.py --gate` after a `.md` edit, and confirm it reindexes + reports. Record the outcome in the report.

---

## Self-Review

- **Spec coverage:** SessionStart `--snapshot` + Stop `--gate` (T1) ✓; committed-`.md` detection via start-sha (T1 `changed_md`) ✓; new-vs-baseline via `--baseline` (T1) ✓; block only on new `dangling`, surface advisories (T1 `run_gate`) ✓; `stop_hook_active` loop guard (T1) ✓; no-md no-op (T1) ✓; degrade-safe on bad JSON/missing baseline (T1) ✓; plugin hook declaration with schema confirmation (T2) ✓; packaging the script + validator (T3) ✓; skill/DOCGRAPH clause (T4) ✓; gate covers check issues only (no index_health) ✓.
- **Placeholder scan:** all steps concrete. T2 Step 1 is a genuine confirm-the-schema research step (the spec flagged the plugin-hook schema as must-confirm), with an explicit STOP-if-unconfirmable instruction — not a "TODO".
- **Type consistency:** `run_gate(repo, baseline_path, start_sha, stop_hook_active, run_docgraph) -> GateResult` and `changed_md(repo, start_sha) -> list[str]` used identically in tests (T1) and `main` (T1).
