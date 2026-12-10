"""CLI check and doctor-md, baselines, markdown-state envelopes and --blocking-only."""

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


def test_check_tracked_missing_markdown_reports_preflight_error(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing path.md": "# Missing\n"})
    (repo / "docs" / "missing path.md").unlink()

    result = runner.invoke(app, ["check", "--repo", str(repo)])

    assert result.exit_code == 1
    assert "markdown_state_blocked" in result.stderr
    assert "tracked_missing_from_worktree" in result.stderr
    assert "docs/missing path.md" in result.stderr
    assert "git add -u -- 'docs/missing path.md'" in result.stderr


def test_check_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    result = runner.invoke(app, ["check", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["ok"] is False
    assert data["error"] == "markdown_state_blocked"
    assert "missing.md" in str(data["message"])
    state = json_object(data["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    findings = state["findings"]
    assert isinstance(findings, list)
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def test_doctor_md_json_non_git_default_git_exits_cleanly(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(tmp_path)])

    assert result.exit_code == 2
    assert "error:" in result.stderr
    assert "not a git repository" in result.stderr
    assert "Traceback" not in result.output
    assert "Traceback" not in result.stderr


def test_check_json_non_git_default_git_exits_cleanly(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")

    result = runner.invoke(app, ["check", "--json", "--repo", str(tmp_path)])

    assert result.exit_code == 2
    assert "error:" in result.stderr
    assert "not a git repository" in result.stderr
    assert "Traceback" not in result.output
    assert "Traceback" not in result.stderr


def test_doctor_md_json_reports_misplaced_superpowers_doc(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["ok"] is False
    assert data["indexing_ok"] is True
    findings = data["findings"]
    assert isinstance(findings, list)
    finding = json_object(findings[0])
    assert finding["type"] == "misplaced_superpowers_doc"
    assert finding["path"] == "docs/superpowers/superpowers/plans/foo.md"
    assert finding["proposed_path"] == "docs/plans/foo.md"
    assert finding["blocks_indexing"] is False


def test_doctor_md_advisory_only_exits_zero(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text("index_untracked = false\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    assert "untracked_markdown_not_indexed" in result.output
    assert "git add -- 'docs/new note.md'" in result.output


def test_doctor_md_default_omits_not_indexed_advisory(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert data["ok"] is True
    assert data["indexing_ok"] is True
    assert data["findings"] == []


def test_check_misplaced_superpowers_doc_does_not_block_indexing(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )

    result = runner.invoke(app, ["check", "--json", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert "issues" in data
    assert "markdown_state" not in data
    assert "markdown_state_blocked" not in result.output


def test_doctor_md_text_renders_blocking_before_advisory_and_quotes_paths(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/missing path.md": "# Missing\n",
            "docs/superpowers/superpowers/plans/foo bar.md": "# Foo\n",
        },
    )
    (repo / "docs" / "missing path.md").unlink()
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text("index_untracked = false\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--repo", str(repo)])

    assert result.exit_code == 1
    output = result.output
    blocking_at = output.index("tracked_missing_from_worktree")
    advisory_at = output.index("untracked_markdown_not_indexed")
    doctor_only_at = output.index("misplaced_superpowers_doc")
    assert blocking_at < advisory_at < doctor_only_at
    assert "Stage this deletion" in output
    assert "git add -u -- 'docs/missing path.md'" in output
    assert "Stage authored documentation" in output
    assert "git add -- 'docs/new note.md'" in output
    assert "Move to canonical docs folder" in output
    assert (
        "git mv -- 'docs/superpowers/superpowers/plans/foo bar.md' 'docs/plans/foo bar.md'"
    ) in output


def test_check_json_output_writes_markdown_state_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    output = repo / "check-output.json"

    result = runner.invoke(
        app,
        ["check", "--json", "--output", str(output), "--repo", str(repo)],
    )

    assert result.exit_code == 1
    stdout_data = json_object(json.loads(result.output))
    file_data = json_object(json.loads(output.read_text(encoding="utf-8")))
    assert file_data == stdout_data
    assert file_data["error"] == "markdown_state_blocked"
    state = json_object(file_data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def _tracked_missing_markdown_repo(tmp_path: Path) -> Path:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    return repo


def _assert_markdown_state_blocked_stdout(output: str) -> None:
    data = json_object(json.loads(output))
    assert data["ok"] is False
    assert data["error"] == "markdown_state_blocked"
    assert "docs/missing.md" in str(data["message"])
    state = json_object(data["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    findings = state["findings"]
    assert isinstance(findings, list)
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]


def test_search_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["search", "Missing", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_show_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["show", "docs/missing.md", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_graph_default_json_tracked_missing_markdown_returns_envelope(
    tmp_path: Path,
) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["graph", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_status_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["status", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_reindex_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["reindex", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_reindex_health_tracked_missing_markdown_returns_envelope_without_health(
    tmp_path: Path,
) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["reindex", "--health", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    data = json_object(json.loads(result.output))
    assert "pre_reindex_health" not in data
    assert "reindex" not in data
    assert result.stderr == ""


def test_search_markdown_preflight_reports_error_without_traceback(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()

    result = runner.invoke(app, ["search", "Missing", "--repo", str(repo)])

    assert result.exit_code == 1
    assert "markdown_state_blocked" in result.stderr
    assert "git add -u -- docs/missing.md" in result.stderr
    assert "Traceback" not in result.output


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


# ---------------------------------------------------------------------------
# --blocking-only: reference-scan spy tests
# ---------------------------------------------------------------------------
# All spy tests monkeypatch ``agent_practice_docs.core.references.discover_reference_sources``
# — the module-level attribute the indexer calls via
# ``_references.discover_reference_sources(…)`` — so the spy captures calls
# regardless of whether the function returns an empty list (default config has
# no reference_include patterns, so the real function exits immediately).
# ---------------------------------------------------------------------------


def _make_spy(
    monkeypatch: pytest.MonkeyPatch,
) -> list[bool]:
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
    """A bare ``agent-practice-docs check`` (no --types / --blocking-only) calls the scan.

    ``want_orphan`` is True when types is None, so ``reference_edges=True`` is
    passed to build_index and ``discover_reference_sources`` is invoked.
    """
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert calls, "discover_reference_sources must have been called for a bare check"


def test_check_blocking_only_skips_reference_scan_and_finds_dangling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--blocking-only`` must NOT call the reference scan and must still find dangling links.

    ``orphan`` is excluded from blocking_capable_types(), so ``want_orphan=False``
    and ``reference_edges=False`` is passed to build_index.  The dangling check is
    in blocking_capable_types(), so it still runs and surfaces the issue.
    """
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--blocking-only", "--repo", str(repo)])
    assert result.exit_code == 1, result.output
    assert not calls, "discover_reference_sources must NOT be called with --blocking-only"
    assert "dangling" in result.output, "dangling issue must still be reported"


def test_check_types_dangling_skips_reference_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--types dangling`` does not include orphan, so the reference scan is skipped."""
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--types", "dangling", "--repo", str(repo)])
    assert result.exit_code == 1, result.output
    assert not calls, "discover_reference_sources must NOT be called for --types dangling"


def test_check_types_orphan_runs_reference_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--types orphan`` includes orphan, so the reference scan must run."""
    calls = _make_spy(monkeypatch)
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--types", "orphan", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert calls, "discover_reference_sources must be called for --types orphan"


def test_check_blocking_only_rejected_with_types(tmp_path: Path) -> None:
    """``--blocking-only --types dangling`` must be rejected (BadParameter)."""
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(
        app, ["check", "--blocking-only", "--types", "dangling", "--repo", str(repo)]
    )
    assert result.exit_code != 0, "expected rejection of --blocking-only --types"


def test_check_blocking_only_rejected_with_advisory(tmp_path: Path) -> None:
    """``--blocking-only --advisory`` must be rejected (BadParameter)."""
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["check", "--blocking-only", "--advisory", "--repo", str(repo)])
    assert result.exit_code != 0, "expected rejection of --blocking-only --advisory"
