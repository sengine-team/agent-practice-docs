"""Links an edit session offers, and links added in protected or limited text."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_object, records
from agent_practice_docs.writing.check.contract import read_json
from agent_practice_docs.writing.edit.contract_lines import FrozenLines
from agent_practice_docs.writing.scan.git_resolve import GitLinks
from agent_practice_docs.writing.scan.inline_links import inline_links
from tests.writing.writing_engine_support import (
    BRIEF_DOC,
    F9_LINK,
    LINK_ARCHIVE,
    LINK_CARD,
    committed_git_repo,
    edit_candidate,
    prepare_link_session,
    prepare_with_options,
    recorded_verification,
    verify_session,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.edit.session import Session


def test_prepare_records_offered_links(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    manifest = read_json(session.directory / "manifest.json")
    archive = str((tmp_path / "evidence" / "archive.md").resolve())
    assert manifest["offered_links"] == [{"file": archive}]


def test_offered_definition_link_passes(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    edit_candidate(session, "F9", F9_LINK)
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    destination = "../evidence/archive.md#f9--compliance-bridge-64"
    assert result.accepted_links == (destination,)
    assert recorded_verification(session)["accepted_links"] == [destination]
    unwrapped = (session.directory / "candidate.unwrapped").read_text("utf-8")
    assert "Follow F9, the compliance bridge (§6.4) before accepting." in unwrapped


def test_link_to_unoffered_file_is_mismatch(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    edit_candidate(session, "F9", "[F9](../evidence/other.md#part)")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "added link ../evidence/other.md#part was not offered by the brief" in result.issues


def test_link_to_missing_heading_is_mismatch(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    edit_candidate(session, "F9", "[F9](../evidence/archive.md#nope)")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "added link ../evidence/archive.md#nope was not offered by the brief" in result.issues


def test_removed_existing_link_is_still_mismatch(tmp_path: Path) -> None:
    cards = tmp_path / "cards"
    cards.mkdir()
    doc = cards / "a.md"
    doc.write_text("# Card\n\nSee [the plan](plan.md) now.\n", encoding="utf-8")
    session = prepare_with_options(doc, tmp_path / "session")
    edit_candidate(session, "[the plan](plan.md)", "the plan")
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
    session = prepare_with_options(
        doc, tmp_path / "session", definition_sources=(evidence / "archive.md",)
    )
    edit_candidate(session, "F9", F9_LINK)
    edit_candidate(session, "run one", "run two")
    assert (
        verify_session(session.directory, session.session_sha256, apply=False).status == "mismatch"
    )


def test_apply_copies_candidate_with_links(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    edit_candidate(session, "F9", F9_LINK)
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "pass", result
    assert result.applied is True
    assert F9_LINK in session.source.read_text("utf-8")


def test_offered_git_url_passes(tmp_path: Path) -> None:
    doc = tmp_path / "doc.md"
    doc.write_text(BRIEF_DOC, encoding="utf-8")
    repo = committed_git_repo(tmp_path / "repo")
    session = prepare_with_options(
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
    edit_candidate(session, label, text)
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    assert len(result.accepted_links) == 1


def test_link_with_query_is_mismatch(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    link = "[F9](../evidence/archive.md?payload=x#f9--compliance-bridge-64)"
    edit_candidate(session, "F9", link)
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert any("was not offered by the brief" in i for i in result.issues)


def test_stale_unwrapped_file_is_removed(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    original = session.candidate.read_text("utf-8")
    edit_candidate(session, "F9", F9_LINK)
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
    session = prepare_with_options(
        doc, tmp_path / "session", definition_sources=(evidence / "archive.md",)
    )
    edit_candidate(session, "Follow F9", f"Follow {F9_LINK}")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "pass", result
    assert result.accepted_links == (target,)
    unwrapped = (session.directory / "candidate.unwrapped").read_text("utf-8")
    assert f"[the archive]({target})" in unwrapped
    assert "Follow F9, the compliance bridge (§6.4)" in unwrapped


def test_accepted_and_refused_links_together_are_mismatch(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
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
    session = prepare_link_session(tmp_path)
    html = '<a href="../evidence/archive.md#f9--compliance-bridge-64">F9</a>'
    edit_candidate(session, "F9", html)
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
    (evidence / "archive.md").write_text(LINK_ARCHIVE, encoding="utf-8", newline="\n")
    doc = cards / "a.md"
    doc.write_text(text, encoding="utf-8", newline="\n")
    return prepare_with_options(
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
    edit_candidate(session, "Rule F9", f"Rule {SHORT_F9_LINK}")
    _assert_refused(session, text)


def test_link_outside_limited_range_is_mismatch(tmp_path: Path) -> None:
    text = "# Card\n\nFixed F9 line.\n\nFollow F9 before accepting.\n"
    session = _evidence_session(tmp_path, text, editable_lines=(5, 5))
    edit_candidate(session, "Fixed F9", f"Fixed {SHORT_F9_LINK}")
    _assert_refused(session, text)


def test_link_inside_linked_heading_is_mismatch(tmp_path: Path) -> None:
    repo = committed_git_repo(tmp_path / "repo")
    (repo / "other.md").write_text("[Go](cards/a.md#follow-f9)\n", encoding="utf-8")
    text = "# Card\n\n## Follow F9\n\nFollow F9 before accepting.\n"
    session = _evidence_session(tmp_path, text, repo=repo)
    assert read_json(session.contract)["anchor_lines"] == [3]
    edit_candidate(session, "## Follow F9", f"## Follow {SHORT_F9_LINK}")
    _assert_refused(session, text)


def test_link_inside_table_cell_is_mismatch(tmp_path: Path) -> None:
    text = "# Card\n\nFollow F9 before accepting.\n\n| Step | Rule |\n| --- | --- |\n| One | F9 |\n"
    session = _evidence_session(tmp_path, text)
    edit_candidate(session, "| F9 |", f"| {SHORT_F9_LINK} |")
    _assert_refused(session, text)


def test_link_wrapping_a_whole_protected_line_is_mismatch(tmp_path: Path) -> None:
    text = "# Card\n\nFollow F9 before\nF9\naccepting.\n"
    session = _evidence_session(tmp_path, text, protect_lines=(FrozenLines("id", 4, 4),))
    edit_candidate(
        session,
        "before\nF9\naccepting.",
        "before [\nF9\n](../evidence/archive.md#f9--compliance-bridge-64) accepting.",
    )
    _assert_refused(session, text)


def test_short_link_in_editable_prose_still_passes(tmp_path: Path) -> None:
    text = "# Card\n\nRule F9 stays.\n\nFollow F9 before accepting.\n"
    session = _evidence_session(tmp_path, text, protect_lines=(FrozenLines("rule", 3, 3),))
    edit_candidate(session, "Follow F9", f"Follow {SHORT_F9_LINK}")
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
