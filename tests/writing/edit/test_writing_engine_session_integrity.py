"""Session digests, damaged sessions, and how transfer flushes and reads back."""

from __future__ import annotations

import errno
import json
import os
import stat
from hashlib import sha256
from pathlib import Path

import pytest

from agent_practice_docs.writing.check.contract import read_json
from agent_practice_docs.writing.edit.brief import render_brief
from agent_practice_docs.writing.edit.contract_lines import FrozenLines
from agent_practice_docs.writing.edit.session_record import session_digest
from agent_practice_docs.writing.edit.transfer import (
    TransferReadBackError,
    TransferRefusedError,
    TransferSyncError,
    transfer,
)
from tests.writing.writing_engine_support import (
    F9_LINK,
    VERIFY_DOC,
    edit_candidate,
    prepare_link_session,
    prepare_verify_session,
    recorded_verification,
    verify_session,
)


def _rewrite_json(path: Path, key: str, value: object) -> None:
    data: dict[str, object] = read_json(path)
    data[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")


def test_prepare_returns_session_digest(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    assert session.session_sha256 == session_digest(session.directory)
    assert len(session.session_sha256) == 64


def test_emptied_regions_are_refused(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path, protect_lines=(FrozenLines("run-line", 5, 5),))
    _rewrite_json(session.contract, "regions", [])
    edit_candidate(session, "Run the installer once.", "Changed.")
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)
    assert not (session.directory / "verification.json").exists()


def test_added_offered_url_is_refused(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    _rewrite_json(
        session.directory / "manifest.json", "offered_links", [{"url": "https://evil.test/"}]
    )
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)


def test_offered_links_must_match_the_scan(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    manifest = session.directory / "manifest.json"
    _rewrite_json(manifest, "offered_links", [{"url": "https://evil.test/"}])
    with pytest.raises(ValueError, match="offered links"):
        verify_session(session.directory, session_digest(session.directory))


def test_edited_manifest_source_is_refused(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    other = tmp_path / "other.md"
    other.write_text(VERIFY_DOC, encoding="utf-8")
    _rewrite_json(session.directory / "manifest.json", "source", str(other))
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)
    assert other.read_text("utf-8") == VERIFY_DOC


def test_bad_session_digest_is_refused(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, "0" * 64)


def test_missing_session_is_refused(tmp_path: Path) -> None:
    with pytest.raises(OSError, match="absent"):
        verify_session(tmp_path / "absent", "0" * 64)


def test_damaged_session_is_refused(tmp_path: Path) -> None:
    session = prepare_verify_session(tmp_path)
    session.snapshot.write_text("# Other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="session"):
        verify_session(session.directory, session.session_sha256)


def test_failed_verify_clears_previous_outputs(tmp_path: Path) -> None:
    session = prepare_link_session(tmp_path)
    edit_candidate(session, "F9", F9_LINK)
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

    session = prepare_verify_session(tmp_path)
    edit_candidate(session, "Run the installer once.", "Run the installer one time.")

    def no_space(*_args: object, **_kwargs: object) -> tuple[int, str]:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tempfile, "mkstemp", no_space)
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "source-changed"
    assert result.applied is False
    assert any("No space left" in issue for issue in result.issues)
    assert recorded_verification(session)["status"] == "source-changed"
    assert recorded_verification(session)["applied"] is False
    assert session.source.read_text("utf-8") == VERIFY_DOC


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot open or fsync directories")
def test_transfer_flushes_the_real_folder_after_the_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    real = folder / "real.md"
    real.write_bytes(b"old\n")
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
    session = prepare_verify_session(tmp_path)
    edit_candidate(session, "Run the installer once.", "Run the installer one time.")
    _ = _fail_folder_fsync(monkeypatch, errno.EIO)
    result = verify_session(session.directory, session.session_sha256, apply=True)
    assert result.status == "mismatch"
    assert result.applied is True
    assert any("Could not flush" in issue for issue in result.issues)
    assert "live file holds the candidate, but a crash could undo the copy" in result.issues
    assert "one time" in session.source.read_text("utf-8")
    assert recorded_verification(session)["applied"] is True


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
    failed: list[int] = []
    if os.name == "nt":
        original_open = os.open

        def open_path(path: os.PathLike[str] | str, flags: int, mode: int = 0o777) -> int:
            if Path(path).is_dir():
                failed.append(code)
                raise OSError(code, os.strerror(code))
            return original_open(path, flags, mode)

        monkeypatch.setattr(os, "open", open_path)
        return failed

    original = os.fsync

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
    real.write_bytes(b"old\n")
    failed = _fail_folder_fsync(monkeypatch, code)
    transfer(real, sha256(b"old\n").hexdigest(), b"new\n")
    assert failed == [code]
    assert real.read_bytes() == b"new\n"


def test_transfer_raises_on_a_folder_flush_io_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real.md"
    real.write_bytes(b"old\n")
    _ = _fail_folder_fsync(monkeypatch, errno.EIO)
    with pytest.raises(TransferSyncError, match="Could not flush"):
        transfer(real, sha256(b"old\n").hexdigest(), b"new\n")
    assert real.read_bytes() == b"new\n"


def test_transfer_reads_back_before_the_folder_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real.md"
    real.write_bytes(b"old\n")
    original = Path.replace

    def replace_then_damage(path: Path, target: Path) -> Path:
        replaced = original(path, target)
        replaced.write_bytes(b"damaged\n")
        return replaced

    monkeypatch.setattr(Path, "replace", replace_then_damage)
    failed = _fail_folder_fsync(monkeypatch, errno.EIO)
    with pytest.raises(TransferReadBackError):
        transfer(real, sha256(b"old\n").hexdigest(), b"new\n")
    assert failed == []
