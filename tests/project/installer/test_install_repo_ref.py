"""How the install script validates the repo ref and repo URL before touching the network."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

from tests.project.install_support import ROOT

if TYPE_CHECKING:
    from pathlib import Path


def test_install_script_dry_run_validates_repo_ref_by_default(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_REPO_URL": bare.as_uri(),
        "AGENT_PRACTICE_DOCS_REPO_REF": "v9.9.9",
    }
    result = subprocess.run(
        [str(ROOT / "install.sh"), "repo", "--host", "none", "--dry-run"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "Repo-pinned ref 'v9.9.9' was not found" in result.stderr
    assert "uv tool install" not in result.stdout


def _two_commit_remote(tmp_path: Path) -> tuple[Path, str]:
    source = tmp_path / "source"
    remote = tmp_path / "remote.git"
    source.mkdir()
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    subprocess.run(["git", "-C", str(source), "config", "user.name", "Test User"], check=True)
    subprocess.run(
        ["git", "-C", str(source), "config", "user.email", "test@example.invalid"], check=True
    )
    tracked_file = source / "tracked.txt"
    tracked_file.write_text("first\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(source), "add", "tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(source), "commit", "-qm", "first"], check=True)
    first_commit = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    tracked_file.write_text("second\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(source), "commit", "-am", "second", "-q"], check=True)
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    subprocess.run(["git", "-C", str(source), "remote", "add", "origin", str(remote)], check=True)
    subprocess.run(["git", "-C", str(source), "push", "-q", "origin", "HEAD:main"], check=True)
    return remote, first_commit


def test_install_script_validates_reachable_non_tip_full_sha(tmp_path: Path) -> None:
    remote, first_commit = _two_commit_remote(tmp_path)
    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_REPO_URL": remote.as_uri(),
        "AGENT_PRACTICE_DOCS_REPO_REF": first_commit,
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "repo", "--host", "none", "--dry-run"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert f"@{first_commit}" in result.stdout


def test_install_script_rejects_branch_repo_ref_before_network() -> None:
    result = subprocess.run(
        [str(ROOT / "install.sh"), "repo", "--host", "none", "--dry-run", "--ref", "main"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "semver tag" in result.stderr
    assert "uv tool install" not in result.stdout


def test_install_script_rejects_repo_url_userinfo_before_logging_secret() -> None:
    secret_url = "https://ghp_EXAMPLESECRET@github.com/org/repo"
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "repo",
            "--host",
            "none",
            "--dry-run",
            "--repo-url",
            secret_url,
            "--ref",
            "v1.2.3",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "must not include credentials" in result.stderr
    assert "ghp_EXAMPLESECRET" not in result.stdout
    assert "ghp_EXAMPLESECRET" not in result.stderr


def test_install_script_rejects_repo_url_query_secret_before_logging() -> None:
    secret_url = "https://github.com/org/repo?token=ghp_EXAMPLESECRET"
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "repo",
            "--host",
            "none",
            "--dry-run",
            "--skip-ref-check",
            "--repo-url",
            secret_url,
            "--ref",
            "v1.2.3",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "must not include credentials" in result.stderr
    assert "ghp_EXAMPLESECRET" not in result.stdout
    assert "ghp_EXAMPLESECRET" not in result.stderr


def test_install_script_rejects_token_scp_style_repo_url_before_logging() -> None:
    secret_url = "ghp_EXAMPLESECRET@github.com:org/repo"
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "repo",
            "--host",
            "none",
            "--dry-run",
            "--skip-ref-check",
            "--repo-url",
            secret_url,
            "--ref",
            "v1.2.3",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "scp-style user must be 'git'" in result.stderr
    assert "ghp_EXAMPLESECRET" not in result.stdout
    assert "ghp_EXAMPLESECRET" not in result.stderr


def test_install_script_fails_real_repo_mode_for_missing_ref(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_REPO_URL": bare.as_uri(),
        "AGENT_PRACTICE_DOCS_REPO_REF": "v9.9.9",
    }
    result = subprocess.run(
        [str(ROOT / "install.sh"), "repo", "--host", "none"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "Repo-pinned ref 'v9.9.9' was not found" in result.stderr


def test_install_script_rejects_short_commit_sha_repo_ref_before_network() -> None:
    result = subprocess.run(
        [str(ROOT / "install.sh"), "repo", "--host", "none", "--dry-run", "--ref", "123abcd"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "full commit SHA" in result.stderr
    assert "uv tool install" not in result.stdout
