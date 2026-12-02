from __future__ import annotations

import errno
import json
import os
import stat
import subprocess
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.type_defs import is_integer, is_list, is_object, records
from agent_practice_docs.core.version import __version__
from agent_practice_docs.writing.check.contract import read_json
from agent_practice_docs.writing.check.inbound import InboundLinks, LinkedHeading, heading_slugs
from agent_practice_docs.writing.edit import session as session_module
from agent_practice_docs.writing.edit.brief import render_brief
from agent_practice_docs.writing.edit.session import (
    FrozenLines,
    build_contract,
    line_span,
    map_candidate_contract,
    parse_protect_lines,
    region_lines,
    session_digest,
)
from agent_practice_docs.writing.edit.transfer import (
    TransferReadBackError,
    TransferRefusedError,
    TransferSyncError,
    transfer,
)
from agent_practice_docs.writing.scan.git_links import GitLinks
from agent_practice_docs.writing.scan.scope import inline_links
from agent_practice_docs.writing.standard import FrozenRegion
from tests.writing.writing_engine_support import prepare_session, scan_report, verify_session

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_practice_docs.writing.edit.session import Session


SCAN_DOC = (
    "# Restore plan\n\n"
    "The restore review base commit: `a231a5c` shows what changed, and the whole team agreed"
    " that, after a very long discussion that covered every corner of the backup schedule and"
    " every retention rule we could think of, the nightly job should run twice a day without"
    " any further delay or change.\n\n"
    "We follow D5 for the weekly check.\n\n"
    "D5 is the offsite copy.\n\n"
    "Verify backups (`A5`) before Friday.\n\n"
    "| Step | Owner |\n| --- | --- |\n| Run E2 | Ops |\n\n"
    "Follow the restore procedure in `docs/restore.md`.\n\n"
    "See F3.\n"
)


def _region(kind: str, start: int, end: int, slug: str | None) -> FrozenRegion:
    return FrozenRegion(kind, start, end, slug, "test")


NO_LINKS = InboundLinks((), ())


def test_line_span_includes_crlf_endings() -> None:
    assert line_span(b"a\r\nb\r\nc", 2, 2) == (3, 6)


def test_line_span_last_line_without_newline() -> None:
    assert line_span(b"a\nb", 2, 2) == (2, 3)


def test_line_span_rejects_out_of_range() -> None:
    with pytest.raises(ValueError, match="out of range"):
        line_span(b"a\n", 1, 3)


def test_agent_practice_docs_keys_are_unique() -> None:
    regions = region_lines(
        [
            _region("frontmatter", 1, 2, None),
            _region("frontmatter", 9, 10, None),
            _region("required-heading", 3, 3, "goal"),
            _region("required-heading", 5, 5, "goal"),
        ],
    )
    assert regions == (
        FrozenLines("frontmatter:1", 1, 2),
        FrozenLines("frontmatter:9", 9, 10),
        FrozenLines("required-heading:goal", 3, 3),
        FrozenLines("required-heading:goal#2", 5, 5),
    )


def test_contract_is_accepted_by_scan(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_bytes(b"# Title\n\nBody text here.\n\n## Next\n\nMore.\n")
    source = doc.read_bytes()
    assert heading_slugs(source) == {"title": 1, "next": 5}
    contract = build_contract(
        source,
        (FrozenLines("head", 1, 1),),
        InboundLinks((LinkedHeading("next", 5, ("doc.md",)),), ()),
        (3, 7),
    )
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(contract), encoding="utf-8")
    result = scan_report(doc, "--contract", str(path))
    assert result["anchor_lines"] == contract["anchor_lines"] == [5]
    assert contract["regions"] == [{"key": "head", "start": 0, "end": 8}]
    assert contract["editable"] == [9, len(source)]


def test_protect_lines_parses_key_with_colons() -> None:
    assert parse_protect_lines("4:6:superpowers:goal") == FrozenLines("superpowers:goal", 4, 6)
    with pytest.raises(ValueError, match="START:END:KEY"):
        parse_protect_lines("4:goal")


def test_duplicate_or_overlapping_regions_are_refused() -> None:
    source = b"1\n2\n3\n4\n5\n"
    with pytest.raises(ValueError, match="same key"):
        build_contract(
            source,
            (FrozenLines("frontmatter:1", 1, 1), FrozenLines("frontmatter:1", 3, 3)),
            NO_LINKS,
            None,
        )
    with pytest.raises(ValueError, match="overlap"):
        build_contract(source, (FrozenLines("a", 3, 4), FrozenLines("b", 4, 5)), NO_LINKS, None)


def test_editable_overlapping_frozen_is_refused() -> None:
    with pytest.raises(ValueError, match="editable"):
        build_contract(
            b"a\nb\nc\nd\n",
            (FrozenLines("frontmatter:1", 1, 2),),
            NO_LINKS,
            (1, 3),
        )


GIT_ENV = {
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@e.x",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@e.x",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
}


def _git_repo(path: Path) -> Path:
    path.mkdir()
    (path / "f").write_text("x\n", encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "f"],
        ["commit", "-q", "-m", "Add restore script"],
    ):
        subprocess.run(["git", *args], cwd=path, env={**os.environ, **GIT_ENV}, check=True)
    return path


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "writing"


