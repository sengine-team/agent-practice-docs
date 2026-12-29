"""Exercise ``agent-practice-docs writing prepare``, ``verify-edit`` and ``link-commits`` end to end."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner, Result

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.type_defs import JsonObject, is_list, is_object
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.cli import writing_session_commands as cli_module
from agent_practice_docs.writing.check.inbound import linked_headings
from agent_practice_docs.writing.check.report import draft_scope
from agent_practice_docs.writing.edit.session_record import session_digest
from tests.conftest import json_object
from tests.conftest import make_git_repo as _make_git_repo

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.writing.scan.document import ProseScope, ScopeContract

runner = CliRunner()

COMMIT_URL = "https://forge.example/repo/commit/{commit}"
RANGE_URL = "https://forge.example/repo/compare/{base}{operator}{head}"
DOC = (
    "# Guide\n\n## Install\n\nRun the installer once.\n\n"
    "## Use\n\nOpen the app.\n\nBack to [Install](#install).\n"
)
PROTECT_STEP = ("--protect-lines", "5:5:step")


def make_git_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    return _make_git_repo(root, files)


def strings(value: object) -> list[str]:
    assert is_list(value)
    return [item for item in value if isinstance(item, str)]


def _run(*args: str, expected: int = 0) -> Result:
    result = runner.invoke(app, ["writing", *args])
    assert result.exit_code == expected, result.output
    return result


def _prepare(doc: Path, session: Path, *extra: str) -> JsonObject:
    result = _run("prepare", str(doc), "--session", str(session), "--json", *extra)
    return json_object(json.loads(result.output))


def _edit(payload: JsonObject, old: str, new: str) -> None:
    candidate = Path(str(payload["candidate"]))
    # Bytes, not text mode, so a CRLF candidate keeps its line breaks.
    text = candidate.read_bytes().decode()
    assert old in text
    candidate.write_bytes(text.replace(old, new, 1).encode())


def _verify(payload: JsonObject, *extra: str, expected: int = 0) -> JsonObject:
    result = _run(
        "verify-edit",
        str(payload["session"]),
        "--session-sha256",
        str(payload["session_sha256"]),
        "--json",
        *extra,
        expected=expected,
    )
    return json_object(json.loads(result.output))


def test_cli_prepare_then_verify_edit_pass(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(DOC, encoding="utf-8")
    payload = _prepare(doc, tmp_path / "s")
    assert payload["schema"] == "agent_practice_docs.writing.session/1"
    assert payload["mode"] == "whole"
    assert payload["source"] == str(doc.resolve())
    assert set(payload) == {
        "schema",
        "session",
        "source",
        "source_sha256",
        "mode",
        "candidate",
        "brief",
        "session_sha256",
    }
    _edit(payload, "once.", "one time.")
    data = _verify(payload)
    assert data["schema"] == "agent_practice_docs.writing.verify-edit/1"
    assert data["status"] == "pass"
    assert data["applied"] is False
    assert data["issues"] == []
    assert data["accepted_links"] == []
    text = _run(
        "verify-edit", str(payload["session"]), "--session-sha256", str(payload["session_sha256"])
    )
    assert "status: pass" in text.output


def test_cli_prepare_text_output_lists_the_fields(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(DOC, encoding="utf-8")
    result = _run("prepare", str(doc), "--session", str(tmp_path / "s"), "--editable-lines", "5:5")
    lines = dict(line.split(": ", 1) for line in result.output.splitlines())
    assert lines["mode"] == "limited"
    assert lines["source"] == str(doc.resolve())
    assert set(lines) == {
        "session",
        "source",
        "source_sha256",
        "mode",
        "candidate",
        "brief",
        "session_sha256",
    }


def test_cli_verify_edit_mismatch_exits_1(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(DOC, encoding="utf-8")
    payload = _prepare(doc, tmp_path / "s", *PROTECT_STEP)
    _edit(payload, "Run the installer once.", "Changed.")
    assert _verify(payload, expected=1)["status"] == "mismatch"


def test_cli_bad_editable_lines_exits_2(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(DOC, encoding="utf-8")
    result = _run(
        "prepare", str(doc), "--session", str(tmp_path / "s"), "--editable-lines", "5", expected=2
    )
    assert "Expected START:END" in result.stderr
    assert not (tmp_path / "s").exists()


def test_cli_apply_is_opt_in(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(DOC, encoding="utf-8")
    payload = _prepare(doc, tmp_path / "s")
    _edit(payload, "once.", "one time.")
    assert _verify(payload)["status"] == "pass"
    assert doc.read_text(encoding="utf-8") == DOC
    applied = _verify(payload, "--apply")
    assert applied["applied"] is True
    assert "one time." in doc.read_text(encoding="utf-8")


def test_cli_old_session_schema_exits_2(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(DOC, encoding="utf-8")
    payload = _prepare(doc, tmp_path / "s")
    session = tmp_path / "s"
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    manifest["schema"] = 1
    (session / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    result = _run(
        "verify-edit",
        str(session),
        "--session-sha256",
        session_digest(session),
        expected=2,
    )
    assert (
        "This session was written by the old writing-docs checker. "
        "Run agent-practice-docs writing prepare again." in result.stderr
    )
    assert payload["session_sha256"] != session_digest(session)


@pytest.mark.parametrize(
    "args",
    [
        ("prepare", "doc.md", "--session", "s", "--contract", "c.json"),
        ("prepare", "doc.md", "--session", "s", "--format", "json"),
        ("prepare", "doc.md", "--session", "s", "--frozen-regions", "r.json"),
        ("prepare", "doc.md", "--session", "s", "--reference-source", "r.md"),
        ("verify-edit", "s", "--session-sha256", "0", "--repo", "r"),
        ("verify-edit", "s"),
    ],
)
def test_cli_rejects_unsupported_session_options(args: tuple[str, ...]) -> None:
    assert runner.invoke(app, ["writing", *args]).exit_code == 2


def _broken_repo(root: Path) -> Path:
    """Return a repo whose ``.git`` folder is empty, so Git cannot list its files."""
    (root / ".git").mkdir(parents=True)
    return root


def test_cli_prepare_unreadable_repo_exits_2(tmp_path: Path) -> None:
    repo = _broken_repo(tmp_path / "broken")
    doc = repo / "doc.md"
    doc.write_text(DOC, encoding="utf-8")
    result = _run("prepare", str(doc), "--session", str(tmp_path / "s"), expected=2)
    assert "Could not list the repo's files" in result.stderr
    assert "\n" not in result.stderr.strip()
    assert not (tmp_path / "s").exists()


def test_cli_verify_edit_unreadable_repo_exits_2(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo", {"doc.md": DOC})
    payload = _prepare(repo / "doc.md", tmp_path / "s")
    _edit(payload, "once.", "one time.")
    shutil.move(repo / ".git", tmp_path / "git-away")
    (repo / ".git").mkdir()
    result = _run(
        "verify-edit",
        str(payload["session"]),
        "--session-sha256",
        str(payload["session_sha256"]),
        "--apply",
        expected=2,
    )
    assert "Could not recheck inbound links" in result.stderr
    assert (repo / "doc.md").read_text(encoding="utf-8") == DOC


def test_cli_crlf_document_round_trips(tmp_path: Path) -> None:
    crlf = DOC.replace("\n", "\r\n")
    doc = tmp_path / "doc.md"
    doc.write_bytes(crlf.encode())
    payload = _prepare(doc, tmp_path / "s", *PROTECT_STEP)
    candidate = tmp_path / "s" / "candidate.md"
    assert candidate.read_bytes() == crlf.encode()
    _edit(payload, "Open the app.", "Launch the app.")
    data = _verify(payload, "--apply")
    assert data["status"] == "pass", data
    assert data["applied"] is True
    assert doc.read_bytes() == crlf.replace("Open the app.", "Launch the app.").encode()
    # The protected line still holds its CRLF bytes.
    assert b"Run the installer once.\r\n" in doc.read_bytes()


_LINK = "[Install](../doc.md#install)\n"


def _fake_session(
    folder: Path, *, candidate: str = "candidate.md", link: str = _LINK, **overrides: object
) -> None:
    """Write a folder that looks like what ``prepare`` leaves, holding link copies."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, object] = {
        "schema": 2,
        "agent_practice_docs_version": "0",
        "source": "/elsewhere/doc.md",
        "source_sha256": "0",
        "mode": "whole",
        "repo": None,
        "offered_links": [],
        **overrides,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for name in ("contract.json", "scan.json", "source.snapshot"):
        (folder / name).write_text("{}", encoding="utf-8")
    for name in ("brief.md", candidate):
        (folder / name).write_text(link, encoding="utf-8")


