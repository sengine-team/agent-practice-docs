"""CLI cleanup, migrate and doc-retire plans, applies and candidates files."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.interfaces.cli import app, workflow_commands
from tests.conftest import json_object
from tests.interfaces.cli.cli_support import (
    cli_repo as _repo,
)
from tests.interfaces.cli.cli_support import (
    runner,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_cleanup_json_dry_run_and_apply_success(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# A\n",
            "docs/ref.md": "See [A](superpowers/plans/a.md).\n",
        },
    )

    dry_run = runner.invoke(app, ["cleanup", "--json", "--repo", str(tmp_path)])

    assert dry_run.exit_code == 0, dry_run.output
    plan = json.loads(dry_run.output)
    assert plan["applied"] is False
    assert plan["proposed_operations"][0]["from_path"] == "docs/superpowers/plans/a.md"
    assert plan["proposed_operations"][0]["to_path"] == "docs/plans/a.md"
    assert (tmp_path / "docs/superpowers/plans/a.md").is_file()

    applied = runner.invoke(
        app,
        [
            "cleanup",
            "--apply",
            "--yes",
            "--plan-id",
            plan["plan_id"],
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert applied.exit_code == 0, applied.output
    result = json.loads(applied.output)
    assert result["applied"] is True
    assert result["plan_id"] == plan["plan_id"]
    assert not (tmp_path / "docs/superpowers/plans/a.md").exists()
    assert (tmp_path / "docs/plans/a.md").is_file()
    assert "](plans/a.md)" in (tmp_path / "docs/ref.md").read_text(encoding="utf-8")


def test_cleanup_apply_without_yes_fails_non_interactive(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})
    plan = json.loads(runner.invoke(app, ["cleanup", "--json", "--repo", str(tmp_path)]).output)

    result = runner.invoke(
        app,
        [
            "cleanup",
            "--apply",
            "--plan-id",
            plan["plan_id"],
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 2
    assert "requires --yes" in result.output
    assert result.output.count("error:") == 1
    assert (tmp_path / "docs/superpowers/plans/a.md").is_file()
    assert not (tmp_path / "docs/plans/a.md").exists()


@pytest.mark.parametrize("only", ["../x", "/tmp/x"])
def test_cleanup_rejects_unsafe_only_paths(tmp_path: Path, only: str) -> None:
    _repo(tmp_path, {"docs/superpowers/plans/a.md": "# A\n"})

    result = runner.invoke(app, ["cleanup", "--only", only, "--json", "--repo", str(tmp_path)])

    assert result.exit_code != 0
    assert "repo-relative path" in result.output


def test_doc_retire_plan_json_and_apply_success(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
        },
    )

    planned = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--only",
            "docs/architecture/old.md",
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert planned.exit_code == 0, planned.output
    plan = json.loads(planned.output)
    assert plan["items"][0]["path"] == "docs/architecture/old.md"
    assert plan["items"][0]["action"] == "retire_keep_file"

    applied = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--only",
            "docs/architecture/old.md",
            "--plan-id",
            plan["plan_id"],
            "--yes",
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert applied.exit_code == 0, applied.output
    result = json.loads(applied.output)
    assert result["plan_id"] == plan["plan_id"]
    assert result["reindexed"] is True
    assert result["strict_checked"] is True
    text = (tmp_path / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in text
    assert plan["plan_id"] in text


def test_migrate_plan_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/ledger.md": (
                "| subsystem | status | kind | date | doc | conf | open | superseded_by |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
                "| migration | implemented | spec | 2026-06-23 | docs/missing.md | high | 0 | |\n"
            ),
        },
    )
    (repo / "docs" / "missing.md").unlink()

    result = runner.invoke(
        app,
        [
            "migrate-docs",
            "plan",
            "--repo",
            str(repo),
            "--ledger",
            str(repo / "docs" / "ledger.md"),
            "--json",
        ],
    )

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["error"] == "markdown_state_blocked"
    state = json_object(data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def test_doc_retire_plan_json_tracked_missing_markdown_returns_envelope(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["error"] == "markdown_state_blocked"
    state = json_object(data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def test_doc_retire_apply_json_tracked_missing_markdown_returns_envelope_before_service_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
            "docs/missing.md": "# Missing\n",
        },
    )
    planned = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--only",
            "docs/architecture/old.md",
            "--json",
            "--repo",
            str(repo),
        ],
    )
    assert planned.exit_code == 0, planned.output
    plan = json_object(json.loads(planned.output))
    (repo / "docs" / "missing.md").unlink()

    def forbidden_doc_retire_service(_repo_root: Path) -> object:
        raise AssertionError("doc-retirer apply reached service work")

    monkeypatch.setattr(workflow_commands, "_doc_retire_service", forbidden_doc_retire_service)

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--only",
            "docs/architecture/old.md",
            "--plan-id",
            str(plan["plan_id"]),
            "--yes",
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["error"] == "markdown_state_blocked"
    state = json_object(data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    assert "reindexed" not in data
    assert result.stderr == ""
    text = (repo / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** superseded" in text
    assert str(plan["plan_id"]) not in text


def test_doc_retire_apply_without_yes_fails_non_interactive(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
        },
    )
    plan = json.loads(
        runner.invoke(
            app,
            [
                "doc-retirer",
                "plan",
                "--only",
                "docs/architecture/old.md",
                "--json",
                "--repo",
                str(tmp_path),
            ],
        ).output
    )

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--only",
            "docs/architecture/old.md",
            "--plan-id",
            plan["plan_id"],
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 2
    assert "requires --yes" in result.output
    assert result.output.count("error:") == 1
    assert "- **Status:** superseded" in (tmp_path / "docs/architecture/old.md").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("only", ["../x", "/tmp/x"])
def test_doc_retire_rejects_unsafe_only_paths(tmp_path: Path, only: str) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})

    result = runner.invoke(
        app,
        ["doc-retirer", "plan", "--only", only, "--json", "--repo", str(tmp_path)],
    )

    assert result.exit_code != 0
    assert "repo-relative path" in result.output


def _write_candidates_file(path: Path, candidates: list[dict[str, object]]) -> Path:
    path.write_text(json.dumps(candidates), encoding="utf-8")
    return path


def test_doc_retire_candidates_file_expresses_full_retirement_request(tmp_path: Path) -> None:
    """Reproduces the 2026-07-01 gap: a keep-in-place retirement with a
    target_status and a decision, on a doc with an inbound reference, driven
    entirely through the CLI (previously only possible via a scratch script
    calling DocRetireService directly)."""
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** active\n"
            ),
            "docs/guides/readme.md": (
                "# Guide\n\nSee [Old Architecture](../architecture/old.md) for background.\n"
            ),
        },
    )
    candidates_file = _write_candidates_file(
        tmp_path / "candidates.json",
        [
            {
                "path": "docs/architecture/old.md",
                "target_status": "retired",
                "decision": "Superseded by the new architecture doc; kept in place for history.",
                "residual_intent": "Historical cross-reference only.",
            }
        ],
    )

    planned = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert planned.exit_code == 0, planned.output
    plan = json.loads(planned.output)
    assert plan["operations"], "expected a non-empty operations list"
    assert plan["items"][0]["path"] == "docs/architecture/old.md"
    assert plan["items"][0]["action"] == "retire_with_decision"
    assert plan["items"][0]["inbound_references"][0]["source_path"] == "docs/guides/readme.md"

    applied = runner.invoke(
        app,
        [
            "doc-retirer",
            "apply",
            "--candidates-file",
            str(candidates_file),
            "--plan-id",
            plan["plan_id"],
            "--yes",
            "--json",
            "--repo",
            str(repo),
        ],
    )

    assert applied.exit_code == 0, applied.output
    result = json.loads(applied.output)
    assert result["plan_id"] == plan["plan_id"]
    assert result["reindexed"] is True
    text = (repo / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in text
    decisions = (repo / "docs/context/decisions.md").read_text(encoding="utf-8")
    assert "Superseded by the new architecture doc" in decisions
    # Keep-in-place retirement: the inbound reference stays untouched.
    readme = (repo / "docs/guides/readme.md").read_text(encoding="utf-8")
    assert "../architecture/old.md" in readme


def test_doc_retire_candidates_file_accepts_stdin(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** superseded\n"
            ),
        },
    )
    candidates = json.dumps([{"path": "docs/architecture/old.md"}])

    result = runner.invoke(
        app,
        ["doc-retirer", "plan", "--candidates-file", "-", "--json", "--repo", str(repo)],
        input=candidates,
    )

    assert result.exit_code == 0, result.output
    plan = json.loads(result.output)
    assert plan["items"][0]["path"] == "docs/architecture/old.md"


def test_doc_retire_candidates_file_rejects_unknown_field_naming_it(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = _write_candidates_file(
        tmp_path / "candidates.json",
        [{"path": "docs/a.md", "taget_status": "retired"}],
    )

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "taget_status" in result.output


def test_doc_retire_candidates_file_rejects_malformed_json(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = tmp_path / "candidates.json"
    candidates_file.write_text("not json", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "not valid JSON" in result.output


def test_doc_retire_candidates_file_rejects_non_list_json(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = tmp_path / "candidates.json"
    candidates_file.write_text(json.dumps({"path": "docs/a.md"}), encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "JSON list of objects" in result.output


def test_doc_retire_only_and_candidates_file_are_mutually_exclusive(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    candidates_file = _write_candidates_file(tmp_path / "candidates.json", [{"path": "docs/a.md"}])

    result = runner.invoke(
        app,
        [
            "doc-retirer",
            "plan",
            "--only",
            "docs/a.md",
            "--candidates-file",
            str(candidates_file),
            "--json",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code != 0
    assert "mutually exclusive" in result.output
