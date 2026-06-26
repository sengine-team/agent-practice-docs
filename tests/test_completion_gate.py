from __future__ import annotations

import json
import subprocess
from pathlib import Path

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
    new = [{"type": t} for t in new_types]
    return json.dumps({"baseline_issues": {"known": [], "new": new, "resolved": []},
                       "issues": new, "summary": {}})


def test_gate_blocks_on_new_dangling(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")  # baseline must exist for gate to run
    def runner(args): return (1, _check_json(["dangling"]))  # --strict exits 1 on new error
    res = run_gate(repo, bl, start, False, runner)
    assert isinstance(res, GateResult) and res.block is True


def test_gate_surfaces_advisory_without_block(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")  # baseline must exist for gate to run
    def runner(args): return (0, _check_json(["field_conflict"]))
    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
    assert any("field_conflict" in s for s in res.new_advisories)


def test_gate_noop_when_no_md(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c")
    called = []

    def runner(args):
        called.append(args)
        return (0, "{}")
    res = run_gate(repo, tmp_path / "bl.json", start, False, runner)
    assert res.block is False and called == []   # docgraph never invoked


def test_gate_degrades_on_stop_hook_active(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    def runner(args): return (1, _check_json(["dangling"]))
    res = run_gate(repo, tmp_path / "bl.json", start, True, runner)  # re-entry
    assert res.block is False


def test_gate_noop_when_baseline_missing(tmp_path: Path):
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    def runner(args): return (1, _check_json(["dangling"]))
    res = run_gate(repo, tmp_path / "missing-bl.json", start, False, runner)  # baseline path does not exist
    assert res.block is False


def test_gate_degrades_when_docgraph_binary_absent(tmp_path: Path):
    """Runner returning (127, "") simulates OSError degrade — gate must not block."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")
    def runner(args): return (127, "")  # simulates OSError / binary not on PATH
    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