def _slugs(repo: Path) -> list[str]:
    doc = repo / "doc.md"
    found = linked_headings(doc, doc.read_bytes(), repo, Config())
    return [heading.slug for heading in found.headings]


def _plain_repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path / "repo", {"doc.md": "## Install\n\nRun it.\n"})


def test_session_own_files_are_not_link_sources(tmp_path: Path) -> None:
    repo = _plain_repo(tmp_path)
    _fake_session(repo / "session")
    assert _slugs(repo) == []


def test_lookalike_manifest_hides_nothing(tmp_path: Path) -> None:
    repo = _plain_repo(tmp_path)
    folder = repo / "session"
    folder.mkdir()
    (folder / "manifest.json").write_text('{"schema": 2, "source": "x"}', encoding="utf-8")
    (folder / "candidate.md").write_text(_LINK, encoding="utf-8")
    (folder / "notes.md").write_text(_LINK, encoding="utf-8")
    assert _slugs(repo) == ["install"]
    # A full manifest still needs the files that prepare writes beside it.
    _fake_session(folder)
    (folder / "contract.json").unlink()
    assert _slugs(repo) == ["install"]


def test_older_manifest_hides_nothing(tmp_path: Path) -> None:
    repo = _plain_repo(tmp_path)
    _fake_session(repo / "session", schema=1)
    assert _slugs(repo) == ["install"]


