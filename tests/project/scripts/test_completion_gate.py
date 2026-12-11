"""Completion-gate snapshot, stop-hook gating and CLI degradation behavior."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from scripts.completion_gate import (
    GateResult,
    changed_md,
    hook_repository,
    run_gate,
    run_snapshot,
)

if TYPE_CHECKING:
    import pytest


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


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


def test_changed_md_detects_committed_and_working(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "doc")  # committed since start
    (repo / "b.md").write_text("# b")  # working-tree, untracked
    found = set(changed_md(repo, start))
    assert "a.md" in found
    assert "b.md" in found


def test_changed_md_empty_for_code_only(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "code")
    assert changed_md(repo, start) == []


def test_antigravity_hook_requires_event_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_HOOK_HOST", "agy")
    repo = tmp_path / "project"
    repo.mkdir()

    assert hook_repository({}) is None
    assert hook_repository({"cwd": str(repo)}) == repo


def _check_json(new_types: list[str]) -> str:
    new = [{"type": t} for t in new_types]
    return json.dumps(
        {"baseline_issues": {"known": [], "new": new, "resolved": []}, "issues": new, "summary": {}}
    )


def test_gate_blocks_on_new_dangling(tmp_path: Path) -> None:
    """Gate still blocks on a new dangling reference even with --blocking-only active."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")  # baseline must exist for gate to run
    captured: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        captured.append(args)
        return (1, _check_json(["dangling"]))  # exit 1 on new error

    res = run_gate(repo, bl, start, False, runner)
    assert isinstance(res, GateResult)
    assert res.block is True
    # --blocking-only must be present in the check call
    check_calls = [a for a in captured if "check" in a]
    assert check_calls, "expected at least one 'check' invocation"
    assert all("--blocking-only" in a for a in check_calls)


def test_gate_check_argv_includes_blocking_only(tmp_path: Path) -> None:
    """The agent-practice-docs check invocation must carry --blocking-only to skip the reference scan."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")
    captured: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        captured.append(args)
        return (0, _check_json([]))

    run_gate(repo, bl, start, False, runner)
    check_calls = [a for a in captured if "check" in a]
    assert check_calls, "expected a 'check' call from run_gate"
    assert all("--blocking-only" in a for a in check_calls), (
        f"--blocking-only missing from check argv: {check_calls}"
    )


def test_gate_orphan_not_surfaced_with_blocking_only(tmp_path: Path) -> None:
    """Documented tradeoff: --blocking-only means agent-practice-docs never emits orphan findings.

    The mock simulates real agent-practice-docs --blocking-only behaviour (no orphan returned
    when the flag is present).  The gate must not surface orphan on its result.
    """
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        # Simulate agent-practice-docs: --blocking-only suppresses advisory computation.
        if "--blocking-only" in args:
            return (0, _check_json([]))
        return (0, _check_json(["orphan"]))

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
    assert not any("orphan" in adv for adv in res.new_advisories), (
        "orphan must not surface when --blocking-only is active"
    )


def test_gate_surfaces_advisory_without_block(tmp_path: Path) -> None:
    """Non-blocking types in the runner response do not cause gate to block."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")  # baseline must exist for gate to run

    def runner(args: list[str]) -> tuple[int, str]:
        return (0, _check_json(["field_conflict"]))

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
    assert any("field_conflict" in s for s in res.new_advisories)


def test_snapshot_check_argv_includes_blocking_only(tmp_path: Path) -> None:
    """--snapshot baseline must use --blocking-only for type-set symmetry with the gate."""
    repo, _ = _repo(tmp_path)
    bl = tmp_path / "bl.json"
    captured: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        captured.append(args)
        return (0, "")

    run_snapshot(repo, bl, runner)
    check_calls = [a for a in captured if "check" in a]
    assert check_calls, "expected a 'check' call from run_snapshot"
    assert all("--blocking-only" in a for a in check_calls), (
        f"--blocking-only missing from snapshot check argv: {check_calls}"
    )
    assert all("--update-baseline" in a for a in check_calls), (
        "snapshot check must write the baseline (--update-baseline)"
    )


def test_gate_noop_when_no_md(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "c.py").write_text("x=1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c")
    called: list[list[str]] = []

    def runner(args: list[str]) -> tuple[int, str]:
        called.append(args)
        return (0, "{}")

    res = run_gate(repo, tmp_path / "bl.json", start, False, runner)
    assert res.block is False
    assert called == []


def test_gate_degrades_on_stop_hook_active(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")

    def runner(args: list[str]) -> tuple[int, str]:
        return (1, _check_json(["dangling"]))

    res = run_gate(repo, tmp_path / "bl.json", start, True, runner)  # re-entry
    assert res.block is False


def test_gate_noop_when_baseline_missing(tmp_path: Path) -> None:
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")

    def runner(args: list[str]) -> tuple[int, str]:
        return (1, _check_json(["dangling"]))

    res = run_gate(
        repo, tmp_path / "missing-bl.json", start, False, runner
    )  # baseline path does not exist
    assert res.block is False


def test_gate_degrades_when_agent_practice_docs_binary_absent(tmp_path: Path) -> None:
    """Runner returning (127, "") simulates OSError degrade — gate must not block."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        return (127, "")  # simulates OSError / binary not on PATH

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False


def test_gate_degrades_when_agent_practice_docs_json_is_not_object(tmp_path: Path) -> None:
    """Unexpected JSON shape from agent_practice_docs must not crash the hook process."""
    repo, start = _repo(tmp_path)
    (repo / "a.md").write_text("# a")
    bl = tmp_path / "bl.json"
    bl.write_text("{}")

    def runner(args: list[str]) -> tuple[int, str]:
        return (0, "[]")

    res = run_gate(repo, bl, start, False, runner)
    assert res.block is False
    assert "JSON object" in res.reason


def test_gate_main_degrades_when_hook_input_is_not_object(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = Path(__file__).parents[3] / "scripts" / "completion_gate.py"

    result = subprocess.run(
        [sys.executable, str(script), "--gate"],
        input="[]",
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_gate_main_degrades_when_start_sha_path_is_directory(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = Path(__file__).parents[3] / "scripts" / "completion_gate.py"
    repo.joinpath(".agent-practice-docs", "session-start-sha").mkdir(parents=True)

    result = subprocess.run(
        [sys.executable, str(script), "--gate"],
        input="{}",
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_snapshot_main_degrades_when_agent_practice_docs_path_is_file(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    script = Path(__file__).parents[3] / "scripts" / "completion_gate.py"
    repo.joinpath(".agent-practice-docs").write_text("not a directory", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(script), "--snapshot"],
        text=True,
        cwd=repo,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
