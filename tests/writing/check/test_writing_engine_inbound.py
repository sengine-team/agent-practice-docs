"""Linked headings: every repo link source freezes the heading it names."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.type_defs import is_list, is_object
from agent_practice_docs.writing.check.contract import read_json
from agent_practice_docs.writing.check.inbound import (
    InboundLinks,
    InboundUnavailableError,
    LinkedHeading,
    inbound_fragment_map,
    inbound_fragments,
    linked_headings,
)
from agent_practice_docs.writing.check.report import draft_scope
from tests.writing.writing_engine_support import prepare_session, verify_session

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.edit.session import Session

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
}

STEPS_DOC = "# Doc\n\n## Steps\n\nRun the tool once.\n\n## Use\n\nOpen the app.\n"


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], env={**os.environ, **GIT_ENV}, check=True)
    return path


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _prepare(doc: Path, session: Path, repo: Path | None) -> Session:
    args = ["--repo", str(repo)] if repo is not None else []
    return prepare_session(doc, session, *args)


def _rename_is_mismatch(session: Session, old: str, new: str, *, nth: int = 1) -> None:
    text = session.candidate.read_text("utf-8")
    parts = text.split(old)
    assert len(parts) > nth, f"{old!r} occurs fewer than {nth} times"
    edited = old.join(parts[:nth]) + new + old.join(parts[nth:])
    session.candidate.write_text(edited, encoding="utf-8")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch", result
    assert result.applied is False
    assert session.source.read_text("utf-8") == text


def _anchor_lines(session: Session) -> object:
    return read_json(session.contract)["anchor_lines"]


def _linked_from(session: Session, line: int) -> list[object]:
    records = read_json(session.contract)["linked_headings"]
    assert is_list(records)
    for record in records:
        assert is_object(record)
        if record.get("line") == line:
            sources = record.get("linked_from")
            assert is_list(sources)
            return list(sources)
    raise AssertionError(f"no linked heading at line {line}")


def test_heading_linked_from_excluded_file_is_frozen(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    _write(repo / "agent-practice-docs.toml", 'exclude = ["notes/**"]\n')
    doc = _write(repo / "doc.md", STEPS_DOC)
    _write(repo / "notes" / "n.md", "[Steps](../doc.md#steps)\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    assert _linked_from(session, 3) == ["notes/n.md"]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_heading_linked_from_ignore_marked_file_is_frozen(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", STEPS_DOC)
    _write(repo / "other.md", "<!-- agent-practice-docs: ignore -->\n\n[Steps](doc.md#steps)\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_heading_linked_from_dot_markdown_file_is_frozen(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", STEPS_DOC)
    _write(repo / "other.MARKDOWN", "[Steps](doc.md#steps)\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    assert _linked_from(session, 3) == ["other.MARKDOWN"]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_heading_linked_by_html_anchor_is_frozen(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", STEPS_DOC)
    _write(repo / "other.md", '<p>\n<a href="doc.md#steps">Steps</a>\n</p>\n')
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_heading_linked_by_percent_encoded_fragment_is_frozen(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", "# Doc\n\n## Café\n\nOrder a drink.\n")
    _write(repo / "other.md", "[Café](doc.md#caf%C3%A9)\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    _rename_is_mismatch(session, "## Café", "## Coffee")


def test_heading_linked_by_self_link_is_frozen(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", STEPS_DOC + "\nSee [the steps](#steps).\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    assert _linked_from(session, 3) == ["doc.md"]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_heading_linked_from_reference_source_is_frozen(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    _write(repo / "agent-practice-docs.toml", 'reference_include = ["src/**"]\n')
    doc = _write(repo / "docs" / "doc.md", STEPS_DOC)
    _write(repo / "src" / "tool.py", "# See docs/doc.md#steps for the order.\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    assert _linked_from(session, 3) == ["src/tool.py"]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_heading_with_link_frozen_by_github_fragment(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", "# Doc\n\n## See [guide](g.md)\n\nRead it first.\n")
    _write(repo / "g.md", "# Guide\n")
    _write(repo / "other.md", "[See the guide](doc.md#see-guide)\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    _rename_is_mismatch(session, "## See [guide]", "## Read [guide]")


def test_duplicate_heading_suffix_freezes_second(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", "# Doc\n\n## Steps\n\nFirst.\n\n## Steps\n\nSecond.\n")
    _write(repo / "other.md", "[Second steps](doc.md#steps-1)\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [7]
    _rename_is_mismatch(session, "## Steps", "## Stages", nth=2)


def test_new_inbound_link_after_prepare_is_source_changed(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", STEPS_DOC)
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == []
    _write(repo / "other.md", "[Steps](doc.md#steps)\n")
    text = session.candidate.read_text("utf-8")
    session.candidate.write_text(text.replace("once", "one time"), encoding="utf-8")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert "inbound links changed since prepare" in result.issues
    assert result.applied is False
    assert doc.read_text("utf-8") == STEPS_DOC


def test_filesystem_mode_walks_tree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write(repo / "agent-practice-docs.toml", 'mode = "fs"\n')
    doc = _write(repo / "doc.md", STEPS_DOC)
    _write(repo / "deep" / "nested" / "n.md", "[Steps](../../doc.md#steps)\n")
    _write(repo / ".git" / "stale.md", "[Use](../doc.md#use)\n")
    session = _prepare(doc, tmp_path / "session", repo)
    assert _anchor_lines(session) == [3]
    assert _linked_from(session, 3) == ["deep/nested/n.md"]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_unlistable_repo_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "doc.md", STEPS_DOC)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "missing"))
    with pytest.raises(InboundUnavailableError):
        linked_headings(doc, doc.read_bytes(), repo, Config())
    directory = tmp_path / "session"
    with pytest.raises(ValueError, match="list"):
        _prepare(doc, directory, repo)
    assert not directory.exists()
    # check stays advisory: the inbound part reports partial coverage instead.
    scope, contract = draft_scope(doc, doc.read_bytes(), None, repo)
    assert scope.issues
    assert any("could not list" in issue.lower() for issue in contract.anchor_issues)


def test_off_repo_uses_self_links_only(tmp_path: Path) -> None:
    doc = _write(tmp_path / "loose" / "doc.md", STEPS_DOC + "\nSee [the steps](#steps).\n")
    _write(tmp_path / "loose" / "other.md", "[Use](doc.md#use)\n")
    result = linked_headings(doc, doc.read_bytes(), None, Config())
    assert result == InboundLinks((LinkedHeading("steps", 3, ("doc.md",)),), ())
    session = _prepare(doc, tmp_path / "session", None)
    assert _anchor_lines(session) == [3]
    _rename_is_mismatch(session, "## Steps", "## Stages")


def test_reference_source_mention_of_other_file_freezes_nothing(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    _write(repo / "agent-practice-docs.toml", 'reference_include = ["src/**"]\n')
    doc = _write(repo / "docs" / "doc.md", STEPS_DOC)
    _write(repo / "docs" / "other.md", STEPS_DOC)
    _write(repo / "src" / "tool.py", "# See docs/other.md#steps for the order.\n")
    result = linked_headings(doc, doc.read_bytes(), repo, Config(reference_include=["src/**"]))
    assert result == InboundLinks((), ())


def test_reference_source_missing_heading_freezes_nothing(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "docs" / "doc.md", STEPS_DOC)
    _write(repo / "src" / "tool.py", "# See docs/doc.md#nope for the order.\n")
    result = linked_headings(doc, doc.read_bytes(), repo, Config(reference_include=["src/**"]))
    assert result.headings == ()
    assert result.issues == ("src/tool.py: unresolved backlink fragment #nope.",)


def test_inbound_fragments_include_unmatched_and_skip_unrelated(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = _write(repo / "docs" / "doc.md", STEPS_DOC)
    _write(repo / "docs" / "a.md", "[s](doc.md#steps) and [gone](doc.md#renamed)\n")
    _write(repo / "docs" / "b.md", "[x](other.md#elsewhere)\n")
    _write(repo / "docs" / "other.md", "# Other\n")
    found = inbound_fragments(doc, doc.read_bytes(), repo, Config())
    assert found == frozenset({"steps", "renamed"})
    linked = linked_headings(doc, doc.read_bytes(), repo, Config())
    assert {h.slug for h in linked.headings} <= found


def test_missing_declared_link_source_is_an_issue(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    doc = repo / "doc.md"
    doc.write_text(STEPS_DOC, encoding="utf-8")
    gone = repo / "generated.md"
    found = linked_headings(doc, doc.read_bytes(), repo, Config(), link_sources=(gone,))
    assert found.headings == ()
    assert found.issues == ("generated.md: declared link source is missing.",)


def test_fragment_map_agrees_with_inbound_fragments(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    files = {
        "doc.md": STEPS_DOC + "\nBack to [steps](#steps) and [gone](#gone).\n",
        "guide.markdown": '<a href="doc.md#use">use</a> and [x](sub/page.md#top)\n',
        "sub/page.md": "# Top\n\n[up](../doc.md#steps) [abs](/doc.md#caf%C3%A9)\n",
        "tool.py": '"""See docs: doc.md#use and sub/page.md#top."""\n',
        "generated.md": "[ignored](doc.md#ignored)\n",
        ".gitignore": "generated.md\n",
    }
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    declared = (repo.resolve() / "generated.md",)
    found = inbound_fragment_map(repo, Config(), link_sources=declared)
    for name in ("doc.md", "guide.markdown", "sub/page.md"):
        path = repo / name
        expected = inbound_fragments(path, path.read_bytes(), repo, Config(), link_sources=declared)
        assert found.get(name, frozenset()) == expected, name
    assert found["doc.md"] == {"steps", "gone", "use", "café", "ignored"}
