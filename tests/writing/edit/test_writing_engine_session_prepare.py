"""Edit-session contracts, prepare and the brief it writes."""

from __future__ import annotations

import json
import os
import stat
from hashlib import sha256
from pathlib import Path

import pytest

from agent_practice_docs.core.version import __version__
from agent_practice_docs.writing.check.contract import read_json
from agent_practice_docs.writing.check.inbound import InboundLinks, LinkedHeading, heading_slugs
from agent_practice_docs.writing.edit import session as session_module
from agent_practice_docs.writing.edit.contract_lines import (
    FrozenLines,
    build_contract,
    line_span,
    parse_protect_lines,
    region_lines,
)
from agent_practice_docs.writing.scan.git_resolve import GitLinks
from agent_practice_docs.writing.standard import FrozenRegion
from tests.writing.writing_engine_support import (
    BRIEF_DOC,
    committed_git_repo,
    edit_candidate,
    prepare_with_options,
    scan_report,
    verify_session,
)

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


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "writing"


def test_scan_output_unchanged_by_refactor(tmp_path: Path) -> None:
    """The scan data that scan.json holds matches the checker's golden, plus resolved_references."""
    doc = tmp_path / "doc.md"
    doc.write_bytes((FIXTURES / "scan-doc.md").read_bytes().replace(b"\r\n", b"\n"))
    repo = committed_git_repo(tmp_path / "repo")
    data = scan_report(
        doc, "--git-repo", str(repo), "--commit-url-template", "https://example.test/c/{commit}"
    )
    rendered = json.dumps(data, ensure_ascii=False, indent=2).replace(
        json.dumps(str(doc.resolve()))[1:-1], "{DOC}"
    )
    assert rendered + "\n" == (FIXTURES / "scan-golden.json").read_text(encoding="utf-8")