def test_session_manifest_at_repo_root_is_ignored(tmp_path: Path) -> None:
    repo = _plain_repo(tmp_path)
    _fake_session(repo, link="[Install](doc.md#install)\n")
    assert _slugs(repo) == ["install"]


def test_real_documents_under_a_session_folder_still_link(tmp_path: Path) -> None:
    repo = _plain_repo(tmp_path)
    folder = repo / "session"
    _fake_session(folder)
    (folder / "notes").mkdir()
    (folder / "notes" / "real.md").write_text("[Install](../../doc.md#install)\n", "utf-8")
    assert _slugs(repo) == ["install"]
    (folder / "notes" / "real.md").unlink()
    (folder / "sibling.md").write_text("[Install](../doc.md#install)\n", "utf-8")
    assert _slugs(repo) == ["install"]


def test_candidate_suffix_follows_the_source(tmp_path: Path) -> None:
    repo = _plain_repo(tmp_path)
    _fake_session(repo / "session", candidate="candidate.markdown", source="/x/doc.markdown")
    assert _slugs(repo) == []


def test_session_folder_inside_repo_is_not_a_link_source(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo", {"doc.md": DOC})
    payload = _prepare(repo / "doc.md", repo / "session")
    # The author links to the document from inside the session folder.
    _edit(payload, "Run the installer once.", "Run the installer once. See [Use](../doc.md#use).")
    data = _verify(payload, expected=1)
    assert "inbound links changed since prepare" not in strings(data["issues"])
    assert data["status"] != "source-changed"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=F", "-c", "user.email=f@e.x", *args],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
        },
    )
    return done.stdout.decode().strip()


def _commits(path: Path) -> tuple[Path, str, str]:
    repo = path / "gitrepo"
    repo.mkdir()
    _git(repo, "init", "-q", "--object-format=sha1")
    for title in ("Record the approved draft", "Clarify the next action"):
        _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m", title)
    return repo, _git(repo, "rev-parse", "HEAD^"), _git(repo, "rev-parse", "HEAD")


def _link_commits(source: Path, repo: Path, *extra: str, expected: int = 0) -> Result:
    return _run(
        "link-commits",
        str(source),
        "--git-repo",
        str(repo),
        "--commit-url-template",
        COMMIT_URL,
        *extra,
        expected=expected,
    )


def test_cli_link_commits_preview(tmp_path: Path) -> None:
    repo, base, _ = _commits(tmp_path)
    source = tmp_path / "plan.md"
    source.write_text(f"Review base commit: `{base}`.\n", encoding="utf-8")
    result = _link_commits(source, repo)
    assert result.output == (
        f"[Review base commit: `{base}`](https://forge.example/repo/commit/{base}).\n"
    )
    assert source.read_text(encoding="utf-8") == f"Review base commit: `{base}`.\n"
    refused = runner.invoke(
        app,
        [
            "writing",
            "link-commits",
            str(source),
            "--git-repo",
            str(repo),
            "--commit-url-template",
            "file://repo/{commit}",
        ],
    )
    assert refused.exit_code == 2