def test_scan_output_unchanged_by_refactor(tmp_path: Path) -> None:
    """The scan data that scan.json holds matches the checker's golden, plus resolved_references."""
    doc = tmp_path / "doc.md"
    doc.write_bytes((FIXTURES / "scan-doc.md").read_bytes())
    repo = _git_repo(tmp_path / "repo")
    data = scan_report(
        doc, "--git-repo", str(repo), "--commit-url-template", "https://example.test/c/{commit}"
    )
    rendered = json.dumps(data, ensure_ascii=False, indent=2).replace(str(doc.resolve()), "{DOC}")
    assert rendered + "\n" == (FIXTURES / "scan-golden.json").read_text(encoding="utf-8")


def _prepare(
    source: Path,
    directory: Path,
    *,
    repo: Path | None = None,
    protect_lines: tuple[FrozenLines, ...] = (),
    editable_lines: tuple[int, int] | None = None,
    git_repo: Path | None = None,
    links: GitLinks | None = None,
    definition_sources: tuple[Path, ...] = (),
) -> Session:
    args: list[str] = []
    if repo is not None:
        args += ["--repo", str(repo)]
    for lines in protect_lines:
        args += ["--protect-lines", f"{lines.line_start}:{lines.line_end}:{lines.key}"]
    if editable_lines is not None:
        args += ["--editable-lines", f"{editable_lines[0]}:{editable_lines[1]}"]
    if git_repo is not None:
        args += ["--git-repo", str(git_repo)]
    if links is not None and links.commit is not None:
        args += ["--commit-url-template", links.commit]
    if links is not None and links.compare is not None:
        args += ["--compare-url-template", links.compare]
    for path in definition_sources:
        args += ["--definition-source", str(path)]
    return prepare_session(source, directory, *args)


