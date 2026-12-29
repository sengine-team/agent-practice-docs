from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

import agent_practice_docs.writing.check.frozen_verify as frozen_module
import agent_practice_docs.writing.check.inbound_sources as inbound_module
import agent_practice_docs.writing.check.payload as payload_module
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.writing.check.inbound import InboundUnavailableError
from agent_practice_docs.writing.standard import standard_version
from tests.conftest import git_run, json_object

if TYPE_CHECKING:
    from pathlib import Path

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
    from agent_practice_docs.writing.standard import load_doc_addendum

    non_git = tmp_path / "nowhere"
    non_git.mkdir()
    monkeypatch.chdir(non_git)
    result = runner.invoke(app, ["writing", "standard", "--scope", "doc"])
    assert result.exit_code == 0, result.output
    addendum = load_doc_addendum().strip()
    # A distinctive slice of the addendum body should appear in the output.
    marker = addendum.splitlines()[0].strip().lstrip("# ").strip()
    assert marker
    assert marker in result.output


def test_frozen_regions_file_json(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    doc = tmp_path / "external.md"
    doc.write_text(_FRONTMATTER_DOC, encoding="utf-8")
    result = runner.invoke(
        app, ["writing", "frozen-regions", str(doc), "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["file"] == str(doc)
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
    assert kinds == {
        "frontmatter": True,
        "agent_index": True,
        "required_heading": False,
        "linked_heading": True,
    }


def test_frozen_regions_text_omits_inactive_kinds(tmp_path: Path) -> None:
    (tmp_path / "agent-practice-docs.toml").write_text(
        'convention = "frontmatter"\n\n'
        "[workflow]\n"
        "enabled = true\n\n"
        "[workflow.required_sections]\n"
        'spec = ["Body"]\n',
        encoding="utf-8",
    )
    result = runner.invoke(app, ["writing", "frozen-regions", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "frontmatter" in result.output
    assert "required_heading" in result.output
    assert "agent_index" not in result.output
    assert "linked_heading" in result.output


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
    (repo / "agent-practice-docs.toml").write_text(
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


def test_verify_passes_with_unicode_line_separator_in_prose(tmp_path: Path) -> None:
    """A U+2028 in prose above a frozen heading must not false-fail verify.

    str.splitlines() breaks on U+2028 and would desync the slice from the
    parser's newline-based line numbering; _region_text uses split newline."""
    doc = (
        "---\nStatus: active\nKind: spec\n---\n"
        "\n# Alpha\n"
        "\nIntro prose above the frozen section.\n"
        "\n## Body\n"
        "\nBody prose.\n"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "agent-practice-docs.toml").write_text(
        '[workflow]\nenabled = true\n[workflow.required_sections]\nspec = ["Body"]\n',
        encoding="utf-8",
    )
    _init_repo(repo, doc)
    base = _head(repo)
    # Rewrite the prose ABOVE "## Body" with a literal U+2028 inside it; the
    # frozen "## Body" heading line stays byte-identical.
    edited = doc.replace("Intro prose above the frozen section.", "Intro prose\u2028now rewritten.")
    (repo / "docs" / "doc.md").write_text(edited, encoding="utf-8")
    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True, payload
    assert payload["failures"] == []


def test_verify_added_required_section_does_not_fail(tmp_path: Path) -> None:
    """Adding a previously-missing required section is not a violation (exit 0)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "agent-practice-docs.toml").write_text(
        '[workflow]\nenabled = true\n[workflow.required_sections]\nspec = ["Body", "Decision"]\n',
        encoding="utf-8",
    )
    _init_repo(repo, _FRONTMATTER_DOC)  # doc has Body but no Decision
    base = _head(repo)
    edited = _FRONTMATTER_DOC + "\n## Decision\n\nWe chose X.\n"
    (repo / "docs" / "doc.md").write_text(edited, encoding="utf-8")

    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    added_slugs = {a["slug"] for a in payload["added"]}  # type: ignore[index]
    assert "decision" in added_slugs


def test_verify_survives_non_utf8_byte(tmp_path: Path) -> None:
    """A stray non-UTF-8 byte must not crash the gate (no traceback)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo, _FRONTMATTER_DOC)
    base = _head(repo)
    raw = _FRONTMATTER_DOC.encode("utf-8").replace(
        b"Original prose here.", b"Original \xff prose here."
    )
    (repo / "docs" / "doc.md").write_bytes(raw)

    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code in (0, 1), result.output
    assert "Traceback" not in result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True  # only prose changed; frozen regions intact


def test_frozen_regions_directory_is_clean_error(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo, _FRONTMATTER_DOC)
    result = runner.invoke(app, ["writing", "frozen-regions", "docs", "--repo", str(repo)])
    assert result.exit_code == 2, result.output
    assert "Traceback" not in result.output


_LINKED_TARGET = "# Target\n\n## Steps\n\nDo it.\n"


def _linked_repo(root: Path, target: str, source: str) -> None:
    git_run(root, "init")
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "target.md").write_text(target, encoding="utf-8")
    (root / "docs" / "source.md").write_text(source, encoding="utf-8")
    git_run(root, "add", "-A")
    git_run(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "init")


def test_verify_warns_on_renamed_linked_heading(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    base = _head(repo)
    (repo / "docs" / "target.md").write_text(
        _LINKED_TARGET.replace("## Steps", "## Procedure"), encoding="utf-8"
    )

    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    assert payload["failures"] == []
    assert payload["warnings"] == [
        {"path": "docs/target.md", "kind": "linked_heading", "slug": "steps", "status": "removed"}
    ]

    text = runner.invoke(app, ["writing", "verify", "--base", base, "--repo", str(repo)])
    assert text.exit_code == 0, text.output
    assert "warning: linked heading steps in docs/target.md was removed" in text.output


def test_verify_no_warning_when_links_updated(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    base = _head(repo)
    (repo / "docs" / "target.md").write_text(
        _LINKED_TARGET.replace("## Steps", "## Procedure"), encoding="utf-8"
    )
    (repo / "docs" / "source.md").write_text(
        "See [steps](target.md#procedure).\n", encoding="utf-8"
    )

    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    assert payload["warnings"] == []


def test_frozen_regions_reports_linked_heading_in_cli(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    result = runner.invoke(
        app,
        ["writing", "frozen-regions", "docs/target.md", "--repo", str(repo), "--json"],
    )
    assert result.exit_code == 0, result.output
    regions = json_object(json.loads(result.output))["regions"]
    assert isinstance(regions, list)
    assert len(regions) == 1
    region = json_object(regions[0])
    assert region["kind"] == "linked_heading"
    assert region["slug"] == "steps"
    assert region["line_start"] == 3
    assert region["linked_from"] == ["docs/source.md"]


def _unlistable(*_args: object, **_kwargs: object) -> object:
    raise InboundUnavailableError("git failed in /secret/path")


def _renamed_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    base = _head(repo)
    (repo / "docs" / "target.md").write_text(
        _LINKED_TARGET.replace("## Steps", "## Procedure"), encoding="utf-8"
    )
    return repo, base


def test_verify_unlistable_repo_adds_note_not_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = _renamed_repo(tmp_path)
    args = ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    normal = runner.invoke(app, args)
    monkeypatch.setattr(frozen_module, "inbound_fragment_map", _unlistable)
    result = runner.invoke(app, args)
    assert result.exit_code == normal.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    expected = json_object(json.loads(normal.output))
    assert payload["warnings"] == []
    assert isinstance(payload["warnings_note"], str)
    assert "/secret" not in result.output
    for key in ("ok", "failures", "added", "checked"):
        assert payload[key] == expected[key]


def test_verify_unreadable_document_adds_note_not_failure(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    base = _head(repo)
    (repo / "docs" / "target.md").write_bytes(b"# Target\n\n## Steps\n\nDo \xff it.\n")
    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    assert payload["failures"] == []
    assert payload["warnings"] == []
    assert isinstance(payload["warnings_note"], str)


def test_verify_no_warning_when_self_link_updated(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    doc = "# Doc\n\n- [Steps](#steps)\n\n## Steps\n\nDo it.\n"
    _init_repo(repo, doc)
    base = _head(repo)
    (repo / "docs" / "doc.md").write_text(
        doc.replace("#steps", "#procedure").replace("## Steps", "## Procedure"),
        encoding="utf-8",
    )
    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json_object(json.loads(result.output))["warnings"] == []


def test_verify_skipped_base_includes_empty_warnings(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git_run(repo, "init")
    result = runner.invoke(app, ["writing", "verify", "--repo", str(repo), "--json"])
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["skipped"] is True
    assert payload["warnings"] == []


def test_frozen_regions_unlistable_repo_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    monkeypatch.setattr(payload_module, "lenient_linked_headings", _unlistable)
    result = runner.invoke(
        app, ["writing", "frozen-regions", "docs/target.md", "--repo", str(repo)]
    )
    assert result.exit_code == 2, result.output
    assert "/secret" not in result.output


@pytest.mark.parametrize("newline", ["\r", "\r\n"])
def test_verify_handles_cr_and_crlf_base(tmp_path: Path, newline: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    base_text = "# T\n\n## Steps\n\nDo.\n".replace("\n", newline)
    _linked_repo(repo, "", "See [steps](target.md#steps).\n")
    (repo / "docs" / "target.md").write_bytes(base_text.encode())
    git_run(repo, "add", "-A")
    git_run(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "cr")
    base = _head(repo)
    (repo / "docs" / "target.md").write_text("# T\n\n## Steps\n\nDo.\n", encoding="utf-8")

    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    assert payload["failures"] == []
    assert payload["warnings"] == []
    assert "warnings_note" not in payload


def test_verify_unexpected_warning_error_is_a_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = _renamed_repo(tmp_path)

    def boom(*_args: object, **_kwargs: object) -> object:
        raise IndexError("/secret")

    monkeypatch.setattr(frozen_module, "heading_slugs", boom)
    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    assert payload["ok"] is True
    assert payload["warnings"] == []
    assert "IndexError" in str(payload["warnings_note"])
    assert "/secret" not in result.output


# Files the base revision's frozen-regions accepted: an unclosed leading fence
# and invalid UTF-8. The linked heading must still be found in both.
_LENIENT_TARGETS = {
    "unclosed-frontmatter": b"---\ntitle: x\n\n# Target\n\n## Steps\n\nDo it.\n",
    "invalid-utf8": b"# Target\n\n## Steps\n\nDo it \xff.\n",
}


@pytest.mark.parametrize("target", _LENIENT_TARGETS.values(), ids=_LENIENT_TARGETS.keys())
def test_frozen_regions_accepts_what_the_base_accepted(tmp_path: Path, target: bytes) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    (repo / "docs" / "target.md").write_bytes(target)
    result = runner.invoke(
        app,
        ["writing", "frozen-regions", "docs/target.md", "--repo", str(repo), "--json"],
    )
    assert result.exit_code == 0, result.output
    regions = json_object(json.loads(result.output))["regions"]
    assert isinstance(regions, list)
    linked = [json_object(r) for r in regions if json_object(r)["kind"] == "linked_heading"]
    assert [r["slug"] for r in linked] == ["steps"]
    assert [r["linked_from"] for r in linked] == [["docs/source.md"]]


def test_verify_lists_the_repo_once_for_all_touched_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _linked_repo(repo, _LINKED_TARGET, "See [steps](target.md#steps).\n")
    (repo / "docs" / "other.md").write_text("# Other\n\n## Use\n\nGo.\n", encoding="utf-8")
    (repo / "docs" / "index.md").write_text("[use](other.md#use)\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "more")
    base = _head(repo)
    (repo / "docs" / "target.md").write_text(
        _LINKED_TARGET.replace("## Steps", "## Procedure"), encoding="utf-8"
    )
    (repo / "docs" / "other.md").write_text("# Other\n\n## Usage\n\nGo.\n", encoding="utf-8")
    listings: list[Path] = []
    real = inbound_module.discover_reference_sources

    def counting(
        repo_root: Path,
        mode: str,
        reference_include: list[str],
        reference_exclude: list[str],
        *,
        include_untracked: bool = False,
    ) -> list[Path]:
        listings.append(repo_root)
        return real(
            repo_root,
            mode,
            reference_include,
            reference_exclude,
            include_untracked=include_untracked,
        )

    monkeypatch.setattr(inbound_module, "discover_reference_sources", counting)
    result = runner.invoke(
        app, ["writing", "verify", "--base", base, "--repo", str(repo), "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json_object(json.loads(result.output))["warnings"] == [
        {"path": "docs/other.md", "kind": "linked_heading", "slug": "use", "status": "removed"},
        {"path": "docs/target.md", "kind": "linked_heading", "slug": "steps", "status": "removed"},
    ]
    assert len(listings) == 1
