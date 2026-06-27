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


def run_snapshot(repo: Path, baseline_path: Path, run_docgraph: Runner) -> None:
    """Record a blocking-only baseline for the current HEAD.

    Uses ``--blocking-only`` so the baseline and the gate use the same type set
    (symmetry — otherwise baseline-only advisories would re-appear as absent and
    falsely land in the ``resolved`` bucket on the next gate run).
    """
    run_docgraph(
        ["check", "--repo", str(repo), "--update-baseline", str(baseline_path), "--blocking-only"]
    )


def run_gate(
    repo: Path, baseline_path: Path, start_sha: str, stop_hook_active: bool, run_docgraph: Runner
) -> GateResult:
    if stop_hook_active:
        return GateResult(block=False)
    if not changed_md(repo, start_sha):
        return GateResult(block=False)
    if not baseline_path.exists():
        return GateResult(block=False, reason="no baseline snapshot; gate skipped")
    run_docgraph(["reindex", "--repo", str(repo)])
    # --blocking-only skips the repo-wide reference scan (orphan computation), making
    # the gate fast.  Advisory findings (orphan/field_conflict/legacy_unverified) are
    # no longer surfaced per-stop — that is a deliberate tradeoff accepted in P1.
    # NOTE: _BLOCKING_TYPES={"dangling"} is narrower than blocking_capable_types() (the
    # full error set).  The gate therefore blocks on a subset of true strict-blockers;
    # broadening _BLOCKING_TYPES to match is out of P1 scope.
    args = [
        "check",
        "--repo",
        str(repo),
        "--json",
        "--baseline",
        str(baseline_path),
        "--blocking-only",
    ]
    _, out = run_docgraph(args)
    try:
        payload = json.loads(out or "{}")
    except json.JSONDecodeError:
        return GateResult(block=False, reason="docgraph check produced no JSON; gate skipped")
    new_issues = payload.get("baseline_issues", {}).get("new", [])
    new_types = [i.get("type", "") for i in new_issues]
    blocking = [t for t in new_types if t in _BLOCKING_TYPES]
    advisories = [t for t in new_types if t not in _BLOCKING_TYPES]
    if blocking:
        return GateResult(
            block=True, reason=f"new dangling reference(s): {blocking}", new_advisories=advisories
        )
    return GateResult(block=False, new_advisories=advisories)


def _uvx_docgraph() -> Runner:
    # Calls `docgraph` from PATH. On OSError (binary absent in uvx-only installs),
    # returns (127, "") so the gate degrades safely instead of crashing.
    # TODO: wire the real uvx pin (`uvx --from <plugin manifest pin> docgraph`) in the packaging task.
    def run(args: list[str]) -> tuple[int, str]:
        try:
            r = subprocess.run(["docgraph", *args], capture_output=True, text=True, check=False)
            return (r.returncode, r.stdout)
        except OSError:
            return (127, "")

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
        run_snapshot(repo, baseline_path, run)
        return 0
    if "--gate" in argv:
        stdin = sys.stdin.read() if not sys.stdin.isatty() else "{}"
        hook_input: dict[str, object]
        try:
            hook_input = json.loads(stdin or "{}")
        except json.JSONDecodeError:
            hook_input = {}
        start_sha = sha_path.read_text().strip() if sha_path.exists() else ""
        res = run_gate(
            repo, baseline_path, start_sha, bool(hook_input.get("stop_hook_active")), run
        )
        for adv in res.new_advisories:
            print(f"docgraph: new advisory: {adv}", file=sys.stderr)
        if res.block:
            print(f"docgraph gate: {res.reason}", file=sys.stderr)
            return 2  # exit 2 => Claude Code blocks the stop, stderr shown to the model
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
