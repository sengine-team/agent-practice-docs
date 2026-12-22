"""Resolve written paths against the repo and offer links to them."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.type_defs import is_list, records
from agent_practice_docs.writing.check import resolve
from agent_practice_docs.writing.check.contract import read_json
from tests.writing.writing_engine_support import (
    findings_in,
    prepare_session,
    scan_report,
    verify_session,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.edit.session import Session

LONG_WORDS = (
    "the nightly job should run twice a day without any further delay or change at all today"
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _repo(tmp_path: Path, files: dict[str, str], *, track: bool = True) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if track:
        _git(repo, "add", "-A")
    return repo


def _scan(repo: Path, doc: str) -> dict[str, object]:
    return scan_report(repo / doc, "--repo", str(repo))


def _flagged(data: dict[str, object]) -> list[str]:
    return [str(f["evidence"]) for f in findings_in(data)]


def _resolved(data: dict[str, object]) -> list[dict[str, object]]:
    return records(data["resolved_references"])


def _offers(data: dict[str, object]) -> list[object]:
    return [r["offer_link"] for r in _resolved(data)]


def test_tracked_doc_path_is_not_flagged_and_offered(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n", "docs/b.md": "`docs/a.md`\n"})
    data = _scan(repo, "docs/b.md")
    assert _flagged(data) == []
    (record,) = _resolved(data)
    assert record["text"] == "docs/a.md"
    assert record["target"] == {"path": "docs/a.md", "heading": None, "tracked": True}
    assert record["offer_link"] == "a.md"
    assert record["occurrences"] == [{"line": 1, "column": 2}]


def test_heading_path_is_not_flagged_and_offered(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n## Steps\n", "b.md": "`docs/a.md#steps`\n"})
    data = _scan(repo, "b.md")
    assert _flagged(data) == []
    (record,) = _resolved(data)
    assert str(record["offer_link"]).endswith("#steps")
    assert record["offer_link"] == "docs/a.md#steps"
    assert record["target"] == {"path": "docs/a.md", "heading": "steps", "tracked": True}


def test_tracked_non_markdown_path_is_offered(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"src/run.py": "x = 1\n", "a.md": "`src/run.py`\n"})
    data = _scan(repo, "a.md")
    assert _flagged(data) == []
    assert _offers(data) == ["src/run.py"]


def test_untracked_unignored_path_is_not_flagged_and_not_offered(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"a.md": "`new/draft.md`\n"})
    (repo / "new").mkdir()
    (repo / "new" / "draft.md").write_text("# D\n", encoding="utf-8")
    data = _scan(repo, "a.md")
    assert _flagged(data) == []
    (record,) = _resolved(data)
    assert record["target"] == {"path": "new/draft.md", "heading": None, "tracked": False}
    assert record["offer_link"] is None


def test_ignored_path_is_flagged(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {".gitignore": "build/\n", "a.md": "`build/out.log`\n"})
    (repo / "build").mkdir()
    (repo / "build" / "out.log").write_text("x\n", encoding="utf-8")
    data = _scan(repo, "a.md")
    assert _flagged(data) == ["build/out.log"]
    assert _resolved(data) == []


def test_path_outside_repo_is_flagged(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"a.md": "`../secret.md`\n"})
    (tmp_path / "secret.md").write_text("# S\n", encoding="utf-8")
    data = _scan(repo, "a.md")
    assert _flagged(data) == ["../secret.md"]
    assert _resolved(data) == []


def test_missing_heading_is_flagged(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n", "b.md": "`docs/a.md#nope`\n"})
    data = _scan(repo, "b.md")
    assert _flagged(data) == ["docs/a.md#nope"]
    assert _resolved(data) == []


def test_line_suffix_still_resolves(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n", "b.md": "`docs/a.md:12-14`\n"})
    data = _scan(repo, "b.md")
    assert _flagged(data) == []
    assert _offers(data) == ["docs/a.md"]


def test_offer_link_for_path_with_space(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path, {"docs/my notes.md": "# A\n\n## Two Words\n", "b.md": "See `docs/my notes.md`.\n"}
    )
    target = resolve.Target("docs/my notes.md", "two-words", tracked=True)
    assert resolve.offer_link(repo / "b.md", repo, target) == "docs/my%20notes.md#two-words"
    nested = resolve.Target("a/b.md", None, tracked=True)
    assert resolve.offer_link(repo / "docs" / "c.md", repo, nested) == "../a/b.md"


def test_untracked_policy_flag_enables_offers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, {"a.md": "`new.md`\n"})
    (repo / "new.md").write_text("# N\n", encoding="utf-8")
    assert _offers(_scan(repo, "a.md")) == [None]
    monkeypatch.setattr(resolve, "OFFER_LINKS_TO_UNTRACKED", True)
    assert _offers(_scan(repo, "a.md")) == ["new.md"]


def test_reference_inside_a_link_label_gets_no_offer(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n", "b.md": "See [`docs/a.md`](x.md) now.\n"})
    assert _offers(_scan(repo, "b.md")) == [None]


def test_unreadable_repo_scans_document_only(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.md").write_text("`docs/a.md`\n", encoding="utf-8")
    data = scan_report(plain / "a.md", "--repo", str(plain))
    assert data["coverage"] == "partial"
    assert any("paths could not be checked" in str(i) for i in _as_list(data["issues"]))
    assert _resolved(data) == []


def _as_list(value: object) -> list[object]:
    return [*value] if is_list(value) else []


def _session(repo: Path, doc: str, tmp_path: Path, *args: str) -> Session:
    return prepare_session(repo / doc, tmp_path / "session", "--repo", str(repo), *args)


def _edit(session: Session, old: str, new: str) -> None:
    text = session.candidate.read_text("utf-8")
    assert old in text
    session.candidate.write_text(text.replace(old, new, 1), encoding="utf-8")


def _verify(session: Session) -> tuple[str, tuple[str, ...]]:
    result = verify_session(session.directory, session.session_sha256)
    return result.status, result.issues


LINKED = {
    "docs/a.md": "# A\n\n## Steps\n\nBody.\n",
    "docs/b.md": "# B\n\nSee `docs/a.md` now.\n\nSee `docs/a.md#steps` too.\n",
}


def test_offered_path_link_in_prose_passes(tmp_path: Path) -> None:
    repo = _repo(tmp_path, LINKED)
    session = _session(repo, "docs/b.md", tmp_path)
    manifest = read_json(session.directory / "manifest.json")
    assert manifest["offered_links"] == [{"file": str((repo / "docs" / "a.md").resolve())}]
    _edit(session, "See `docs/a.md` now.", "See [`docs/a.md`](a.md) now.")
    assert _verify(session) == ("pass", ())
    _edit(session, "See `docs/a.md#steps` too.", "See [`docs/a.md#steps`](a.md#steps) too.")
    assert _verify(session) == ("pass", ())


def test_offered_path_link_in_table_is_mismatch(tmp_path: Path) -> None:
    files = {
        "docs/a.md": "# A\n",
        "docs/b.md": "# B\n\nSee `docs/a.md` now.\n\n| Step | File |\n| --- | --- |\n| One | x |\n",
    }
    repo = _repo(tmp_path, files)
    session = _session(repo, "docs/b.md", tmp_path)
    _edit(session, "| One | x |", "| One | [x](a.md) |")
    status, _ = _verify(session)
    assert status == "mismatch"


def test_offered_path_link_in_linked_heading_is_mismatch(tmp_path: Path) -> None:
    files = {
        "docs/a.md": "# A\n",
        "docs/b.md": "# B\n\n## Use `docs/a.md`\n\nBody.\n",
        "other.md": "[go](docs/b.md#use-docsamd)\n",
    }
    repo = _repo(tmp_path, files)
    session = _session(repo, "docs/b.md", tmp_path)
    assert read_json(session.contract)["anchor_lines"] == [3]
    _edit(session, "## Use `docs/a.md`", "## Use [`docs/a.md`](a.md)")
    status, _ = _verify(session)
    assert status == "mismatch"


def test_offered_path_link_outside_limited_range_is_mismatch(tmp_path: Path) -> None:
    files = {
        "docs/a.md": "# A\n",
        "docs/b.md": "# B\n\nSee `docs/a.md` now.\n\nSecond line stays.\n",
    }
    repo = _repo(tmp_path, files)
    session = _session(repo, "docs/b.md", tmp_path, "--editable-lines", "5:5")
    _edit(session, "See `docs/a.md` now.", "See [`docs/a.md`](a.md) now.")
    status, _ = _verify(session)
    assert status == "mismatch"


def test_offered_link_to_deleted_file_is_mismatch(tmp_path: Path) -> None:
    repo = _repo(tmp_path, LINKED)
    session = _session(repo, "docs/b.md", tmp_path)
    (repo / "docs" / "a.md").unlink()
    _edit(session, "See `docs/a.md` now.", "See [`docs/a.md`](a.md) now.")
    status, issues = _verify(session)
    assert status == "mismatch"
    assert "added link a.md was not offered by the brief" in issues


def test_offered_link_to_renamed_heading_is_mismatch(tmp_path: Path) -> None:
    repo = _repo(tmp_path, LINKED)
    session = _session(repo, "docs/b.md", tmp_path)
    (repo / "docs" / "a.md").write_text("# A\n\n## Phases\n", encoding="utf-8")
    _edit(session, "See `docs/a.md#steps` too.", "See [`docs/a.md#steps`](a.md#steps) too.")
    status, _ = _verify(session)
    assert status == "mismatch"


def test_brief_lists_links_you_may_add(tmp_path: Path) -> None:
    repo = _repo(tmp_path, LINKED)
    session = _session(repo, "docs/b.md", tmp_path)
    brief = (session.directory / "brief.md").read_text("utf-8")
    assert "## Links you may add" in brief
    assert "- `docs/a.md#steps`: a.md#steps at 5:6." in brief
    assert "- `docs/a.md`: a.md at 3:6." in brief


def test_prepare_refuses_when_the_repo_cannot_be_listed(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.md").write_text("`docs/a.md`\n", encoding="utf-8")
    with pytest.raises(ValueError, match="git"):
        prepare_session(plain / "a.md", tmp_path / "session", "--repo", str(plain))


FRAGMENT_DOC = "`owner/repo#123`\n\n`src/run.py#L10`\n"


def test_other_fragment_forms_are_not_newly_flagged(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"src/run.py": "x = 1\n", "b.md": FRAGMENT_DOC})
    with_repo = _flagged(_scan(repo, "b.md"))
    without = _flagged(scan_report(repo / "b.md"))
    assert "owner/repo#123" not in with_repo + without
    assert "src/run.py#L10" not in with_repo + without


def test_missing_heading_in_existing_markdown_is_flagged_only_with_a_repo(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n", "b.md": "`docs/a.md#missing`\n"})
    assert _flagged(_scan(repo, "b.md")) == ["docs/a.md#missing"]
    assert _flagged(scan_report(repo / "b.md")) == []


def test_tracked_folder_path_gets_an_offer(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/sub/x.md": "# X\n", "b.md": "`docs/sub`\n"})
    data = _scan(repo, "b.md")
    assert _flagged(data) == []
    assert _offers(data) == ["docs/sub"]


def test_verify_final_scan_resolves_paths(tmp_path: Path) -> None:
    files = {"docs/a.md": "# A\n", "b.md": "# B\n\n`docs/a.md`\n\nRun it once.\n"}
    repo = _repo(tmp_path, files)
    session = _session(repo, "b.md", tmp_path)
    _edit(session, "Run it once.", "Run it one time.")
    result = verify_session(session.directory, session.session_sha256)
    assert result.status == "pass"
    assert result.advisories == 0


def test_prepare_refuses_when_only_path_listing_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, {"b.md": "# B\n\nText.\n"})

    def fail(root: Path, *args: str) -> set[str]:
        raise resolve.RepoUnavailableError(f"cannot list {root} {args}")

    monkeypatch.setattr(resolve, "_listed", fail)
    with pytest.raises(ValueError, match="cannot list"):
        prepare_session(repo / "b.md", tmp_path / "session", "--repo", str(repo))
    assert not (tmp_path / "session").exists()
    data = _scan(repo, "b.md")
    assert data["coverage"] == "partial"
