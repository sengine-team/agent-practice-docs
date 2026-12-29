"""Verifying an edited candidate against its session, and transferring it."""

from __future__ import annotations

import os
import stat
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.type_defs import is_integer, is_list, records
from agent_practice_docs.writing.check.contract import read_json
from agent_practice_docs.writing.edit import verification as verification_module
from agent_practice_docs.writing.edit.contract_lines import FrozenLines
from agent_practice_docs.writing.edit.mapping import map_candidate_contract
from agent_practice_docs.writing.edit.session_record import session_digest
from agent_practice_docs.writing.edit.transfer import (
    TransferRefusedError,
    transfer,
)
from tests.writing.writing_engine_support import (
    VERIFY_DOC,
    committed_git_repo,
    edit_candidate,
    prepare_verify_session,
    prepare_with_options,
    recorded_verification,
    verify_session,
)

if TYPE_CHECKING:
    from collections.abc import Callable


def test_prose_only_edit_passes(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    edit_candidate(session, "Run the installer once.", "Run the installer one time.")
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
        if os.name != "nt":
            assert stat.S_IMODE(path.stat().st_mode) == 0o644
    recorded = recorded_verification(session)
    assert recorded["status"] == "pass"
    assert recorded["applied"] is False


def test_edited_frozen_region_is_mismatch(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path, protect_lines=(FrozenLines("step", 5, 5),))
    edit_candidate(session, "Run the installer once.", "Run the installer twice.")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert "protected region step not found" in result.issues
    assert result.applied is False
    assert session.source.read_text("utf-8") == VERIFY_DOC


def test_renamed_linked_heading_is_mismatch(tmp_path: Path) -> None:
    repo = committed_git_repo(tmp_path / "repo")
    (repo / "other.md").write_text("[Install](doc.md#install)\n", encoding="utf-8")
    session = prepare_verify_session(tmp_path, repo=repo)
    contract = read_json(session.contract)
    assert contract["anchor_lines"] == [3]
    edit_candidate(session, "## Install", "## Setup")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "linked heading #install missing" in result.issues


def test_source_changed_after_prepare_blocks_apply(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    changed = VERIFY_DOC.replace("Open the app.", "Open the app now.")
    session.source.write_text(changed, encoding="utf-8")
    edit_candidate(session, "Run the installer once.", "Run the installer one time.")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert result.applied is False
    assert session.source.read_text("utf-8") == changed
    assert recorded_verification(session)["applied"] is False


def test_copied_frozen_bytes_are_indeterminate(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path, protect_lines=(FrozenLines("step", 5, 5),))
    edit_candidate(session, "Open the app.\n", "Open the app. Run the installer once.\n")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "indeterminate", result
    assert "protected region step has 2 copies, was 1" in result.issues
    assert result.applied is False


def test_added_code_fence_is_mismatch(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    edit_candidate(session, "Open the app.\n", "Open the app.\n\n```\nrun\n```\n")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert result.integrity is not None
    assert result.integrity["added"] == ["markdown:fence:1"]


def test_changed_superpowers_heading_is_mismatch(tmp_path: Path) -> None:
    session = prepare_verify_session(
        tmp_path, protect_lines=(FrozenLines("required-heading:install", 3, 3),)
    )
    edit_candidate(session, "## Install", "## Installation")
    result = verify_session(session.directory, session.session_sha256, apply=False)
    assert result.status == "mismatch"
    assert "protected region required-heading:install not found" in result.issues


def test_damaged_snapshot_is_refused(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    session.snapshot.write_text("# Other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="session-sha256"):
        verify_session(session.directory, session.session_sha256, apply=False)
    assert not (session.directory / "verification.json").exists()
    # A digest recomputed over the damaged files still meets the snapshot check.
    resealed = session_digest(session.directory)
    with pytest.raises(ValueError, match="snapshot"):
        verify_session(session.directory, resealed)


def test_verify_rechecks_links_from_manifest(tmp_path: Path) -> None:
    repo = committed_git_repo(tmp_path / "repo")
    session = prepare_verify_session(tmp_path, repo=repo)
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
    session = prepare_verify_session(tmp_path)
    edit_candidate(session, "Run the installer once.", "Run the installer one time.")
    changed = VERIFY_DOC.replace("Open the app.", "Open the app now.")

    def edit_live() -> None:
        session.source.write_text(changed, encoding="utf-8")

    monkeypatch.setattr(
        verification_module, "scan_document", _after(edit_live, verification_module.scan_document)
    )
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert result.applied is False
    assert recorded_verification(session)["applied"] is False
    assert session.source.read_text("utf-8") == changed


def test_transfer_writes_through_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real.md"
    real.write_bytes(b"old\n")
    link = tmp_path / "link.md"
    link.symlink_to(real)
    transfer(link, sha256(b"old\n").hexdigest(), b"new\n")
    assert link.is_symlink()
    assert real.read_bytes() == b"new\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link.md", "real.md"]


def test_limited_edit_outside_range_is_mismatch(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path, editable_lines=(5, 9))
    edit_candidate(session, "# Guide", "# Manual")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert "bytes outside the editable range changed" in result.issues
    assert session.source.read_text("utf-8") == VERIFY_DOC


FROZEN_USE_LINE = 7


def test_limited_edit_inside_range_passes(tmp_path: Path) -> None:
    frozen = FrozenLines("use", FROZEN_USE_LINE, FROZEN_USE_LINE)
    session = prepare_verify_session(tmp_path, editable_lines=(5, 5), protect_lines=(frozen,))
    edit_candidate(session, "Run the installer once.", "Run the installer one single time.")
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
    session = prepare_verify_session(tmp_path)
    session.source.chmod(0o640)
    expected_mode = stat.S_IMODE(session.source.stat().st_mode)
    if os.name != "nt":
        assert expected_mode == 0o640
    edit_candidate(session, "Run the installer once.", "Run the installer one time.")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "pass"
    assert result.applied is True
    assert session.source.read_bytes() == session.candidate.read_bytes()
    assert stat.S_IMODE(session.source.stat().st_mode) == expected_mode
    assert recorded_verification(session)["applied"] is True


def test_transfer_refuses_when_live_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "doc.md"
    target.write_bytes(b"old\n")
    with pytest.raises(TransferRefusedError):
        transfer(target, sha256(b"other\n").hexdigest(), b"new\n")
    assert target.read_bytes() == b"old\n"

    original = Path.chmod

    def chmod_then_edit(path: Path, mode: int) -> None:
        target.write_bytes(b"edited\n")
        original(path, mode)

    monkeypatch.setattr(Path, "chmod", chmod_then_edit)
    with pytest.raises(TransferRefusedError):
        transfer(target, sha256(b"old\n").hexdigest(), b"new\n")
    assert target.read_bytes() == b"edited\n"
    assert [p.name for p in tmp_path.iterdir()] == ["doc.md"]


def test_failed_read_back_reports_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = prepare_verify_session(tmp_path)
    edit_candidate(session, "Run the installer once.", "Run the installer one time.")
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
    assert recorded_verification(session)["applied"] is True


def test_verify_never_changes_candidate(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    edit_candidate(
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


def test_verify_returns_ineligible_for_feature_walkthrough_and_keeps_live_file(
    tmp_path: Path,
) -> None:
    repo = committed_git_repo(tmp_path / "repo")
    feature = repo / "docs" / "features" / "walkthrough.md"
    feature.parent.mkdir(parents=True)
    body = (
        "---\nKind: feature\nStatus: active\n---\n\n# Walkthrough\n\n"
        "## Driving it\n\n"
        "1. Run `tool` on <target>.\n"
        "2. Check `tool` output for a deep dive.\n"
        "3. Verify exit 0.\n"
    )
    feature.write_text(body, encoding="utf-8")
    session = prepare_with_options(feature, tmp_path / "session", repo=repo)
    assert "Readability editor skipped:" in session.brief.read_text("utf-8")
    edit_candidate(session, "Check `tool` output", "Inspect `tool` output")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "ineligible"
    assert result.applied is False
    assert result.advisories is not None
    assert result.advisories >= 1
    assert any("feature" in issue for issue in result.issues)
    assert feature.read_text("utf-8") == body


def test_verify_returns_ineligible_for_code_table_heavy_doc(tmp_path: Path) -> None:
    doc = tmp_path / "reference.md"
    body = (
        "# Reference\n\n"
        "| Option | Meaning |\n| --- | --- |\n"
        "| `--json` | Emit machine-readable JSON output |\n"
        "| `--strict` | Exit 1 on unbaselined errors |\n"
        "| `--summary` | Print totals by issue type |\n"
    )
    doc.write_text(body, encoding="utf-8")
    session = prepare_with_options(doc, tmp_path / "session")
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "ineligible"
    assert result.applied is False
    assert any("code/table ratio" in issue for issue in result.issues)
    assert doc.read_text("utf-8") == body
