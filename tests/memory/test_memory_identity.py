from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.memory.config import MemoryRepoConfig
from agent_practice_docs.memory.identity import (
    MemoryIdentityError,
    canonicalize_origin_remote,
    memory_entry_id,
    resolve_memory_repo_identity,
)
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("git@GitHub.com:Org/Repo.git", "github.com/Org/Repo"),
        ("ssh://git@github.com/Org/Repo.git", "github.com/Org/Repo"),
        ("https://user:token@github.com/Org/Repo.git", "github.com/Org/Repo"),
        ("https://github.com/Org/Repo", "github.com/Org/Repo"),
        ("https://github.com:443/Org/Repo.git", "github.com/Org/Repo"),
    ],
)
def test_canonicalize_origin_remote_normalizes_equivalent_spellings(
    remote: str, expected: str
) -> None:
    assert canonicalize_origin_remote(remote) == expected


@pytest.mark.parametrize("remote", ["", "https://github.com/org/repo?token=x", "not-a-remote"])
def test_canonicalize_origin_remote_rejects_ambiguous_forms(remote: str) -> None:
    with pytest.raises(MemoryIdentityError):
        canonicalize_origin_remote(remote)


def test_entry_id_is_stable_for_the_profile_source_and_relative_path() -> None:
    first = memory_entry_id("owner", "notes", "sessions/one.md")
    assert first == memory_entry_id("owner", "notes", "sessions/one.md")
    assert first != memory_entry_id("other", "notes", "sessions/one.md")
    assert first != memory_entry_id("owner", "notes", "sessions/two.md")


def test_origin_identity_does_not_persist_credentials_and_private_forks_differ(
    tmp_path: Path,
) -> None:
    first = _make_repo(tmp_path / "first", "first\n")
    second = _make_repo(tmp_path / "second", "second\n")
    _git(first, "remote", "add", "origin", "https://user:secret@github.com/Org/Repo.git")
    _git(second, "remote", "add", "origin", "git@github.com:Other/Repo.git")

    first_identity = resolve_memory_repo_identity(first)
    second_identity = resolve_memory_repo_identity(second)

    assert first_identity.method == "origin"
    assert first_identity.canonical_origin == "github.com/Org/Repo"
    assert "secret" not in str(first_identity)
    assert first_identity.repo_id != second_identity.repo_id


def test_origin_identity_matches_equivalent_ssh_and_https_remotes(tmp_path: Path) -> None:
    first = _make_repo(tmp_path / "first", "first\n")
    second = _make_repo(tmp_path / "second", "second\n")
    _git(first, "remote", "add", "origin", "https://github.com/Org/Repo.git")
    _git(second, "remote", "add", "origin", "git@github.com:Org/Repo.git")

    assert (
        resolve_memory_repo_identity(first).repo_id == resolve_memory_repo_identity(second).repo_id
    )


def test_explicit_repo_id_overrides_origin_and_marks_identity_non_path_dependent(
    tmp_path: Path,
) -> None:
    repo = make_git_repo(tmp_path, {"README.md": "x\n"})
    _git(repo, "remote", "add", "origin", "git@github.com:Org/Repo.git")

    identity = resolve_memory_repo_identity(
        repo,
        repo_config=MemoryRepoConfig(repo_id="company:shared", project_marker="docs"),
    )

    assert identity.repo_id == "company:shared"
    assert identity.method == "override"
    assert identity.path_dependent is False
    assert identity.canonical_origin is None


def test_no_origin_uses_common_git_directory_and_is_path_dependent(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path, {"README.md": "x\n"})

    identity = resolve_memory_repo_identity(repo)

    assert identity.method == "git-common-dir"
    assert identity.path_dependent is True
    assert identity.canonical_origin is None


def test_project_marker_changes_derived_namespace(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path, {"README.md": "x\n"})
    _git(repo, "remote", "add", "origin", "git@github.com:Org/Repo.git")

    no_marker = resolve_memory_repo_identity(repo)
    marked = resolve_memory_repo_identity(
        repo, repo_config=MemoryRepoConfig(repo_id=None, project_marker="project-a")
    )

    assert no_marker.repo_id != marked.repo_id


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _make_repo(root: Path, readme: str) -> Path:
    root.mkdir()
    return make_git_repo(root, {"README.md": readme})