def test_link_preview_respects_scope_and_validates_templates(tmp_path: Path) -> None:
    repo, base, head = _commits(tmp_path)
    workspace = make_git_repo(
        tmp_path / "docs",
        {
            "other.md": "[Rollback](plan.md#rollback-commit-" + head + ")\n",
            "plan.md": f"Review base commit: `{base}`.\n\n## Rollback commit: `{head}`\n",
        },
    )
    source = workspace / "plan.md"
    preview = _link_commits(source, repo).output
    assert f"[Review base commit: `{base}`](https://forge.example/repo/commit/{base})" in preview
    # The heading that another file links to is frozen, so it gets no link.
    assert preview.endswith(f"## Rollback commit: `{head}`\n")
    refused = runner.invoke(
        app,
        ["writing", "link-commits", str(source), "--git-repo", str(repo)],
    )
    assert refused.exit_code == 2


def test_trailing_named_role_links_the_full_name(tmp_path: Path) -> None:
    repo, base, _ = _commits(tmp_path)
    source = tmp_path / "plan.md"
    label = f"`{base}` was the Git revision for the Agent Plugins review"
    source.write_text(f"{label}.\n", encoding="utf-8")
    assert _link_commits(source, repo).output == (
        f"[{label}](https://forge.example/repo/commit/{base}).\n"
    )


def test_link_commits_preserves_source_bytes_and_is_idempotent(tmp_path: Path) -> None:
    repo, base, _ = _commits(tmp_path)
    source = tmp_path / "plan.md"
    source.write_bytes(
        f"Résumé. Review base commit: `{base}`.\r\n\r\n!Rollback commit: `{base}`.\r\n".encode()
    )
    first = _link_commits(source, repo).output
    assert f"[Review base commit: `{base}`](https://forge.example/repo/commit/{base})" in first
    assert f"!Rollback commit: `{base}`." in first
    source.write_text(first, encoding="utf-8")
    assert _link_commits(source, repo).output == first


FAULTS = (
    ("edited-frozen-region", "mismatch", "protected region step not found"),
    ("renamed-linked-heading", "mismatch", "linked heading #install missing"),
    ("source-changed", "source-changed", "the source changed since prepare"),
    ("added-code-fence", "mismatch", None),
    ("copied-frozen-bytes", "indeterminate", "protected region step has 2 copies, was 1"),
    ("unoffered-link", "mismatch", "was not offered by the brief"),
)


def _fault_workspace(base: Path, *, in_repo: bool) -> Path:
    if not in_repo:
        base.mkdir()
        doc = base / "doc.md"
        doc.write_text(DOC, encoding="utf-8", newline="\n")
        return doc
    return (
        make_git_repo(
            base,
            {"doc.md": DOC, "other.md": "[Install](doc.md#install)\n"},
        )
        / "doc.md"
    )


def _fault(fault: str, payload: JsonObject, doc: Path) -> str:
    """Apply one handoff fault, and only that fault, then return the live text."""
    live = doc.read_text(encoding="utf-8")
    match fault:
        case "edited-frozen-region":
            _edit(payload, "Run the installer once.", "Run the installer twice.")
        case "renamed-linked-heading":
            _edit(payload, "## Install", "## Setup")
        case "source-changed":
            live = live.replace("Back to", "Return to")
            doc.write_text(live, encoding="utf-8")
            _edit(payload, "Open the app.", "Launch the app.")
        case "added-code-fence":
            _edit(payload, "Open the app.\n", "Open the app.\n\n```\nrun\n```\n")
        case "copied-frozen-bytes":
            _edit(payload, "Open the app.\n", "Open the app. Run the installer once.\n")
        case "unoffered-link":
            _edit(payload, "Open the app.", "[Open the app](https://example.com/elsewhere)")
        case _:
            raise AssertionError(fault)
    return live


def _assert_refused(doc: Path, payload: JsonObject, fault: tuple[str, str, str | None]) -> None:
    name, status, issue = fault
    live = _fault(name, payload, doc)
    data = _verify(payload, "--apply", expected=1)
    assert data["status"] == status
    assert data["applied"] is False
    if issue is not None:
        assert any(issue in text for text in strings(data["issues"])), data["issues"]
    else:
        integrity = data["integrity"]
        assert is_object(integrity)
        assert integrity["added"] == ["markdown:fence:1"]
    assert doc.read_text(encoding="utf-8") == live