def test_prepare_writes_bound_session(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(SCAN_DOC, encoding="utf-8")
    session = prepare_with_options(doc, tmp_path / "session")
    for path in (
        session.snapshot,
        session.contract,
        session.scan,
        session.brief,
        session.candidate,
        session.directory / "manifest.json",
    ):
        assert path.is_file()
        if os.name != "nt":
            assert stat.S_IMODE(path.stat().st_mode) == 0o644
    if os.name != "nt":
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
    repo = committed_git_repo(tmp_path / "repo")
    doc = repo / "doc.md"
    doc.write_text("# A\n\nBody text.\n\nMore text.\n", encoding="utf-8")
    session = prepare_with_options(doc, tmp_path / "s", repo=repo, editable_lines=(3, 5))
    manifest = read_json(session.directory / "manifest.json")
    assert manifest["mode"] == "limited"
    assert manifest["repo"] == str(repo.resolve())
    assert "reference_sources" not in manifest


def test_prepare_applies_computed_agent_practice_docs_regions(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("---\ntitle: x\n---\n\nBody text here.\n", encoding="utf-8", newline="\n")
    session = prepare_with_options(doc, tmp_path / "s")
    contract = read_json(session.contract)
    assert contract["regions"] == [{"key": "frontmatter:1", "start": 0, "end": 17}]
    assert "frontmatter:1" in session.brief.read_text("utf-8")
    assert read_json(session.directory / "manifest.json")["mode"] == "whole"


def test_prepare_freezes_linked_heading_as_a_region(tmp_path: Path) -> None:
    repo = committed_git_repo(tmp_path / "repo")
    doc = repo / "doc.md"
    doc.write_text("# A\n\n## Steps\n\nBody.\n", encoding="utf-8", newline="\n")
    (repo / "other.md").write_text("[s](doc.md#steps)\n", encoding="utf-8", newline="\n")
    contract = read_json(prepare_with_options(doc, tmp_path / "s", repo=repo).contract)
    assert contract["regions"] == [{"key": "linked_heading:steps", "start": 5, "end": 14}]
    assert contract["linked_headings"] == [
        {"slug": "steps", "line": 3, "linked_from": ["other.md"]}
    ]
    ranged = read_json(
        prepare_with_options(doc, tmp_path / "r", repo=repo, editable_lines=(3, 5)).contract
    )
    assert ranged["regions"] == []
    assert ranged["anchor_lines"] == [3]


def test_linked_heading_in_editable_range_rejects_rename(tmp_path: Path) -> None:
    repo = committed_git_repo(tmp_path / "repo")
    doc = repo / "doc.md"
    original = "# A\n\n## Steps\n\nBody.\n"
    doc.write_text(original, encoding="utf-8")
    (repo / "other.md").write_text("[s](doc.md#steps)\n", encoding="utf-8")
    session = prepare_with_options(doc, tmp_path / "s", repo=repo, editable_lines=(3, 5))
    assert read_json(session.contract)["regions"] == []
    edit_candidate(session, "## Steps", "## Stages")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert "linked heading #steps missing" in result.issues
    assert result.applied is False
    assert doc.read_text("utf-8") == original


def test_required_and_linked_heading_in_editable_range_is_refused(tmp_path: Path) -> None:
    repo = committed_git_repo(tmp_path / "repo")
    (repo / "agent-practice-docs.toml").write_text(
        '[workflow]\nenabled = true\n\n[workflow.required_sections]\nspec = ["Steps"]\n',
        encoding="utf-8",
    )
    doc = repo / "doc.md"
    doc.write_text("---\nkind: spec\n---\n\n## Steps\n\nBody.\n", encoding="utf-8", newline="\n")
    (repo / "other.md").write_text("[s](doc.md#steps)\n", encoding="utf-8", newline="\n")
    contract = read_json(prepare_with_options(doc, tmp_path / "whole", repo=repo).contract)
    assert contract["regions"] == [
        {"key": "frontmatter:1", "start": 0, "end": 19},
        {"key": "required_heading:steps", "start": 20, "end": 29},
    ]
    directory = tmp_path / "s"
    with pytest.raises(ValueError, match="editable range overlaps"):
        prepare_with_options(doc, directory, repo=repo, editable_lines=(5, 7))
    assert not directory.exists()


def test_prepare_refuses_nonempty_directory(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("Body.\n", encoding="utf-8")
    directory = tmp_path / "session"
    directory.mkdir()
    (directory / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not empty"):
        prepare_with_options(doc, directory)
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
        prepare_with_options(doc, tmp_path / "s", repo=repo)


def _section(brief: str, heading: str) -> str:
    parts = brief.split(f"## {heading}\n", 1)[1]
    return parts.split("\n## ", 1)[0]


def test_brief_separates_suggestions_from_questions(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(BRIEF_DOC, encoding="utf-8")
    defs = tmp_path / "defs.md"
    defs.write_text("## D6: Offsite copy\n", encoding="utf-8")
    repo = committed_git_repo(tmp_path / "repo")
    session = prepare_with_options(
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
    brief = prepare_with_options(doc, tmp_path / "s", definition_sources=(defs,)).brief.read_text(
        "utf-8"
    )
    cell = "Table cell at line"
    assert "bare-plan-id" in _section(brief, "Questions for the author")
    assert cell in _section(brief, "Questions for the author")
    assert "E2" not in _section(brief, "Suggestions")


def test_unresolved_table_id_is_asked_once(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(BRIEF_DOC, encoding="utf-8")
    brief = prepare_with_options(doc, tmp_path / "s").brief.read_text("utf-8")
    questions = _section(brief, "Questions for the author")
    assert questions.count("E2") == 1
    assert "E2 at 11:7: what does this identify" in questions
    assert "Table cell at line" not in questions


def test_mode_is_limited_only_with_an_editable_range(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("# A\n\nBody text.\n\nMore text.\n", encoding="utf-8")
    frozen = prepare_with_options(doc, tmp_path / "a", protect_lines=(FrozenLines("head", 1, 1),))
    ranged = prepare_with_options(doc, tmp_path / "b", editable_lines=(3, 5))
    modes = [read_json(s.directory / "manifest.json")["mode"] for s in (frozen, ranged)]
    assert modes == ["whole", "limited"]


def test_failed_prepare_leaves_no_session_folder(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("Body text here.\n", encoding="utf-8")
    directory = tmp_path / "session"
    with pytest.raises(ValueError, match="out of range"):
        prepare_with_options(doc, directory, protect_lines=(FrozenLines("x", 1, 5),))
    assert not directory.exists()
    assert prepare_with_options(doc, directory).brief.is_file()


def test_brief_leaves_conflicting_definitions_unchanged(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text("D5: Offsite copy\n\nUse D5.\n", encoding="utf-8")
    one = tmp_path / "one.md"
    one.write_text("## D5: Nightly job\n", encoding="utf-8")
    brief = prepare_with_options(doc, tmp_path / "s", definition_sources=(one,)).brief
    text = brief.read_text("utf-8")
    assert "D5" in _section(text, "Leave unchanged")
    assert "D5" not in _section(text, "Questions for the author")
