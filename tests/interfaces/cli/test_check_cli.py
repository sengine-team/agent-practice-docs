"""CLI check command: exit codes, JSON output, baselines and --blocking-only."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from agent_practice_docs.interfaces.cli import app
from tests.conftest import json_object
from tests.interfaces.cli.cli_support import (
    cli_repo as _repo,
)
from tests.interfaces.cli.cli_support import (
    runner,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_check_errors_without_strict_exits_nonzero(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})

    plain = runner.invoke(app, ["check", "--repo", str(repo)])
    strict = runner.invoke(app, ["check", "--strict", "--repo", str(repo)])

    assert plain.exit_code == 1, plain.output
    assert "ERROR dangling docs/a.md" in plain.output
    assert strict.exit_code == 1, strict.output


def test_check_advisories_only_exits_zero(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})

    plain = runner.invoke(app, ["check", "--json", "--repo", str(repo)])
    strict = runner.invoke(app, ["check", "--strict", "--json", "--repo", str(repo)])

    assert plain.exit_code == 0, plain.output
    assert strict.exit_code == 0, strict.output
    data = json_object(json.loads(plain.output))
    assert json_object(data["summary"])["by_severity"] == {"advisory": 1}


def test_check_warnings_only_exits_zero(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "README.md": "# Root\n\n[Old](docs/archive/old.md)\n",
            "docs/archive/old.md": "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n",
        },
    )

    plain = runner.invoke(app, ["check", "--json", "--repo", str(repo)])
    strict = runner.invoke(app, ["check", "--strict", "--json", "--repo", str(repo)])

    assert plain.exit_code == 0, plain.output
    assert strict.exit_code == 0, strict.output
    data = json_object(json.loads(plain.output))
    assert json_object(data["summary"])["by_severity"] == {"warning": 1}


def test_check_clean_exits_zero(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "README.md": "# Root\n\n[A](docs/a.md)\n",
            "docs/a.md": "# A\n\nbody\n",
        },
    )

    plain = runner.invoke(app, ["check", "--json", "--repo", str(repo)])
    strict = runner.invoke(app, ["check", "--strict", "--json", "--repo", str(repo)])

    assert plain.exit_code == 0, plain.output
    assert strict.exit_code == 0, strict.output
    data = json_object(json.loads(plain.output))
    assert json_object(data["summary"])["total"] == 0


def test_check_help_documents_default_error_exit() -> None:
    result = runner.invoke(app, ["check", "--help"])
    assert result.exit_code == 0, result.output
    assert "Exits 1" in result.output
    assert "compatibility" in result.output
    assert "ADVISORY(error)" in result.output


def test_check_advisory_passes(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--advisory", "--repo", str(tmp_path)])
    assert result.exit_code == 0


def test_check_json_reports_structured_issues(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--json", "--repo", str(tmp_path)])
    assert result.exit_code == 1, result.output
    data = json.loads(result.output)

    assert data["summary"]["by_type"]["dangling"] == 1
    assert data["summary"]["would_block_strict"] is True

    issue = data["issues"][0]
    assert issue["type"] == "dangling"
    assert issue["severity"] == "error"
    assert issue["rule"] == "links.dangling"
    assert issue["blocking_in_this_run"] is True
    assert issue["id"]


def test_check_baseline_classifies_known_and_new_issues(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".agent-practice-docs/issues-baseline.json"

    create_baseline = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--update-baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert create_baseline.exit_code == 1, create_baseline.output

    known_only = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert known_only.exit_code == 0, known_only.output

    (tmp_path / "docs/b.md").write_text("# B\n\n[y](missing-b.md)\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "docs/b.md"], check=True)
    result = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 1, result.output
    data = json.loads(result.output)

    summary = data["summary"]["baseline"]
    assert summary["known"] == 1
    assert summary["new"] == 1
    assert summary["resolved"] == 0


def test_check_summary_text_prints_counts(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})

    result = runner.invoke(app, ["check", "--summary", "--repo", str(tmp_path)])

    assert result.exit_code == 1, result.output
    assert "total=" in result.output
    assert "dangling=1" in result.output
    assert "ERROR dangling" not in result.output


def test_check_baseline_missing_file_errors(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})

    result = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--baseline",
            str(tmp_path / ".agent-practice-docs/missing-baseline.json"),
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "baseline file does not exist" in result.output


def test_check_strict_baseline_fails_when_known_issue_becomes_blocking(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".agent-practice-docs/issues-baseline.json"

    current = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--repo",
            str(tmp_path),
        ],
    )
    assert current.exit_code == 1, current.output
    issue = json.loads(current.output)["issues"][0]
    baseline.parent.mkdir(exist_ok=True)
    baseline.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "issues": [
                    {
                        "id": issue["id"],
                        "type": issue["type"],
                        "path": issue["path"],
                        "detail": issue["detail"],
                        "severity": "warning",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--strict",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 1, result.output
    checked_issue = json.loads(result.output)["issues"][0]
    assert checked_issue["known"] is True
    assert checked_issue["blocking_in_this_run"] is True


def test_check_strict_with_baseline_only_fails_on_new_blocking_issues(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing-a.md)\n"})
    baseline = tmp_path / ".agent-practice-docs/issues-baseline.json"

    baseline_run = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--update-baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert baseline_run.exit_code == 1, baseline_run.output

    known_only = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--strict",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert known_only.exit_code == 0, known_only.output

    (tmp_path / "docs/b.md").write_text("# B\n\n[y](missing-b.md)\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "docs/b.md"], check=True)
    new_failure = runner.invoke(
        app,
        [
            "check",
            "--json",
            "--types",
            "dangling",
            "--strict",
            "--baseline",
            str(baseline),
            "--repo",
            str(tmp_path),
        ],
    )
    assert new_failure.exit_code == 1, new_failure.output


def _make_spy(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Patch discover_reference_sources with a spy; return the call-log list."""
    import agent_practice_docs.core.references as _refs

    calls: list[bool] = []
    original = _refs.discover_reference_sources

    def spy(
        repo_root: Path,
        mode: str,
        reference_include: list[str],
        reference_exclude: list[str],
        include_untracked: bool = False,
    ) -> list[Path]:
        calls.append(True)
        return original(
            repo_root,
            mode,
            reference_include,
            reference_exclude,
            include_untracked=include_untracked,
        )

    monkeypatch.setattr(_refs, "discover_reference_sources", spy)
    return calls


def test_check_bare_runs_reference_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert calls, "discover_reference_sources must have been called for a bare check"


def test_check_blocking_only_skips_reference_scan_and_finds_dangling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--blocking-only", "--repo", str(repo)])
    assert result.exit_code == 1, result.output
    assert not calls, "discover_reference_sources must NOT be called with --blocking-only"
    assert "dangling" in result.output, "dangling issue must still be reported"


def test_check_types_dangling_skips_reference_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--types", "dangling", "--repo", str(repo)])
    assert result.exit_code == 1, result.output
    assert not calls, "discover_reference_sources must NOT be called for --types dangling"


def test_check_types_orphan_runs_reference_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--types", "orphan", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert calls, "discover_reference_sources must be called for --types orphan"


def test_check_blocking_only_rejected_with_types(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(
        app, ["check", "--blocking-only", "--types", "dangling", "--repo", str(repo)]
    )
    assert result.exit_code != 0, "expected rejection of --blocking-only --types"


def test_check_blocking_only_rejected_with_advisory(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--blocking-only", "--advisory", "--repo", str(repo)])
    assert result.exit_code != 0, "expected rejection of --blocking-only --advisory"