@pytest.mark.parametrize("fault", FAULTS, ids=[f[0] for f in FAULTS])
def test_cli_six_faults_refused(tmp_path: Path, fault: tuple[str, str, str | None]) -> None:
    doc = _fault_workspace(tmp_path / "repo", in_repo=True)
    _assert_refused(doc, _prepare(doc, tmp_path / "s", *PROTECT_STEP), fault)


@pytest.mark.parametrize("fault", FAULTS, ids=[f[0] for f in FAULTS])
def test_cli_six_faults_refused_off_repo(
    tmp_path: Path, fault: tuple[str, str, str | None]
) -> None:
    doc = _fault_workspace(tmp_path / "loose", in_repo=False)
    _assert_refused(doc, _prepare(doc, tmp_path / "s", *PROTECT_STEP), fault)


def test_cli_missing_session_prints_one_plain_sentence(tmp_path: Path) -> None:
    missing = tmp_path / "nowhere"
    result = _run("verify-edit", str(missing), "--session-sha256", "0", expected=2)
    assert result.stderr.strip() == (
        "error: The session folder or the source file could not be read."
    )
    assert str(tmp_path) not in result.stderr


def test_in_repo_session_files_never_count_as_link_sources(tmp_path: Path) -> None:
    # The default reference_include reads **/*.json, so without care the
    # session's own scan.json, which quotes the document, would link to it.
    guide = "# Guide\n\n## Steps\n\nFollow `docs/guide.md#steps` to begin.\n"
    repo = make_git_repo(tmp_path / "repo", {"docs/guide.md": guide})
    doc = repo / "docs" / "guide.md"
    payload = _prepare(doc, repo / "session")
    data = _verify(payload)
    assert data["status"] == "pass", data["issues"]
    # Every file prepare and verify-edit wrote now exists; none is a link source.
    result = _run("check", str(doc), "--repo", str(repo), "--format", "json")
    check = json_object(json.loads(result.output))
    protected = check["protected"]
    assert is_object(protected)
    regions = protected["regions"]
    assert is_list(regions)
    sources = [
        name for region in regions if is_object(region) for name in strings(region["linked_from"])
    ]
    assert not [name for name in sources if name.startswith("session/")], sources
    assert not [i for i in strings(protected["issues"]) if "session/" in i]


_DRAFT = "## Overview\n\nThe service starts.\n"


def _ignored_link_repo(tmp_path: Path) -> Path:
    """Return a repo whose only link to draft.md#overview is in an ignored file."""
    repo = make_git_repo(tmp_path / "repo", {".gitignore": "generated.md\n", "draft.md": _DRAFT})
    (repo / "generated.md").write_text("[section](draft.md#overview)\n", encoding="utf-8")
    return repo


def _linked_from(payload: JsonObject) -> list[list[str]]:
    protected = payload["protected"]
    assert is_object(protected)
    regions = protected["regions"]
    assert is_list(regions)
    return [
        strings(region["linked_from"])
        for region in regions
        if is_object(region) and region["kind"] == "linked_heading"
    ]


def test_check_link_source_freezes_heading_an_ignored_file_links(tmp_path: Path) -> None:
    repo = _ignored_link_repo(tmp_path)
    draft = str(repo / "draft.md")
    plain = json_object(json.loads(_run("check", draft, "--format", "json").output))
    assert _linked_from(plain) == []
    declared = _run("check", draft, "--link-source", "generated.md", "--format", "json")
    assert _linked_from(json_object(json.loads(declared.output))) == [["generated.md"]]


def test_frozen_regions_link_source_freezes_heading(tmp_path: Path) -> None:
    repo = _ignored_link_repo(tmp_path)
    args = ("frozen-regions", "draft.md", "--repo", str(repo), "--json")
    assert json_object(json.loads(_run(*args).output))["regions"] == []
    result = _run(*args, "--link-source", "generated.md")
    regions = json_object(json.loads(result.output))["regions"]
    assert is_list(regions)
    assert [r["linked_from"] for r in regions if is_object(r)] == [["generated.md"]]


