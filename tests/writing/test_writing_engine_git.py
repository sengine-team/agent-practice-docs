"""Exercise commit resolution and draft linking against real Git objects."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.core.type_defs import is_object, records
from tests.writing.writing_engine_support import findings_in, scan_report

if TYPE_CHECKING:
    from pathlib import Path

COMMIT_URL = "https://forge.example/repo/commit/{commit}"
RANGE_URL = "https://forge.example/repo/compare/{base}{operator}{head}"


class _GitReference(TypedDict):
    role: str | None
    commits: list[dict[str, object]]
    replacement: dict[str, object] | None
    url: str | None
    already_linked: bool


def _references(result: dict[str, object]) -> list[_GitReference]:
    refs: list[_GitReference] = []
    for item in records(result["git_references"]):
        role, url, replacement = item["role"], item["url"], item["replacement"]
        refs.append(
            _GitReference(
                role=role if isinstance(role, str) else None,
                commits=records(item["commits"]),
                replacement=replacement if is_object(replacement) else None,
                url=url if isinstance(url, str) else None,
                already_linked=item["already_linked"] is True,
            )
        )
    return refs


def _git(repo: Path, *args: str, data: bytes | None = None) -> str:
    return (
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.test",
                *args,
            ],
            check=True,
            capture_output=True,
            input=data,
            env={
                **os.environ,
                "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
                "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
            },
        )
        .stdout.decode()
        .strip()
    )


def _repo(path: Path) -> tuple[Path, str, str]:
    repo = path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "--object-format=sha1")
    for title in ("Record the approved draft", "Clarify the next action"):
        _git(
            repo,
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "-q",
            "--allow-empty",
            "--no-gpg-sign",
            "-m",
            title,
        )
    base = _git(repo, "rev-parse", "HEAD^")
    return repo, base, _git(repo, "rev-parse", "HEAD")


def test_git_resolution_and_role_aware_link_preview(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    short, finish = base[:10], head[:10]
    source = tmp_path / "plan.md"
    draft = (
        f"Review base commit: `{short}`.\r\n\r\n"
        f"To audit the documentation fixes, start from `{short}`.\r\n\r\n"
        f"Review range: `{short}..{finish}`.\r\n\r\n"
        f"[Review completion commit (`{finish}`)](https://example.test/existing).\r\n"
    )
    source.write_bytes(draft.encode())
    common = (
        "--git-repo",
        str(repo),
        "--commit-url-template",
        COMMIT_URL,
        "--compare-url-template",
        RANGE_URL,
    )
    result = scan_report(source, *common)
    refs = _references(result)
    assert len(refs) == 4
    assert refs[0]["commits"] == [
        {
            "input": short,
            "status": "resolved",
            "oid": base,
            "subject": "Record the approved draft",
        }
    ]
    assert refs[0]["role"] == "Review base commit"
    assert refs[1]["role"] is None
    assert refs[1]["replacement"] is None
    assert refs[2]["url"] == f"https://forge.example/repo/compare/{base}..{head}"
    assert refs[3]["already_linked"] is True
    assert refs[3]["replacement"] is None
    assert [(f["line"], f["evidence"]) for f in findings_in(result)] == [(3, short)]

    assert source.read_bytes() == draft.encode()


def test_git_resolution_reports_ambiguity_wrong_type_and_missing_range_end(
    tmp_path: Path,
) -> None:
    repo, base, _ = _repo(tmp_path)
    left = _git(repo, "hash-object", "-w", "--stdin", data=b"collision fixture 25512")
    right = _git(repo, "hash-object", "-w", "--stdin", data=b"collision fixture 29057")
    assert left != right
    assert left[:7] == right[:7] == "64a747f"
    source = tmp_path / "plan.md"
    source.write_text(
        f"Review base commit: `64a747f`.\n\n"
        f"Rollback commit: `{left}`.\n\n"
        f"Review range: `{base[:10]}...a123b456c789`.\n",
        encoding="utf-8",
    )
    common = (
        "--git-repo",
        str(repo),
        "--commit-url-template",
        COMMIT_URL,
        "--compare-url-template",
        RANGE_URL,
    )
    refs = _references(scan_report(source, *common))
    assert refs[0]["commits"][0]["status"] == "ambiguous"
    assert refs[1]["commits"][0]["status"] == "wrong-type"
    assert [end["status"] for end in refs[2]["commits"]] == ["resolved", "missing"]
    assert all(ref["url"] is None and ref["replacement"] is None for ref in refs)


def test_generated_links_are_idempotent_and_preserve_source_bytes(
    tmp_path: Path,
) -> None:
    repo, base, _ = _repo(tmp_path)
    source = tmp_path / "plan.md"
    source.write_bytes(
        f"Résumé. Review base commit: `{base}`.\r\n\r\n!Rollback commit: `{base}`.\r\n".encode()
    )
    script = (
        "--git-repo",
        str(repo),
        "--commit-url-template",
        COMMIT_URL,
    )
    refs = _references(scan_report(source, *script))
    assert refs[0]["replacement"] is not None
    assert refs[1]["replacement"] is None
    before = source.read_bytes()
    replacement = refs[0]["replacement"]
    start, end, label = replacement["start"], replacement["end"], replacement["text"]
    assert isinstance(start, int)
    assert isinstance(end, int)
    assert isinstance(label, str)
    assert before[start:end].decode() == f"Review base commit: `{base}`"


def test_links_commit_described_in_existing_prose(tmp_path: Path) -> None:
    repo, base, head = _repo(tmp_path)
    source = tmp_path / "orchestration.md"
    removed = f"Makefile shim was removed in `{base[:10]}`"
    verified = f"Verified against the repository at `{head[:10]}`"
    source.write_text(
        f"{removed}. Scripts now call `just` directly.\n\n"
        f"{verified} on 2026-11-07.\n\n"
        f"- Removal commit: `{base[:10]}`\n\n"
        f"Archive SHA1 `{head}`.\n",
        encoding="utf-8",
    )
    args = ("--git-repo", str(repo), "--commit-url-template", COMMIT_URL)
    refs = _references(scan_report(source, *args))
    assert len(refs) == 3


# Shapes from the OCR replay's unresolved strings. The hex is made up, except the
# public root-certificate thumbprint that test_prose_checker already uses.
DIGEST_64 = "4f" * 32
THUMBPRINT_40 = "8F43288AD272F3103B6FB1428485EA3014C0BCFE"


def test_checksums_thumbprints_and_session_ids_are_not_git(tmp_path: Path) -> None:
    repo, _, _ = _repo(tmp_path)
    source = tmp_path / "proof.md"
    source.write_text(
        "Its wheel, published on the index, has SHA256\n"
        f"`{DIGEST_64}`.\n\n"
        "1. Ran the CLI on the shared one-page test image,\n"
        f"   SHA256 `{DIGEST_64}`.\n\n"
        "A second run used the final installer, SHA256\n"
        f"`{DIGEST_64}`:\n\n"
        "The third run used installer SHA256 prefix\n"
        "`e3c0a0cfe62f52f8`, which starts the elevated step.\n\n"
        "The parsed signer was checked, and the chain root was\n"
        f"`{THUMBPRINT_40}`, the vendor root authority.\n\n"
        "The cleanup session `01a1eff9` pushed after the owner approved it.\n",
        encoding="utf-8",
    )
    result = scan_report(source, "--git-repo", str(repo))
    assert _references(result) == []
    assert findings_in(result) == []


def test_commit_sha256_label_still_counts_as_git(tmp_path: Path) -> None:
    repo, _, _ = _repo(tmp_path)
    source = tmp_path / "plan.md"
    source.write_text(f"The release commit SHA-256 `{DIGEST_64}`.\n", encoding="utf-8")
    refs = _references(scan_report(source, "--git-repo", str(repo)))
    assert [ref["commits"][0]["status"] for ref in refs] == ["missing"]


def test_missing_commit_says_it_may_be_in_another_repository(tmp_path: Path) -> None:
    repo, _, _ = _repo(tmp_path)
    source = tmp_path / "handoff.md"
    source.write_text("Local book-tools commit `7e7b0b7` fixes contour paths.\n", encoding="utf-8")
    refs = _references(scan_report(source, "--git-repo", str(repo)))
    assert [ref["commits"][0]["status"] for ref in refs] == ["missing"]


def test_resolving_commits_keep_short_id_and_upper_case_labels(
    tmp_path: Path,
) -> None:
    repo, base, head = _repo(tmp_path)
    source = tmp_path / "handoff.md"
    source.write_text(
        f"This session `{head[:7]}` pushed the fix.\n\n"
        f"The upload used SHA-256 prefix `{base[:10]}`.\n\n"
        f"Release commit `{head.upper()}` is the tag target.\n\n"
        f"The chain root was `{base.upper()}`.\n",
        encoding="utf-8",
    )
    refs = _references(scan_report(source, "--git-repo", str(repo)))
    assert [(ref["commits"][0]["input"], ref["commits"][0]["status"]) for ref in refs] == [
        (head[:7], "resolved"),
        (base[:10], "resolved"),
        (head.upper(), "resolved"),
    ]


def test_checksum_hash_labels_are_not_commit_labels(tmp_path: Path) -> None:
    repo, base, _ = _repo(tmp_path)
    source = tmp_path / "release.md"
    source.write_text(
        f"The SHA256 hash `{DIGEST_64.upper()}` matches the upload.\n\n"
        f"The file hash {DIGEST_64} matches the upload.\n\n"
        f"The commit hash {base} is the tag target.\n",
        encoding="utf-8",
    )
    refs = _references(scan_report(source, "--git-repo", str(repo)))
    assert [(ref["commits"][0]["input"], ref["commits"][0]["status"]) for ref in refs] == [
        (base, "resolved")
    ]


def test_unresolved_value_after_a_short_id_label_is_dropped(tmp_path: Path) -> None:
    repo, _, _ = _repo(tmp_path)
    source = tmp_path / "handoff.md"
    source.write_text(
        "This session `01a1eff9` pushed after the owner approved it.\n\n"
        "Release commit `01a1eff9` is not in this repository.\n",
        encoding="utf-8",
    )
    refs = _references(scan_report(source, "--git-repo", str(repo)))
    # Only the commit-labelled copy remains, and it stays missing.
    assert [(ref["commits"][0]["input"], ref["commits"][0]["status"]) for ref in refs] == [
        ("01a1eff9", "missing")
    ]