def test_prepare_writes_bound_session(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(SCAN_DOC, encoding="utf-8")
    session = _prepare(doc, tmp_path / "session")
    for path in (
        session.snapshot,
        session.contract,
        session.scan,
        session.brief,
        session.candidate,
        session.directory / "manifest.json",
    ):
        assert path.is_file()
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert stat.S_IMODE(session.directory.stat().st_mode) == 0o755
    assert session.snapshot.read_bytes() == doc.read_bytes()
    assert session.candidate.read_bytes() == doc.read_bytes()
    assert session.candidate.suffix == ".md"
    manifest = read_json(session.directory / "manifest.json")
    contract = read_json(session.contract)
    digest = sha256(doc.read_bytes()).hexdigest()
    assert contract["source_sha256"] == manifest["source_sha256"] == digest
    assert session.source_sha256 == digest
    assert manifest["schema"] == 2
    assert manifest["agent_practice_docs_version"] == __version__
    assert manifest["source"] == str(doc.resolve())
    assert manifest["mode"] == "whole"
    assert manifest["repo"] is None
    assert "reference_sources" not in manifest


def test_prepare_records_repo_and_limited_mode(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = repo / "doc.md"
    doc.write_text("# A\n\nBody text.\n\nMore text.\n", encoding="utf-8")
    session = _prepare(doc, tmp_path / "s", repo=repo, editable_lines=(3, 5))
    manifest = read_json(session.directory / "manifest.json")
    assert manifest["mode"] == "limited"
    assert manifest["repo"] == str(repo.resolve())
    assert "reference_sources" not in manifest


def test_prepare_applies_computed_agent_practice_docs_regions(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("---\ntitle: x\n---\n\nBody text here.\n", encoding="utf-8")
    session = _prepare(doc, tmp_path / "s")
    contract = read_json(session.contract)
    assert contract["regions"] == [{"key": "frontmatter:1", "start": 0, "end": 17}]
    assert "frontmatter:1" in session.brief.read_text("utf-8")
    assert read_json(session.directory / "manifest.json")["mode"] == "whole"


def test_prepare_freezes_linked_heading_as_a_region(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = repo / "doc.md"
    doc.write_text("# A\n\n## Steps\n\nBody.\n", encoding="utf-8")
    (repo / "other.md").write_text("[s](doc.md#steps)\n", encoding="utf-8")
    contract = read_json(_prepare(doc, tmp_path / "s", repo=repo).contract)
    assert contract["regions"] == [{"key": "linked_heading:steps", "start": 5, "end": 14}]
    assert contract["linked_headings"] == [
        {"slug": "steps", "line": 3, "linked_from": ["other.md"]}
    ]
    ranged = read_json(_prepare(doc, tmp_path / "r", repo=repo, editable_lines=(3, 5)).contract)
    assert ranged["regions"] == []
    assert ranged["anchor_lines"] == [3]


def test_linked_heading_in_editable_range_rejects_rename(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = repo / "doc.md"
    original = "# A\n\n## Steps\n\nBody.\n"
    doc.write_text(original, encoding="utf-8")
    (repo / "other.md").write_text("[s](doc.md#steps)\n", encoding="utf-8")
    session = _prepare(doc, tmp_path / "s", repo=repo, editable_lines=(3, 5))
    assert read_json(session.contract)["regions"] == []
    _edit(session, "## Steps", "## Stages")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert "linked heading #steps missing" in result.issues
    assert result.applied is False
    assert doc.read_text("utf-8") == original


def test_required_and_linked_heading_in_editable_range_is_refused(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    (repo / "agent-practice-docs.toml").write_text(
        '[workflow]\nenabled = true\n\n[workflow.required_sections]\nspec = ["Steps"]\n',
        encoding="utf-8",
    )
    doc = repo / "doc.md"
    doc.write_text("---\nkind: spec\n---\n\n## Steps\n\nBody.\n", encoding="utf-8")
    (repo / "other.md").write_text("[s](doc.md#steps)\n", encoding="utf-8")
    contract = read_json(_prepare(doc, tmp_path / "whole", repo=repo).contract)
    assert contract["regions"] == [
        {"key": "frontmatter:1", "start": 0, "end": 19},
        {"key": "required_heading:steps", "start": 20, "end": 29},
    ]
    directory = tmp_path / "s"
    with pytest.raises(ValueError, match="editable range overlaps"):
        _prepare(doc, directory, repo=repo, editable_lines=(5, 7))
    assert not directory.exists()


def test_prepare_refuses_nonempty_directory(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("Body.\n", encoding="utf-8")
    directory = tmp_path / "session"
    directory.mkdir()
    (directory / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not empty"):
        _prepare(doc, directory)
    assert [p.name for p in directory.iterdir()] == ["keep.txt"]


def test_prepare_refuses_source_change_during_anchor_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    doc = repo / "doc.md"
    doc.write_text("# A\n\nBody.\n", encoding="utf-8")

    def rewrite(*_args: object, **_kwargs: object) -> object:
        doc.write_text("# A\n\nChanged.\n", encoding="utf-8")
        return NO_LINKS

    monkeypatch.setattr(session_module, "linked_headings", rewrite)
    with pytest.raises(ValueError, match="changed"):
        _prepare(doc, tmp_path / "s", repo=repo)


BRIEF_DOC = (
    "# Plan\n\n"
    "The offsite copy is called Atlas and holds the weekly archive, which"
    " the whole team uses for restores. We follow D5 for the weekly check.\n\n"
    "We keep the weekly archive in D6 each night.\n\n"
    "The restore review base commit: `a231a5c` shows what changed, and the whole"
    " team agreed that, after a very long discussion that covered every corner of"
    " the backup schedule and every retention rule we could think of, the nightly"
    " job should run twice a day without any further delay or change.\n\n"
    "| Step | Owner |\n| --- | --- |\n| Run E2 | Ops |\n"
)


def _section(brief: str, heading: str) -> str:
    parts = brief.split(f"## {heading}\n", 1)[1]
    return parts.split("\n## ", 1)[0]


def test_brief_separates_suggestions_from_questions(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(BRIEF_DOC, encoding="utf-8")
    defs = tmp_path / "defs.md"
    defs.write_text("## D6: Offsite copy\n", encoding="utf-8")
    repo = _git_repo(tmp_path / "repo")
    session = _prepare(
        doc,
        tmp_path / "s",
        git_repo=repo,
        links=GitLinks(commit="https://example.test/c/{commit}"),
        definition_sources=(defs,),
    )
    brief = session.brief.read_text("utf-8")
    assert brief.splitlines()[0].startswith(
        f"Source SHA-256: {sha256(doc.read_bytes()).hexdigest()}"
    )
    headings = [line for line in brief.splitlines() if line.startswith("## ")]
    assert headings == [
        "## Protected",
        "## Suggestions",
        "## Verified links and definitions",
        "## Links you may add",
        "## Questions for the author",
        "## Leave unchanged",
    ]
    suggestions = _section(brief, "Suggestions")
    questions = _section(brief, "Questions for the author")
    verified = _section(brief, "Verified links and definitions")
    assert "long-sentence" in suggestions
    assert "D5" not in suggestions
    assert "D5" in questions
    assert "D5" not in verified
    assert "D6" in verified
    assert "Offsite copy" in verified
    assert "D6" not in questions
    assert "https://example.test/c/" in verified


def test_brief_puts_table_findings_under_questions(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(BRIEF_DOC, encoding="utf-8")
    defs = tmp_path / "defs.md"
    defs.write_text("## E2: Restore drill\n", encoding="utf-8")
    brief = _prepare(doc, tmp_path / "s", definition_sources=(defs,)).brief.read_text("utf-8")
    cell = "Table cell at line"
    assert "bare-plan-id" in _section(brief, "Questions for the author")
    assert cell in _section(brief, "Questions for the author")
    assert "E2" not in _section(brief, "Suggestions")


def test_unresolved_table_id_is_asked_once(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(BRIEF_DOC, encoding="utf-8")
    brief = _prepare(doc, tmp_path / "s").brief.read_text("utf-8")
    questions = _section(brief, "Questions for the author")
    assert questions.count("E2") == 1
    assert "E2 at 11:7: what does this identify" in questions
    assert "Table cell at line" not in questions


def test_mode_is_limited_only_with_an_editable_range(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("# A\n\nBody text.\n\nMore text.\n", encoding="utf-8")
    frozen = _prepare(doc, tmp_path / "a", protect_lines=(FrozenLines("head", 1, 1),))
    ranged = _prepare(doc, tmp_path / "b", editable_lines=(3, 5))
    modes = [read_json(s.directory / "manifest.json")["mode"] for s in (frozen, ranged)]
    assert modes == ["whole", "limited"]


def test_failed_prepare_leaves_no_session_folder(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("Body text here.\n", encoding="utf-8")
    directory = tmp_path / "session"
    with pytest.raises(ValueError, match="out of range"):
        _prepare(doc, directory, protect_lines=(FrozenLines("x", 1, 5),))
    assert not directory.exists()
    assert _prepare(doc, directory).brief.is_file()


def test_brief_leaves_conflicting_definitions_unchanged(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("D5: Offsite copy\n\nUse D5.\n", encoding="utf-8")
    one = tmp_path / "one.md"
    one.write_text("## D5: Nightly job\n", encoding="utf-8")
    brief = _prepare(doc, tmp_path / "s", definition_sources=(one,)).brief
    text = brief.read_text("utf-8")
    assert "D5" in _section(text, "Leave unchanged")
    assert "D5" not in _section(text, "Questions for the author")


VERIFY_DOC = "# Guide\n\n## Install\n\nRun the installer once.\n\n## Use\n\nOpen the app.\n"


def _verify_session(
    tmp_path: Path,
    *,
    repo: Path | None = None,
    protect_lines: tuple[FrozenLines, ...] = (),
    editable_lines: tuple[int, int] | None = None,
) -> Session:
    base = repo if repo is not None else tmp_path
    doc = base / "doc.md"
    doc.write_text(VERIFY_DOC, encoding="utf-8")
    return _prepare(
        doc,
        tmp_path / "session",
        repo=repo,
        protect_lines=protect_lines,
        editable_lines=editable_lines,
    )


def _edit(session: Session, old: str, new: str) -> None:
    text = session.candidate.read_text("utf-8")
    assert old in text
    session.candidate.write_text(text.replace(old, new, 1), encoding="utf-8")


def _recorded(session: Session) -> dict[str, object]:
    data: dict[str, object] = read_json(session.directory / "verification.json")
    return data


def test_prose_only_edit_passes(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    _edit(session, "Run the installer once.", "Run the installer one time.")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    assert result.issues == ()
    assert result.applied is False
    assert result.integrity is not None
    assert result.integrity["status"] == "pass"
    assert session.source.read_text("utf-8") == VERIFY_DOC
    assert result.candidate_sha256 == sha256(session.candidate.read_bytes()).hexdigest()
    for name in ("candidate-contract.json", "final-scan.json", "verification.json"):
        path = session.directory / name
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
    recorded = _recorded(session)
    assert recorded["status"] == "pass"
    assert recorded["applied"] is False


def test_edited_frozen_region_is_mismatch(tmp_path: Path) -> None:
    session = _verify_session(tmp_path, protect_lines=(FrozenLines("step", 5, 5),))
    _edit(session, "Run the installer once.", "Run the installer twice.")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert "protected region step not found" in result.issues
    assert result.applied is False
    assert session.source.read_text("utf-8") == VERIFY_DOC


def test_renamed_linked_heading_is_mismatch(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    (repo / "other.md").write_text("[Install](doc.md#install)\n", encoding="utf-8")
    session = _verify_session(tmp_path, repo=repo)
    contract = read_json(session.contract)
    assert contract["anchor_lines"] == [3]
    _edit(session, "## Install", "## Setup")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "linked heading #install missing" in result.issues


def test_source_changed_after_prepare_blocks_apply(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    changed = VERIFY_DOC.replace("Open the app.", "Open the app now.")
    session.source.write_text(changed, encoding="utf-8")
    _edit(session, "Run the installer once.", "Run the installer one time.")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert result.applied is False
    assert session.source.read_text("utf-8") == changed
    assert _recorded(session)["applied"] is False


def test_copied_frozen_bytes_are_indeterminate(tmp_path: Path) -> None:
    session = _verify_session(tmp_path, protect_lines=(FrozenLines("step", 5, 5),))
    _edit(session, "Open the app.\n", "Open the app. Run the installer once.\n")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "indeterminate", result
    assert "protected region step has 2 copies, was 1" in result.issues
    assert result.applied is False


def test_added_code_fence_is_mismatch(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    _edit(session, "Open the app.\n", "Open the app.\n\n```\nrun\n```\n")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert result.integrity is not None
    assert result.integrity["added"] == ["markdown:fence:1"]


def test_changed_superpowers_heading_is_mismatch(tmp_path: Path) -> None:
    session = _verify_session(
        tmp_path, protect_lines=(FrozenLines("required-heading:install", 3, 3),)
    )
    _edit(session, "## Install", "## Installation")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "protected region required-heading:install not found" in result.issues


def test_damaged_snapshot_is_refused(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    session.snapshot.write_text("# Other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="session-sha256"):
        verify_session(session.directory, session.session_sha256, apply=False)
    assert not (session.directory / "verification.json").exists()
    # A digest recomputed over the damaged files still meets the snapshot check.
    resealed = session_digest(session.directory)
    with pytest.raises(ValueError, match="snapshot"):
        verify_session(session.directory, resealed)


def test_verify_rechecks_links_from_manifest(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    session = _verify_session(tmp_path, repo=repo)
    (repo / "other.md").write_text("[Use](doc.md#use)\n", encoding="utf-8")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert "inbound links changed since prepare" in result.issues
    assert result.applied is False


def _after[**P, R](action: Callable[[], None], function: Callable[P, R]) -> Callable[P, R]:
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        action()
        return function(*args, **kwargs)

    return wrapped


def test_refused_transfer_records_not_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _verify_session(tmp_path)
    _edit(session, "Run the installer once.", "Run the installer one time.")
    changed = VERIFY_DOC.replace("Open the app.", "Open the app now.")

    def edit_live() -> None:
        session.source.write_text(changed, encoding="utf-8")

    monkeypatch.setattr(
        session_module, "scan_document", _after(edit_live, session_module.scan_document)
    )
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert result.applied is False
    assert _recorded(session)["applied"] is False
    assert session.source.read_text("utf-8") == changed


def test_transfer_writes_through_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real.md"
    real.write_text("old\n", encoding="utf-8")
    link = tmp_path / "link.md"
    link.symlink_to(real)
    transfer(link, sha256(b"old\n").hexdigest(), b"new\n")
    assert link.is_symlink()
    assert real.read_bytes() == b"new\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link.md", "real.md"]


def test_limited_edit_outside_range_is_mismatch(tmp_path: Path) -> None:
    session = _verify_session(tmp_path, editable_lines=(5, 9))
    _edit(session, "# Guide", "# Manual")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert "bytes outside the editable range changed" in result.issues
    assert session.source.read_text("utf-8") == VERIFY_DOC


FROZEN_USE_LINE = 7


def test_limited_edit_inside_range_passes(tmp_path: Path) -> None:
    frozen = FrozenLines("use", FROZEN_USE_LINE, FROZEN_USE_LINE)
    session = _verify_session(tmp_path, editable_lines=(5, 5), protect_lines=(frozen,))
    _edit(session, "Run the installer once.", "Run the installer one single time.")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    mapped = read_json(session.directory / "candidate-contract.json")
    candidate = session.candidate.read_bytes()
    assert mapped["source_sha256"] == sha256(candidate).hexdigest()
    region = records(mapped["regions"])[0]
    first, last = region["start"], region["end"]
    assert is_integer(first)
    assert is_integer(last)
    assert candidate[first:last] == b"## Use\n"
    bounds = mapped["editable"]
    assert is_list(bounds)
    start, end = bounds
    assert is_integer(start)
    assert is_integer(end)
    assert candidate[start:end] == b"Run the installer one single time.\n"


def test_apply_writes_candidate_and_keeps_mode(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    session.source.chmod(0o640)
    _edit(session, "Run the installer once.", "Run the installer one time.")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "pass"
    assert result.applied is True
    assert session.source.read_bytes() == session.candidate.read_bytes()
    assert stat.S_IMODE(session.source.stat().st_mode) == 0o640
    assert _recorded(session)["applied"] is True


def test_transfer_refuses_when_live_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "doc.md"
    target.write_text("old\n", encoding="utf-8")
    with pytest.raises(TransferRefusedError):
        transfer(target, sha256(b"other\n").hexdigest(), b"new\n")
    assert target.read_bytes() == b"old\n"

    original = Path.chmod

    def chmod_then_edit(path: Path, mode: int) -> None:
        target.write_text("edited\n", encoding="utf-8")
        original(path, mode)

    monkeypatch.setattr(Path, "chmod", chmod_then_edit)
    with pytest.raises(TransferRefusedError):
        transfer(target, sha256(b"old\n").hexdigest(), b"new\n")
    assert target.read_bytes() == b"edited\n"
    assert [p.name for p in tmp_path.iterdir()] == ["doc.md"]


def test_failed_read_back_reports_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _verify_session(tmp_path)
    _edit(session, "Run the installer once.", "Run the installer one time.")
    original = Path.replace

    def replace_then_damage(path: Path, target: Path) -> Path:
        replaced = original(path, target)
        replaced.write_text("damaged\n", encoding="utf-8")
        return replaced

    monkeypatch.setattr(Path, "replace", replace_then_damage)
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert result.applied is True
    assert "live file differs after copy; restore it from source.snapshot" in result.issues
    assert _recorded(session)["applied"] is True


def test_verify_never_changes_candidate(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    _edit(
        session,
        "Run the installer once.",
        "Run the installer once and then, after a very long wait that covers every"
        " corner of the setup and every rule we could think of, run it again"
        " without any further delay or change at all.",
    )
    before = sha256(session.candidate.read_bytes()).hexdigest()
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.advisories is not None
    assert result.advisories > 0
    assert sha256(session.candidate.read_bytes()).hexdigest() == before
    scan = read_json(session.directory / "final-scan.json")
    assert scan["findings"]


def test_mapping_accepts_protected_bytes_only_at_line_start() -> None:
    before = b"Intro.\n\n## Goal\n\nBody.\n"
    contract: dict[str, object] = {
        "schema": 1,
        "source_sha256": sha256(before).hexdigest(),
        "regions": [{"key": "goal", "start": 8, "end": 16}],
        "anchor_lines": [],
        "anchor_issues": [],
    }
    candidate = b"Intro ## Goal\n\n## Goal\n\nBody.\n"
    mapped, issues = map_candidate_contract(before, contract, candidate)
    assert mapped["regions"] == [{"key": "goal", "start": 15, "end": 23}]
    assert issues == ("protected region goal has 2 copies, was 1",)
    assert "editable" not in mapped

    _, missing = map_candidate_contract(before, contract, b"Intro ## Goal\n")
    assert missing == ("protected region goal not found",)


LINK_CARD = "# Card\n\nFollow F9 before accepting.\n"
LINK_ARCHIVE = "# Archive\n\n### F9 — Compliance bridge (§6.4)\n\nBody.\n"
F9_LINK = "[F9, the compliance bridge (§6.4)](../evidence/archive.md#f9--compliance-bridge-64)"


def _link_session(tmp_path: Path) -> Session:
    cards = tmp_path / "cards"
    evidence = tmp_path / "evidence"
    cards.mkdir()
    evidence.mkdir()
    (evidence / "archive.md").write_text(LINK_ARCHIVE, encoding="utf-8")
    (evidence / "other.md").write_text("# Other\n\n## Part\n", encoding="utf-8")
    doc = cards / "a.md"
    doc.write_text(LINK_CARD, encoding="utf-8")
    return _prepare(
        doc,
        tmp_path / "session",
        definition_sources=(evidence / "archive.md",),
    )


def test_prepare_records_offered_links(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    manifest = read_json(session.directory / "manifest.json")
    archive = str((tmp_path / "evidence" / "archive.md").resolve())
    assert manifest["offered_links"] == [{"file": archive}]


def test_offered_definition_link_passes(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    _edit(session, "F9", F9_LINK)
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    destination = "../evidence/archive.md#f9--compliance-bridge-64"
    assert result.accepted_links == (destination,)
    assert _recorded(session)["accepted_links"] == [destination]
    unwrapped = (session.directory / "candidate.unwrapped").read_text("utf-8")
    assert "Follow F9, the compliance bridge (§6.4) before accepting." in unwrapped


def test_link_to_unoffered_file_is_mismatch(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    _edit(session, "F9", "[F9](../evidence/other.md#part)")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "added link ../evidence/other.md#part was not offered by the brief" in result.issues


def test_link_to_missing_heading_is_mismatch(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    _edit(session, "F9", "[F9](../evidence/archive.md#nope)")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "added link ../evidence/archive.md#nope was not offered by the brief" in result.issues


def test_removed_existing_link_is_still_mismatch(tmp_path: Path) -> None:
    cards = tmp_path / "cards"
    cards.mkdir()
    doc = cards / "a.md"
    doc.write_text("# Card\n\nSee [the plan](plan.md) now.\n", encoding="utf-8")
    session = _prepare(doc, tmp_path / "session")
    _edit(session, "[the plan](plan.md)", "the plan")
    assert (
        verify_session(session.directory, session.session_sha256, apply=False).status == "mismatch"
    )


def test_offered_link_does_not_hide_other_protected_changes(tmp_path: Path) -> None:
    cards = tmp_path / "cards"
    evidence = tmp_path / "evidence"
    cards.mkdir()
    evidence.mkdir()
    (evidence / "archive.md").write_text(LINK_ARCHIVE, encoding="utf-8")
    doc = cards / "a.md"
    doc.write_text(LINK_CARD + "\n```sh\nrun one\n```\n", encoding="utf-8")
    session = _prepare(doc, tmp_path / "session", definition_sources=(evidence / "archive.md",))
    _edit(session, "F9", F9_LINK)
    _edit(session, "run one", "run two")
    assert (
        verify_session(session.directory, session.session_sha256, apply=False).status == "mismatch"
    )


def test_apply_copies_candidate_with_links(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    _edit(session, "F9", F9_LINK)
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "pass", result
    assert result.applied is True
    assert F9_LINK in session.source.read_text("utf-8")


def test_offered_git_url_passes(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(BRIEF_DOC, encoding="utf-8")
    repo = _git_repo(tmp_path / "repo")
    session = _prepare(
        doc,
        tmp_path / "s",
        git_repo=repo,
        links=GitLinks(commit="https://example.test/c/{commit}"),
    )
    scan = read_json(session.scan)
    replacement = next(
        r["replacement"] for r in records(scan["git_references"]) if is_object(r["replacement"])
    )
    assert is_object(replacement)
    text = replacement["text"]
    assert isinstance(text, str)
    manifest = read_json(session.directory / "manifest.json")
    assert manifest["offered_links"] == [{"url": text.split("](")[1][:-1]}]
    label = text.split("](")[0][1:]
    _edit(session, label, text)
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    assert len(result.accepted_links) == 1


def test_link_with_query_is_mismatch(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    link = "[F9](../evidence/archive.md?payload=x#f9--compliance-bridge-64)"
    _edit(session, "F9", link)
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert any("was not offered by the brief" in i for i in result.issues)


def test_stale_unwrapped_file_is_removed(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    original = session.candidate.read_text("utf-8")
    _edit(session, "F9", F9_LINK)
    assert verify_session(session.directory, session.session_sha256, apply=False).status == "pass"
    assert (session.directory / "candidate.unwrapped").exists()
    session.candidate.write_text(original, encoding="utf-8")
    assert verify_session(session.directory, session.session_sha256, apply=False).status == "pass"
    assert not (session.directory / "candidate.unwrapped").exists()


def test_existing_destination_plus_added_copy_passes(tmp_path: Path) -> None:
    cards = tmp_path / "cards"
    evidence = tmp_path / "evidence"
    cards.mkdir()
    evidence.mkdir()
    (evidence / "archive.md").write_text(LINK_ARCHIVE, encoding="utf-8")
    doc = cards / "a.md"
    target = "../evidence/archive.md#f9--compliance-bridge-64"
    doc.write_text(
        f"# Card\n\nSee [the archive]({target}).\n\nFollow F9 before accepting.\n",
        encoding="utf-8",
    )
    session = _prepare(doc, tmp_path / "session", definition_sources=(evidence / "archive.md",))
    _edit(session, "Follow F9", f"Follow {F9_LINK}")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    assert result.accepted_links == (target,)
    unwrapped = (session.directory / "candidate.unwrapped").read_text("utf-8")
    assert f"[the archive]({target})" in unwrapped
    assert "Follow F9, the compliance bridge (§6.4)" in unwrapped


def test_accepted_and_refused_links_together_are_mismatch(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    card = session.candidate.read_text("utf-8")
    session.candidate.write_text(
        card.replace("Follow F9", f"Follow {F9_LINK} and [x](../evidence/other.md)"),
        encoding="utf-8",
    )
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "added link ../evidence/other.md was not offered by the brief" in result.issues
    assert not any("archive.md" in i and "not offered" in i for i in result.issues)


def test_added_html_link_to_offered_file_is_mismatch(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    html = '<a href="../evidence/archive.md#f9--compliance-bridge-64">F9</a>'
    _edit(session, "F9", html)
    assert (
        verify_session(session.directory, session.session_sha256, apply=False).status == "mismatch"
    )


SHORT_F9_LINK = "[F9](../evidence/archive.md#f9--compliance-bridge-64)"


def _evidence_session(
    tmp_path: Path,
    text: str,
    *,
    repo: Path | None = None,
    protect_lines: tuple[FrozenLines, ...] = (),
    editable_lines: tuple[int, int] | None = None,
) -> Session:
    base = repo if repo is not None else tmp_path
    cards = base / "cards"
    evidence = base / "evidence"
    cards.mkdir()
    evidence.mkdir()
    (evidence / "archive.md").write_text(LINK_ARCHIVE, encoding="utf-8")
    doc = cards / "a.md"
    doc.write_text(text, encoding="utf-8")
    return _prepare(
        doc,
        tmp_path / "session",
        repo=repo,
        protect_lines=protect_lines,
        editable_lines=editable_lines,
        definition_sources=(evidence / "archive.md",),
    )


def _assert_refused(session: Session, original: str) -> None:
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch", result
    assert result.applied is False
    assert session.source.read_text("utf-8") == original


def test_link_inside_protected_lines_is_mismatch(tmp_path: Path) -> None:
    text = "# Card\n\nRule F9 stays.\n\nFollow F9 before accepting.\n"
    session = _evidence_session(tmp_path, text, protect_lines=(FrozenLines("rule", 3, 3),))
    _edit(session, "Rule F9", f"Rule {SHORT_F9_LINK}")
    _assert_refused(session, text)


def test_link_outside_limited_range_is_mismatch(tmp_path: Path) -> None:
    text = "# Card\n\nFixed F9 line.\n\nFollow F9 before accepting.\n"
    session = _evidence_session(tmp_path, text, editable_lines=(5, 5))
    _edit(session, "Fixed F9", f"Fixed {SHORT_F9_LINK}")
    _assert_refused(session, text)


def test_link_inside_linked_heading_is_mismatch(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    (repo / "other.md").write_text("[Go](cards/a.md#follow-f9)\n", encoding="utf-8")
    text = "# Card\n\n## Follow F9\n\nFollow F9 before accepting.\n"
    session = _evidence_session(tmp_path, text, repo=repo)
    assert read_json(session.contract)["anchor_lines"] == [3]
    _edit(session, "## Follow F9", f"## Follow {SHORT_F9_LINK}")
    _assert_refused(session, text)


def test_link_inside_table_cell_is_mismatch(tmp_path: Path) -> None:
    text = "# Card\n\nFollow F9 before accepting.\n\n| Step | Rule |\n| --- | --- |\n| One | F9 |\n"
    session = _evidence_session(tmp_path, text)
    _edit(session, "| F9 |", f"| {SHORT_F9_LINK} |")
    _assert_refused(session, text)


def test_link_wrapping_a_whole_protected_line_is_mismatch(tmp_path: Path) -> None:
    text = "# Card\n\nFollow F9 before\nF9\naccepting.\n"
    session = _evidence_session(tmp_path, text, protect_lines=(FrozenLines("id", 4, 4),))
    _edit(
        session,
        "before\nF9\naccepting.",
        "before [\nF9\n](../evidence/archive.md#f9--compliance-bridge-64) accepting.",
    )
    _assert_refused(session, text)


def test_short_link_in_editable_prose_still_passes(tmp_path: Path) -> None:
    text = "# Card\n\nRule F9 stays.\n\nFollow F9 before accepting.\n"
    session = _evidence_session(tmp_path, text, protect_lines=(FrozenLines("rule", 3, 3),))
    _edit(session, "Follow F9", f"Follow {SHORT_F9_LINK}")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "pass", result
    assert result.applied is True


def test_inline_links_locate_prose_links_by_source_bytes() -> None:
    source = (
        b"---\ntitle: x\n---\n# A [h](x.md)\n\n> See [lab\n> el](y.md#f) and [r][ref].\n\n"
        b"[ref]: z.md\n\n| [t](t.md) |\n|---|\n\n![alt [i](i.md)](p.png)\n"
    )
    found = [
        (
            link.destination,
            source[link.span[0] : link.span[1]],
            source[link.label[0] : link.label[1]],
            link.heading_line,
        )
        for link in inline_links(source)
    ]
    assert found == [
        ("x.md", b"[h](x.md)", b"h", 4),
        ("y.md#f", b"[lab\n> el](y.md#f)", b"lab\n> el", None),
        ("z.md", b"[r][ref]", b"r", None),
    ]


def _rewrite_json(path: Path, key: str, value: object) -> None:
    data: dict[str, object] = read_json(path)
    data[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")


def test_prepare_returns_session_digest(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    assert session.session_sha256 == session_digest(session.directory)
    assert len(session.session_sha256) == 64


def test_emptied_regions_are_refused(tmp_path: Path) -> None:
    session = _verify_session(tmp_path, protect_lines=(FrozenLines("run-line", 5, 5),))
    _rewrite_json(session.contract, "regions", [])
    _edit(session, "Run the installer once.", "Changed.")
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)
    assert not (session.directory / "verification.json").exists()


def test_added_offered_url_is_refused(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    _rewrite_json(
        session.directory / "manifest.json", "offered_links", [{"url": "https://evil.test/"}]
    )
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)


def test_offered_links_must_match_the_scan(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    manifest = session.directory / "manifest.json"
    _rewrite_json(manifest, "offered_links", [{"url": "https://evil.test/"}])
    with pytest.raises(ValueError, match="offered links"):
        verify_session(session.directory, session_digest(session.directory))


def test_edited_manifest_source_is_refused(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    other = tmp_path / "other.md"
    other.write_text(VERIFY_DOC, encoding="utf-8")
    _rewrite_json(session.directory / "manifest.json", "source", str(other))
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)
    assert other.read_text("utf-8") == VERIFY_DOC


def test_bad_session_digest_is_refused(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, "0" * 64)


def test_missing_session_is_refused(tmp_path: Path) -> None:
    with pytest.raises(OSError, match="absent"):
        verify_session(tmp_path / "absent", "0" * 64)


def test_damaged_session_is_refused(tmp_path: Path) -> None:
    session = _verify_session(tmp_path)
    session.snapshot.write_text("# Other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)


def test_failed_verify_clears_previous_outputs(tmp_path: Path) -> None:
    session = _link_session(tmp_path)
    _edit(session, "F9", F9_LINK)
    digest = session.session_sha256
    assert verify_session(session.directory, digest).status == "pass"
    outputs = ("verification.json", "final-scan.json", "candidate.unwrapped")
    assert all((session.directory / name).exists() for name in outputs)
    session.snapshot.write_text("# Other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, digest)
    assert not any((session.directory / name).exists() for name in outputs)


def test_transfer_os_error_before_replace_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    missing = tmp_path / "missing.md"
    with pytest.raises(TransferRefusedError):
        transfer(missing, sha256(b"").hexdigest(), b"new\n")

    session = _verify_session(tmp_path)
    _edit(session, "Run the installer once.", "Run the installer one time.")

    def no_space(*_args: object, **_kwargs: object) -> tuple[int, str]:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tempfile, "mkstemp", no_space)
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert result.applied is False
    assert any("No space left" in issue for issue in result.issues)
    assert _recorded(session)["status"] == "source-changed"
    assert _recorded(session)["applied"] is False
    assert session.source.read_text("utf-8") == VERIFY_DOC


def test_transfer_flushes_the_real_folder_after_the_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    real = folder / "real.md"
    real.write_text("old\n", encoding="utf-8")
    link = tmp_path / "link.md"
    link.symlink_to(real)
    original = os.fsync
    # Each call records whether it flushed a folder, which one, and what the
    # live file held at that moment, so the order against the replace shows.
    calls: list[tuple[bool, tuple[int, int], bytes]] = []

    def record(descriptor: int) -> None:
        info = os.fstat(descriptor)
        calls.append((stat.S_ISDIR(info.st_mode), (info.st_dev, info.st_ino), real.read_bytes()))
        original(descriptor)

    monkeypatch.setattr(os, "fsync", record)
    transfer(link, sha256(b"old\n").hexdigest(), b"new\n")
    folders = [(identity, live) for is_dir, identity, live in calls if is_dir]
    expected = (folder.stat().st_dev, folder.stat().st_ino)
    assert folders == [(expected, b"new\n")]
    assert [is_dir for is_dir, _, _ in calls] == [False, True]


def test_failed_folder_flush_reports_applied_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _verify_session(tmp_path)
    _edit(session, "Run the installer once.", "Run the installer one time.")
    original = os.fsync

    def fail_on_folder(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(5, "Input/output error")
        original(descriptor)

    monkeypatch.setattr(os, "fsync", fail_on_folder)
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert result.applied is True
    assert any("Could not flush" in issue for issue in result.issues)
    assert "live file holds the candidate, but a crash could undo the copy" in result.issues
    assert "one time" in session.source.read_text("utf-8")
    assert _recorded(session)["applied"] is True


def test_brief_says_why_a_missing_commit_is_asked_about(tmp_path: Path) -> None:
    scan: dict[str, object] = {
        "source_sha256": "0" * 64,
        "git_references": [
            {
                "reference": "5585d27",
                "line": 3,
                "column": 4,
                "role": None,
                "replacement": None,
                "commits": [{"input": "5585d27", "status": "missing"}],
            }
        ],
    }
    brief = render_brief(scan, {"regions": []}, tmp_path / "doc.md")
    assert (
        "- Line 3:4 5585d27: 5585d27 missing. The scanned repository has no such"
        " object. If it is a commit in another repository, name that repository"
        " and scan it with --git-repo; otherwise say what it identifies."
    ) in brief


def _fail_folder_fsync(monkeypatch: pytest.MonkeyPatch, code: int) -> list[int]:
    original = os.fsync
    failed: list[int] = []

    def fsync(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            failed.append(code)
            raise OSError(code, os.strerror(code))
        original(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    return failed


@pytest.mark.parametrize(
    "code",
    [errno.EINVAL, errno.ENOTSUP, errno.EACCES, errno.EBADF, errno.ENOTDIR],
)
def test_transfer_skips_a_folder_flush_the_platform_cannot_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    real = tmp_path / "real.md"
    real.write_text("old\n", encoding="utf-8")
    failed = _fail_folder_fsync(monkeypatch, code)
    transfer(real, sha256(b"old\n").hexdigest(), b"new\n")
    assert failed == [code]
    assert real.read_bytes() == b"new\n"


def test_transfer_raises_on_a_folder_flush_io_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real.md"
    real.write_text("old\n", encoding="utf-8")
    _ = _fail_folder_fsync(monkeypatch, errno.EIO)
    with pytest.raises(TransferSyncError, match="Could not flush"):
        transfer(real, sha256(b"old\n").hexdigest(), b"new\n")
    assert real.read_bytes() == b"new\n"


def test_transfer_reads_back_before_the_folder_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real.md"
    real.write_text("old\n", encoding="utf-8")
    original = Path.replace

    def replace_then_damage(path: Path, target: Path) -> Path:
        replaced = original(path, target)
        replaced.write_text("damaged\n", encoding="utf-8")
        return replaced

    monkeypatch.setattr(Path, "replace", replace_then_damage)
    failed = _fail_folder_fsync(monkeypatch, errno.EIO)
    with pytest.raises(TransferReadBackError):
        transfer(real, sha256(b"old\n").hexdigest(), b"new\n")
    assert failed == []