def test_prepare_records_link_sources_and_verify_edit_rereads_them(tmp_path: Path) -> None:
    repo = _ignored_link_repo(tmp_path)
    payload = _prepare(repo / "draft.md", tmp_path / "s", "--link-source", "generated.md")
    manifest = json_object(json.loads((tmp_path / "s" / "manifest.json").read_text()))
    assert manifest["link_sources"] == [str((repo / "generated.md").resolve())]
    contract = json_object(json.loads((tmp_path / "s" / "contract.json").read_text()))
    assert contract["anchor_lines"] == [1]
    # Renaming the heading the declared file links to is refused.
    _edit(payload, "## Overview", "## Summary")
    assert "linked heading #overview missing" in strings(_verify(payload, expected=1)["issues"])
    _edit(payload, "## Summary", "## Overview")
    assert _verify(payload)["status"] == "pass"
    # verify-edit reads the declared file again: dropping its link is a change.
    (repo / "generated.md").write_text("No links here.\n", encoding="utf-8")
    data = _verify(payload, expected=1)
    assert data["status"] == "source-changed"
    assert "inbound links changed since prepare" in strings(data["issues"])


def test_link_commits_reads_link_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_repo, base, _ = _commits(tmp_path)
    repo = make_git_repo(
        tmp_path / "docs",
        {
            ".gitignore": "generated.md\n",
            "plan.md": f"## Overview\n\nReview base commit: `{base}`.\n",
        },
    )
    (repo / "generated.md").write_text("[see](plan.md#overview)\n", encoding="utf-8")
    anchors: list[frozenset[int]] = []

    def spy(
        file: Path,
        source: bytes,
        contract_path: Path | None,
        repo: Path | None,
        link_sources: Sequence[Path] = (),
    ) -> tuple[ProseScope, ScopeContract]:
        scope, contract = draft_scope(file, source, contract_path, repo, link_sources)
        anchors.append(contract.anchor_lines)
        return scope, contract

    monkeypatch.setattr(cli_module, "draft_scope", spy)
    plain = _link_commits(repo / "plan.md", git_repo).output
    declared = _link_commits(repo / "plan.md", git_repo, "--link-source", "generated.md").output
    assert plain == declared
    assert f"(https://forge.example/repo/commit/{base})" in declared
    # Declared, the ignored file's link freezes the heading it names.
    assert anchors == [frozenset(), frozenset({1})]
    _link_commits(repo / "plan.md", git_repo, "--link-source", "../x.md", expected=2)


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("../outside.md", "outside the repository"),
        ("notes.txt", "not a Markdown file"),
        ("missing.md", "not a file"),
    ],
)
def test_link_source_must_be_an_existing_markdown_file_in_the_repo(
    tmp_path: Path, value: str, reason: str
) -> None:
    repo = _ignored_link_repo(tmp_path)
    (tmp_path / "outside.md").write_text("[x](repo/draft.md#overview)\n", encoding="utf-8")
    (repo / "notes.txt").write_text("draft.md#overview\n", encoding="utf-8")
    draft = str(repo / "draft.md")
    for args in (
        ("check", draft),
        ("prepare", draft, "--session", str(tmp_path / "s")),
        ("frozen-regions", "draft.md", "--repo", str(repo)),
    ):
        result = _run(*args, "--link-source", value, expected=2)
        assert reason in result.stderr
    assert not (tmp_path / "s").exists()


def test_link_source_needs_a_repo(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(_DRAFT, encoding="utf-8")
    (tmp_path / "other.md").write_text("[x](doc.md#overview)\n", encoding="utf-8")
    result = _run("check", str(doc), "--link-source", "other.md", expected=2)
    assert "--link-source needs a repo" in result.stderr


def test_cli_verify_edit_returns_ineligible_with_exit_0_on_feature_doc(tmp_path: Path) -> None:
    feature_doc = (
        "---\nKind: feature\nStatus: active\n---\n\n# Walkthrough\n\n"
        "1. Run `tool` with <arg>.\n2. Confirm output.\n3. Clean up.\n"
    )
    repo = make_git_repo(tmp_path / "repo", {"docs/features/demo.md": feature_doc})
    doc = repo / "docs" / "features" / "demo.md"
    payload = _prepare(doc, tmp_path / "s")
    data = _verify(payload, "--apply", expected=0)
    assert data["status"] == "ineligible"
    assert data["applied"] is False
    assert strings(data["issues"])
    assert doc.read_text(encoding="utf-8") == feature_doc
    text = _run(
        "verify-edit",
        str(payload["session"]),
        "--session-sha256",
        str(payload["session_sha256"]),
        expected=0,
    )
    assert "status: ineligible" in text.output
    assert "applied: no" in text.output
