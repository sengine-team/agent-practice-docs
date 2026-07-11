from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from docgraph.cli import app
from docgraph.writing.standard import standard_version
from tests.conftest import git_run, json_object

runner = CliRunner()

_FRONTMATTER_DOC = (
    "---\n"
    "Status: active\n"
    "Kind: spec\n"
    "---\n"
    "\n"
    "# Alpha\n"
    "\n"
    "## Agent Index\n"
    "\n"
    "- **Kind:** spec\n"
    "- **Status:** active\n"
    "\n"
    "## Body\n"
    "\n"
    "Original prose here.\n"
)


def test_standard_communication_is_zero_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--scope communication runs from a NON-git dir and never resolves a repo (C2)."""
    non_git = tmp_path / "nowhere"
    non_git.mkdir()
    monkeypatch.chdir(non_git)

    result = runner.invoke(
        app, ["writing", "standard", "--scope", "communication", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["scope"] == "communication"
    assert payload["standard_version"] == standard_version()
    assert isinstance(payload["body"], str)
    assert payload["body"].strip()


def test_standard_communication_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    non_git = tmp_path / "nowhere"
    non_git.mkdir()
    monkeypatch.chdir(non_git)
    result = runner.invoke(app, ["writing", "standard", "--scope", "communication"])
    assert result.exit_code == 0, result.output
    assert result.output.strip()


def test_standard_doc_includes_addendum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph.writing.standard import load_doc_addendum

    non_git = tmp_path / "nowhere"
    non_git.mkdir()
    monkeypatch.chdir(non_git)
    result = runner.invoke(app, ["writing", "standard", "--scope", "doc"])
    assert result.exit_code == 0, result.output
    addendum = load_doc_addendum().strip()
    # A distinctive slice of the addendum body should appear in the output.
    marker = addendum.splitlines()[0].strip().lstrip("# ").strip()
    assert marker and marker in result.output


def test_frozen_regions_file_json(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(_FRONTMATTER_DOC, encoding="utf-8")
    result = runner.invoke(
        app, ["writing", "frozen-regions", str(doc), "--repo", str(tmp_path), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    regions = payload["regions"]
    assert isinstance(regions, list)
    kinds = {r["kind"] for r in regions}  # type: ignore[index]
    assert "frontmatter" in kinds
    assert "agent_index" in kinds


def test_frozen_regions_no_file_prints_shape(tmp_path: Path) -> None:
    result = runner.invoke(app, ["writing", "frozen-regions", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    kinds = payload["active_region_kinds"]
    assert isinstance(kinds, list)
    assert "frontmatter" in kinds


def _init_repo(root: Path, doc: str) -> None:
    git_run(root, "init")
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "doc.md").write_text(doc, encoding="utf-8")
    git_run(root, "add", "-A")
    git_run(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "init")


def test_verify_passes_on_prose_only_edit(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo, _FRONTMATTER_DOC)
    base = _head(repo)

    # Edit only prose, leaving frontmatter + Agent Index untouched.
    edited = _FRONTMATTER_DOC.replace("Original prose here.", "Rewritten prose that is longer.\n")
    (repo / "docs" / "doc.md").write_text(edited, encoding="utf-8")

    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    assert payload["failures"] == []


def test_verify_fails_on_frozen_region_edit(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo, _FRONTMATTER_DOC)
    base = _head(repo)

    # Change a frontmatter value (a frozen region).
    edited = _FRONTMATTER_DOC.replace("Status: active", "Status: retired")
    (repo / "docs" / "doc.md").write_text(edited, encoding="utf-8")

    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 1, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is False
    statuses = {f["status"] for f in payload["failures"]}  # type: ignore[index]
    kinds = {f["kind"] for f in payload["failures"]}  # type: ignore[index]
    assert "modified" in statuses
    assert "frontmatter" in kinds


def test_verify_explicit_unresolvable_base_hard_fails(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo, _FRONTMATTER_DOC)

    result = runner.invoke(
        app, ["writing", "verify", "--base", "does-not-exist", "--repo", str(repo)]
    )
    assert result.exit_code == 1, result.output
    assert "does not resolve" in result.output


def test_verify_default_unresolvable_base_is_advisory(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    # Configure a bogus default frontmatter_base; omit --base so it is inherited.
    (repo / "docgraph.toml").write_text(
        '[workflow]\nfrontmatter_base = "no-such-ref"\n', encoding="utf-8"
    )
    _init_repo(repo, _FRONTMATTER_DOC)

    result = runner.invoke(app, ["writing", "verify", "--repo", str(repo), "--json"])
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    assert payload["skipped"] is True
    assert payload["reason"] == "workflow_config"


def _head(repo: Path) -> str:
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()
