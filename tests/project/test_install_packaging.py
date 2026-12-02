from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

from scripts import build_plugin
from tests.conftest import json_list, json_object, json_string, load_json_object

ROOT = Path(__file__).resolve().parents[2]
PROJECT_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]
MCP_STARTUP_TIMEOUT_SEC = 600
MCP_TOOL_TIMEOUT_SEC = 600
RELEASE_PIN = (ROOT / "release-pin.txt").read_text(encoding="utf-8").strip()


def _expected_local_entry_point() -> Path:
    """Mirror build_plugin.py's `_resolve_local_bin_dir` default resolution.

    Deriving the path, rather than hardcoding `.venv/bin`, matters because uv honours
    `UV_PROJECT_ENVIRONMENT` when it is set — this container sets it to
    `.venv-container` — and the subprocess under test inherits the same environment.
    """
    override = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if override:
        venv_dir = Path(override)
        if not venv_dir.is_absolute():
            venv_dir = ROOT / venv_dir
    else:
        venv_dir = ROOT / ".venv"
    return venv_dir / "bin" / "agent-practice-docs"


def test_makefile_exposes_local_and_repo_pinned_install_targets() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")

    for target in (
        "install:",
        "install-local:",
        "install-repo:",
        "install-cli-local:",
        "install-cli-repo:",
        "install-codex-plugin-local:",
        "install-codex-plugin-repo:",
        "install-claude-plugin-local:",
        "install-claude-plugin-repo:",
        "pre-commit-check:",
        "plugin-check:",
        "mcp-startup-smoke:",
        "mcp-startup-smoke-codex-local:",
        "mcp-startup-smoke-claude-local:",
        "mcp-startup-smoke-repo:",
        "mcp-startup-smoke-codex-repo:",
        "mcp-startup-smoke-claude-repo:",
        "mcp-dogfood:",
        "mcp-dogfood-codex-local:",
        "mcp-dogfood-claude-local:",
        "repo-ref-check:",
        "release-source-check:",
        "semantic-smoke:",
        "release-check:",
    ):
        assert target in makefile

    assert "./install.sh local" in makefile
    assert "./install.sh repo" in makefile
    assert "uv run python scripts/build_plugin.py" in makefile
    assert "uv run python scripts/validate_plugin_artifacts.py" in makefile
    assert "uv run python scripts/mcp_startup_smoke.py" in makefile
    assert "--fixture-repo" in makefile
    assert "--disable-semantic" in makefile
    assert "--call-find-docs" in makefile
    assert '--find-query "repo-wide doc discovery"' in makefile
    assert "--expect-path docs/architecture/discovery-indexing.md" in makefile
    assert "--expect-backend hybrid" in makefile
    assert "rm -f dist/*.tar.gz dist/*.whl" in makefile
    assert "git ls-files --error-unmatch" in makefile
    assert "dist/codex-local/plugins/agent-practice-docs/.codex-plugin/plugin.json" in makefile
    assert "dist/claude-local/plugins/agent-practice-docs/.claude-plugin/plugin.json" in makefile
    assert "dist/codex-repo/plugins/agent-practice-docs/.codex-plugin/plugin.json" in makefile
    assert "dist/claude-repo/plugins/agent-practice-docs/.claude-plugin/plugin.json" in makefile
    assert "--host codex" in makefile
    assert "--host claude" in makefile
    assert "codex plugin remove agent-practice-docs@agent-practice-docs-local" in makefile
    assert "codex plugin remove agent-practice-docs@agent-practice-docs-repo" in makefile
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-local"
        in makefile
    )
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-repo"
        in makefile
    )
    assert "AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC=1 uv run pytest" in makefile
    assert (
        "release-check: ci repo-ref-check mcp-startup-smoke-repo release-source-check" in makefile
    )


def test_install_script_supports_dry_run_for_repo_and_local_modes() -> None:
    script = ROOT / "install.sh"
    assert script.exists()
    assert script.stat().st_mode & stat.S_IXUSR

    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_REPO_URL": "https://github.com/sengine-team/agent-practice-docs",
        "AGENT_PRACTICE_DOCS_REPO_REF": "v9.9.9",
    }
    result = subprocess.run(
        [str(script), "repo", "--host", "codex", "--dry-run", "--skip-ref-check"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert r"agent-practice-docs\[semantic\]" in result.stdout
    assert "git+https://github.com/sengine-team/agent-practice-docs@v9.9.9" in result.stdout
    assert "scripts/build_plugin.py" in result.stdout
    assert "--host codex" in result.stdout
    assert "--mode repo" in result.stdout
    assert "codex plugin marketplace remove agent-practice-docs-repo" in result.stdout
    assert "codex plugin marketplace remove agent-practice-docs-local" in result.stdout
    assert "codex plugin add agent-practice-docs@agent-practice-docs-repo" in result.stdout

    local = subprocess.run(
        [str(script), "local", "--host", "none", "--dry-run"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "cd " in local.stdout
    assert "uv tool install --force --reinstall --editable" in local.stdout


def test_install_script_defaults_to_the_release_pin() -> None:
    result = subprocess.run(
        [str(ROOT / "install.sh"), "repo", "--host", "none", "--dry-run", "--skip-ref-check"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    assert f"git+https://github.com/sengine-team/agent-practice-docs@{RELEASE_PIN}" in result.stdout


@pytest.mark.parametrize(
    ("ref", "override"),
    [
        ("v0.14.0", None),
        ("v0.14.0.dev0", "agent-practice-docs"),
    ],
)
def test_repo_installer_selects_distribution_for_cli_plugin_and_warmup(
    ref: str, override: str | None
) -> None:
    env = {**os.environ, "AGENT_PRACTICE_DOCS_DISTRIBUTION": override or ""}
    repo_url = "https://example.com/renamed"
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "repo",
            "--host",
            "codex",
            "--dry-run",
            "--skip-ref-check",
            "--repo-url",
            repo_url,
            "--ref",
            ref,
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.count(rf"agent-practice-docs\[semantic\]\ @\ git+{repo_url}@{ref}") == 2
    assert "--distribution agent-practice-docs" in result.stdout


def test_client_installer_selects_exact_wheel(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "client",
            "--host",
            "none",
            "--dry-run",
            "--wheel-dir",
            str(tmp_path),
            "--wheel-version",
            "0.14.0",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert str(tmp_path / "agent_practice_docs-0.14.0-py3-none-any.whl") in result.stdout


def test_client_installer_requires_the_selected_wheel(tmp_path: Path) -> None:
    result = subprocess.run(
        [str(ROOT / "install.sh"), "client", "--host", "none", "--wheel-dir", str(tmp_path)],
        cwd=ROOT,
        env={
            **os.environ,
            "AGENT_PRACTICE_DOCS_DISTRIBUTION": "",
            "AGENT_PRACTICE_DOCS_WHEEL_VERSION": "",
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert f"agent_practice_docs-{PROJECT_VERSION}-py3-none-any.whl" in result.stderr
    assert "uv tool install" not in result.stdout


def test_install_script_dry_run_does_not_require_explicit_host_cli(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_REPO_REF": "v9.9.9",
        "PATH": f"{tmp_path}:/usr/bin:/bin",
    }
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "repo",
            "--host",
            "codex",
            "--dry-run",
            "--skip-ref-check",
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "codex plugin add agent-practice-docs@agent-practice-docs-repo" in result.stdout
    assert "codex CLI not found" not in result.stderr


def test_install_script_default_python_pin_matches_build_plugin_uvx_python() -> None:
    # The two interpreter pins must never drift apart: build_plugin.py's uvx launch and
    # install.sh's standalone client-mode `uv tool install` both need the same floor.
    script = (ROOT / "install.sh").read_text(encoding="utf-8")
    match = re.search(
        r'AGENT_PRACTICE_DOCS_PYTHON="\$\{AGENT_PRACTICE_DOCS_PYTHON:-([^}]+)\}"', script
    )
    assert match is not None, "install.sh must define a AGENT_PRACTICE_DOCS_PYTHON default"
    assert match.group(1) == build_plugin.UVX_PYTHON


def test_install_script_client_uv_tool_install_pins_python_interpreter() -> None:
    base_env = {k: v for k, v in os.environ.items() if k != "AGENT_PRACTICE_DOCS_PYTHON"}
    default_result = subprocess.run(
        [str(ROOT / "install.sh"), "client", "--host", "none", "--dry-run"],
        cwd=ROOT,
        env=base_env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert (
        f"uv tool install --force --reinstall --python {build_plugin.UVX_PYTHON} --find-links"
        in default_result.stdout
    )

    override_result = subprocess.run(
        [str(ROOT / "install.sh"), "client", "--host", "none", "--dry-run"],
        cwd=ROOT,
        env={**base_env, "AGENT_PRACTICE_DOCS_PYTHON": "3.99"},
        check=True,
        capture_output=True,
        text=True,
    )
    assert (
        "uv tool install --force --reinstall --python 3.99 --find-links" in override_result.stdout
    )


def test_install_script_client_device_forwards_default_and_gpu_selection() -> None:
    default_result = subprocess.run(
        [str(ROOT / "install.sh"), "client", "--host", "codex", "--dry-run"],
        cwd=ROOT,
        env=os.environ,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--client-device cpu" in default_result.stdout

    gpu_result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "client",
            "--host",
            "codex",
            "--client-device",
            "gpu",
            "--dry-run",
        ],
        cwd=ROOT,
        env=os.environ,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--client-device gpu" in gpu_result.stdout


def test_install_script_rejects_unknown_client_device_before_install() -> None:
    result = subprocess.run(
        [
            str(ROOT / "install.sh"),
            "client",
            "--host",
            "none",
            "--client-device",
            "accelerator",
            "--dry-run",
        ],
        cwd=ROOT,
        env=os.environ,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "Invalid client device: accelerator" in result.stderr
    assert "uv tool install" not in result.stdout


def test_build_plugin_dry_run_forwards_tool_and_local_bin_dir_only_when_set(
    tmp_path: Path,
) -> None:
    base_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("AGENT_PRACTICE_DOCS_TOOL_BIN_DIR", "AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR")
    }

    unset_result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex", "--dry-run"],
        cwd=ROOT,
        env=base_env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--tool-bin-dir" not in unset_result.stdout
    assert "--local-bin-dir" not in unset_result.stdout

    tool_bin = str(tmp_path / "tool-bin")
    local_bin = str(tmp_path / "local-bin")
    set_result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex", "--dry-run"],
        cwd=ROOT,
        env={
            **base_env,
            "AGENT_PRACTICE_DOCS_TOOL_BIN_DIR": tool_bin,
            "AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR": local_bin,
        },
        check=True,
        capture_output=True,
        text=True,
    )
    assert f"--tool-bin-dir {tool_bin}" in set_result.stdout
    assert f"--local-bin-dir {local_bin}" in set_result.stdout


def test_publish_wheel_builds_when_none_is_published(tmp_path: Path) -> None:
    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--host", "none", "--dry-run", "--publish-wheel"],
        cwd=ROOT,
        env={**os.environ, "AGENT_PRACTICE_DOCS_WHEEL_DIR": str(tmp_path)},
        check=True,
        capture_output=True,
        text=True,
    )
    assert "uv build --wheel --out-dir" in result.stdout
    assert "already published" not in result.stderr


def test_publish_wheel_skips_rebuild_when_same_version_exists(tmp_path: Path) -> None:
    # `uv build` is not byte-reproducible, and host clients pin the wheel by SHA-256, so a
    # rebuild that overwrites the same-version file would silently break every client. The
    # owner action must keep the published wheel instead of rebuilding it.
    (tmp_path / f"agent_practice_docs-{PROJECT_VERSION}-py3-none-any.whl").write_bytes(b"pinned")
    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--host", "none", "--dry-run", "--publish-wheel"],
        cwd=ROOT,
        env={**os.environ, "AGENT_PRACTICE_DOCS_WHEEL_DIR": str(tmp_path)},
        check=True,
        capture_output=True,
        text=True,
    )
    assert "uv build --wheel --out-dir" not in result.stdout
    assert f"wheel {PROJECT_VERSION} already published" in result.stderr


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


def _fake_executable(path: Path) -> None:
    path.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)


def _fake_host_cli(path: Path, log_path: Path, fail_command: str) -> None:
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env sh",
                f"printf '%s\\n' \"$*\" >> {str(log_path)!r}",
                f'if [ "$1 $2 $3" = "{fail_command}" ]; then',
                "  exit 17",
                "fi",
                "exit 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    path.chmod(0o755)


def test_install_script_auto_detects_host_clis_for_reinstall(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_executable(bin_dir / "claude")
    _fake_executable(bin_dir / "codex")
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--dry-run"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "claude plugin marketplace remove agent-practice-docs-local" in result.stdout
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-local"
        in result.stdout
    )
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-repo"
        in result.stdout
    )
    assert (
        "claude plugin install --scope user agent-practice-docs@agent-practice-docs-local"
        in result.stdout
    )
    assert "codex plugin marketplace remove agent-practice-docs-local" in result.stdout
    assert "codex plugin add agent-practice-docs@agent-practice-docs-local" in result.stdout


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


def test_install_script_auto_skips_missing_host_clis(tmp_path: Path) -> None:
    env = {**os.environ, "PATH": f"{tmp_path}:/usr/bin:/bin"}
    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--dry-run"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "Claude Code CLI not found on PATH; skipping Claude plugin reinstall." in result.stdout
    assert "Codex CLI not found on PATH; skipping Codex plugin reinstall." in result.stdout
    assert "No Claude/Codex host CLIs found on PATH; CLI install only." in result.stdout


def test_install_script_explicit_missing_host_fails_before_build(tmp_path: Path) -> None:
    env = {**os.environ, "PATH": f"{tmp_path}:/usr/bin:/bin"}
    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "codex CLI not found on PATH" in result.stderr
    assert "scripts/build_plugin.py" not in result.stdout


def test_install_script_stops_when_codex_marketplace_add_fails(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "codex.log"
    _fake_host_cli(bin_dir / "codex", log_path, "plugin marketplace add")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 17
    log = log_path.read_text(encoding="utf-8")
    assert "plugin marketplace add" in log
    assert "plugin add agent-practice-docs@agent-practice-docs-local" not in log


def test_install_script_stops_when_claude_marketplace_add_fails(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "claude.log"
    _fake_host_cli(bin_dir / "claude", log_path, "plugin marketplace add")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "claude"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 17
    log = log_path.read_text(encoding="utf-8")
    assert "plugin marketplace add" in log
    assert "plugin install --scope user agent-practice-docs@agent-practice-docs-local" not in log


def test_install_script_surfaces_missing_entry_point_failure_comprehensibly(
    tmp_path: Path,
) -> None:
    # C3: a manifest naming a missing entry point is a build failure, not a runtime
    # mystery. build_plugin.py raises ValueError, uncaught, naming the exact missing path
    # and the fix; install.sh's build_plugin() must not swallow or obscure that message.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_executable(bin_dir / "codex")
    empty_bin_dir = tmp_path / "empty-local-bin"
    empty_bin_dir.mkdir()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR": str(empty_bin_dir),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "missing installed MCP entry point" in result.stderr
    assert str(empty_bin_dir / "agent-practice-docs") in result.stderr
    assert "uv sync --project" in result.stderr


def test_install_script_bridge_dry_run_replaces_all_variants_for_both_hosts() -> None:
    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--skip-cli", "--host", "both", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "--mode bridge" in out

    # Both hosts remove every conflicting variant (local, repo, client, bridge) before
    # adding the bridge plugin.
    for variant in ("local", "repo", "client", "bridge"):
        assert f"codex plugin remove agent-practice-docs@agent-practice-docs-{variant}" in out
        assert f"codex plugin marketplace remove agent-practice-docs-{variant}" in out
        assert (
            f"claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-{variant}"
            in out
        )
        assert f"claude plugin marketplace remove agent-practice-docs-{variant}" in out

    assert "codex plugin add agent-practice-docs@agent-practice-docs-bridge" in out
    assert (
        "claude plugin install --scope user agent-practice-docs@agent-practice-docs-bridge" in out
    )


def test_install_script_bridge_dry_run_skips_cli_and_model_prewarm() -> None:
    # No --skip-cli here: bridge mode must skip CLI install and semantic prewarm on its own.
    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "codex", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "codex plugin add agent-practice-docs@agent-practice-docs-bridge" in out
    assert "uv tool install" not in out
    assert "agent-practice-docs warm" not in out


def test_install_script_bridge_really_invokes_host_clis_and_builds_wrapper_manifests(
    tmp_path: Path,
) -> None:
    # Real (non-dry-run) execution against fake host CLIs: proves the script actually
    # runs the replace/add sequence and that the real build emits wrapper manifests,
    # rather than only checking what --dry-run would print.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    codex_log = tmp_path / "codex.log"
    claude_log = tmp_path / "claude.log"
    _fake_host_cli_with_plugin_list(
        bin_dir / "codex", codex_log, CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    _fake_host_cli_with_plugin_list(
        bin_dir / "claude", claude_log, CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    _fake_bridge_wrapper(bin_dir / "agent-practice-docs-host-bridge", tmp_path / "wrapper.log")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(tmp_path / "shim-bin"),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "both"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    codex = codex_log.read_text(encoding="utf-8")
    claude = claude_log.read_text(encoding="utf-8")
    for variant in ("local", "repo", "client", "bridge"):
        assert f"plugin remove agent-practice-docs@agent-practice-docs-{variant}" in codex
        assert f"plugin marketplace remove agent-practice-docs-{variant}" in codex
        assert (
            f"plugin uninstall --scope user agent-practice-docs@agent-practice-docs-{variant}"
            in claude
        )
        assert f"plugin marketplace remove agent-practice-docs-{variant}" in claude
    assert "plugin add agent-practice-docs@agent-practice-docs-bridge" in codex
    assert "plugin install --scope user agent-practice-docs@agent-practice-docs-bridge" in claude

    # The real build produced bridge manifests that launch the host wrapper.
    for host, manifest_dir in (("codex", ".codex-plugin"), ("claude", ".claude-plugin")):
        manifest = load_json_object(
            Path(env["AGENT_PRACTICE_DOCS_DIST_DIR"])
            / f"{host}-bridge"
            / "plugins"
            / "agent-practice-docs"
            / manifest_dir
            / "plugin.json"
        )
        server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
        assert server["command"] == "/home/user/.local/bin/agent-practice-docs-host-bridge"
        assert json_list(server["args"]) == ["mcp"]
        assert "env" not in server


def _checkout_dist_snapshot() -> dict[str, tuple[int, int]]:
    """Every file under the checkout's dist/, with size and mtime."""
    dist = ROOT / "dist"
    if not dist.is_dir():
        return {}
    return {
        str(path.relative_to(dist)): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in sorted(dist.rglob("*"))
        if path.is_file()
    }


def test_real_install_run_leaves_the_checkout_dist_untouched(tmp_path: Path) -> None:
    """The suite must not rewrite the marketplace artifacts a live session is reading.

    install.sh built into $ROOT/dist unconditionally and these real, non-dry-run
    install tests run with cwd=ROOT, so `make test` rewrote dist/claude-bridge and
    dist/codex-bridge in place. Those are the marketplace roots a running Claude or
    Codex session loads the plugin from. Running the suite inside a container
    therefore stamped container paths into the artifacts the host was using, which
    is how a SessionStart hook ended up pointing at /workspaces/... on the host.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_host_cli_with_plugin_list(
        bin_dir / "codex", tmp_path / "codex.log", CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    _fake_host_cli_with_plugin_list(
        bin_dir / "claude",
        tmp_path / "claude.log",
        CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="bridge"),
    )
    _fake_bridge_wrapper(bin_dir / "agent-practice-docs-host-bridge", tmp_path / "wrapper.log")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(tmp_path / "shim-bin"),
    }

    before = _checkout_dist_snapshot()
    result = subprocess.run(  # noqa: S603
        [str(ROOT / "install.sh"), "bridge", "--host", "both"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    assert _checkout_dist_snapshot() == before
    built = Path(env["AGENT_PRACTICE_DOCS_DIST_DIR"])
    assert (
        built / "codex-bridge" / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json"
    ).is_file()
    assert (
        built / "claude-bridge" / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json"
    ).is_file()


def test_make_plugin_build_leaves_the_checkout_dist_untouched() -> None:
    """The Makefile build targets stage artifacts too, and hardcoded dist/ paths.

    install.sh is not the only writer: `make build-plugins-local` and
    `make build-plugins-repo` pass --target dist/<host>-<mode> literally, and a test
    runs both from the checkout. One staging location has to answer to one setting,
    or the next writer reintroduces this.
    """
    before = _checkout_dist_snapshot()
    subprocess.run(  # noqa: S603
        ["make", "build-plugins-local"],  # noqa: S607
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert _checkout_dist_snapshot() == before
    built = Path(os.environ["AGENT_PRACTICE_DOCS_DIST_DIR"])
    assert (
        built / "codex-local" / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json"
    ).is_file()
    assert (
        built / "claude-local" / "plugins" / "agent-practice-docs" / "hooks" / "hooks.json"
    ).is_file()


CODEX_PLUGIN_LIST_TEMPLATE = """Marketplace `agent-practice-docs-{mode}`
/somewhere/.agents/plugins/marketplace.json

PLUGIN                     STATUS              VERSION  PATH
agent-practice-docs@agent-practice-docs-{mode}   installed, enabled  0.0.0    /somewhere/plugins/agent-practice-docs
"""


@pytest.mark.parametrize(
    ("marketplace", "plugin", "extra_rows", "list_status"),
    [
        pytest.param(True, True, 0, 0, id="present"),
        pytest.param(True, True, 16_384, 0, id="present-in-large-list"),
        pytest.param(True, False, 16_384, 0, id="missing-plugin-in-large-list"),
        pytest.param(False, True, 0, 0, id="missing-marketplace"),
        pytest.param(False, False, 0, 7, id="list-command-failed"),
        pytest.param(True, True, 0, 7, id="list-command-failed-with-matching-rows"),
    ],
)
def test_verify_codex_plugin_listing(
    tmp_path: Path, marketplace: bool, plugin: bool, extra_rows: int, list_status: int
) -> None:
    # Load only the verifier and the installer's shell options. The mock supports
    # only `plugin list`, so this test cannot attempt any installation.
    installer = (ROOT / "install.sh").read_text(encoding="utf-8")
    verifier = re.search(
        r"^verify_codex_plugin\(\) \{\n.*?^\}$", installer, re.MULTILINE | re.DOTALL
    )
    assert verifier is not None
    shell_options = next(line for line in installer.splitlines() if line.startswith("set "))
    assert shell_options == "set -euo pipefail"
    header, plugin_row, _ = CODEX_PLUGIN_LIST_TEMPLATE.format(mode="local").rsplit("\n", 2)
    listing = (f"{header}\n" if marketplace else "") + (f"{plugin_row}\n" if plugin else "")
    listing += "fixture@other   installed, enabled  1.0.0    /fixture/plugins/other\n" * extra_rows
    (tmp_path / "listing.txt").write_text(listing, encoding="utf-8")

    mock_and_call = """
codex() {
  printf '%s\\n' "$@" > mock-args.txt
  [[ $# -eq 2 && $1 == plugin && $2 == list ]] || return 99
  cat listing.txt
  if [[ $list_status -ne 0 ]]; then
    printf 'mock listing error\\n' >&2
  fi
  return "$list_status"
}
list_status=$1
DRY_RUN=0
MODE=local
verify_codex_plugin
printf 'verification completed\\n'
"""
    result = subprocess.run(
        [
            "bash",
            "-p",
            "-c",
            f"{shell_options}\n{verifier[0]}\n{mock_and_call}",
            "bash",
            str(list_status),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert (tmp_path / "mock-args.txt").read_text(encoding="utf-8") == "plugin\nlist\n"
    if list_status:
        assert result.returncode == 1
        assert result.stdout == ""
        assert result.stderr.splitlines() == [
            "mock listing error",
            f"ERROR: Codex registration verification failed: 'codex plugin list' exited with status {list_status}.",
        ]
    elif marketplace and plugin:
        assert result.returncode == 0, result.stderr
        assert "Verified Codex registration" in result.stdout
        assert result.stdout.endswith("verification completed\n")
        assert result.stderr == ""
    else:
        assert result.returncode == 1
        assert result.stdout == ""
        assert "Codex registration verification failed" in result.stderr
        assert ("marketplace 'agent-practice-docs-local' is not registered" in result.stderr) == (
            not marketplace
        )
        assert (
            "plugin agent-practice-docs@agent-practice-docs-local is not installed and enabled"
            in result.stderr
        ) == (not plugin)


CLAUDE_PLUGIN_LIST_TEMPLATE = """Installed plugins:

  ❯ agent-practice-docs@agent-practice-docs-{mode}
    Version: 0.0.0
    Scope: user
    Status: ✔ enabled
"""


def _fake_host_cli_with_plugin_list(path: Path, log_path: Path, plugin_list: str) -> None:
    list_file = path.parent / f"{path.name}-plugin-list.txt"
    list_file.write_text(plugin_list, encoding="utf-8")
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env sh",
                f"printf '%s\\n' \"$*\" >> {str(log_path)!r}",
                'if [ "$1 $2" = "plugin list" ]; then',
                f"  cat {str(list_file)!r}",
                "fi",
                "exit 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    path.chmod(0o755)


def _fake_bridge_wrapper(path: Path, log_path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env sh",
                f"printf '%s\\n' \"$*\" >> {str(log_path)!r}",
                "exit 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    path.chmod(0o755)


def test_install_script_fails_when_codex_registration_missing_after_add(tmp_path: Path) -> None:
    # `codex plugin add` exits 0 but the registration never lands in config.toml
    # (the state this repo hit when an external config rewrite wiped it). The
    # installer must fail actionably instead of claiming success off a stale cache.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "codex.log"
    _fake_host_cli_with_plugin_list(bin_dir / "codex", log_path, "No plugins installed.\n")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "plugin add agent-practice-docs@agent-practice-docs-local" in log_path.read_text(
        encoding="utf-8"
    )
    assert "Codex registration verification failed" in result.stderr
    assert "cache" in result.stderr


def test_install_script_verifies_codex_registration_after_add(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "codex.log"
    _fake_host_cli_with_plugin_list(
        bin_dir / "codex", log_path, CODEX_PLUGIN_LIST_TEMPLATE.format(mode="local")
    )
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "Verified Codex registration" in result.stdout


def test_install_script_fails_when_claude_registration_missing_after_install(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "claude.log"
    _fake_host_cli_with_plugin_list(bin_dir / "claude", log_path, "No plugins installed.\n")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "claude"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "Claude registration verification failed" in result.stderr


def test_install_script_verifies_claude_registration_after_install(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "claude.log"
    _fake_host_cli_with_plugin_list(
        bin_dir / "claude", log_path, CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="local")
    )
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    result = subprocess.run(
        [str(ROOT / "install.sh"), "local", "--skip-cli", "--host", "claude"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "Verified Claude registration" in result.stdout


def test_install_script_bridge_installs_forwarding_agent_practice_docs_shim(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim_dir = tmp_path / "shim-bin"
    codex_log = tmp_path / "codex.log"
    claude_log = tmp_path / "claude.log"
    wrapper_log = tmp_path / "wrapper.log"
    _fake_host_cli_with_plugin_list(
        bin_dir / "codex", codex_log, CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    _fake_host_cli_with_plugin_list(
        bin_dir / "claude", claude_log, CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    _fake_bridge_wrapper(bin_dir / "agent-practice-docs-host-bridge", wrapper_log)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(shim_dir),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "both"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    shim = shim_dir / "agent-practice-docs"
    assert shim.exists()
    assert shim.stat().st_mode & stat.S_IXUSR
    assert "agent-practice-docs bridge shim" in shim.read_text(encoding="utf-8")

    # The shim forwards bare `agent-practice-docs <args>` to `agent-practice-docs-host-bridge cli <args>`.
    subprocess.run(
        [str(shim), "status", "--json"],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        check=True,
        capture_output=True,
        text=True,
    )
    assert "cli status --json" in wrapper_log.read_text(encoding="utf-8")


def test_install_script_bridge_fails_without_host_bridge_wrapper(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_host_cli_with_plugin_list(
        bin_dir / "codex", tmp_path / "codex.log", CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(tmp_path / "shim-bin"),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "agent-practice-docs-host-bridge" in result.stderr
    assert not (tmp_path / "shim-bin" / "agent-practice-docs").exists()


def test_install_script_bridge_keeps_foreign_agent_practice_docs_binary(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim_dir = tmp_path / "shim-bin"
    shim_dir.mkdir()
    foreign = shim_dir / "agent-practice-docs"
    foreign.write_text("#!/usr/bin/env sh\necho real agent-practice-docs\n", encoding="utf-8")
    foreign.chmod(0o755)
    _fake_host_cli_with_plugin_list(
        bin_dir / "codex", tmp_path / "codex.log", CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    _fake_bridge_wrapper(bin_dir / "agent-practice-docs-host-bridge", tmp_path / "wrapper.log")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(shim_dir),
    }

    result = subprocess.run(
        [str(ROOT / "install.sh"), "bridge", "--host", "codex"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (
        foreign.read_text(encoding="utf-8") == "#!/usr/bin/env sh\necho real agent-practice-docs\n"
    )
    assert "not the bridge shim" in result.stderr


def test_build_plugin_generates_codex_local_marketplace(tmp_path: Path) -> None:
    target = tmp_path / "codex-local"
    subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "local",
            "--target",
            str(target),
            "--cachebuster",
            "test",
        ],
        cwd=ROOT,
        check=True,
    )

    marketplace = load_json_object(target / ".agents" / "plugins" / "marketplace.json")
    assert marketplace["name"] == "agent-practice-docs-local"
    plugins = json_list(marketplace["plugins"])
    first_plugin = json_object(plugins[0])
    assert first_plugin["source"] == {
        "source": "local",
        "path": "./plugins/agent-practice-docs",
    }

    plugin_root = target / "plugins" / "agent-practice-docs"
    manifest = load_json_object(plugin_root / ".codex-plugin" / "plugin.json")

    assert manifest["version"] == f"{PROJECT_VERSION}+local.test"
    assert not (plugin_root / ".mcp.json").exists()
    assert (plugin_root / "skills" / "using-agent-practice-docs" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "context-curator" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-cleanup" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-retirer" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-migrator" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-migrator" / "agents" / "openai.yaml").exists()
    assert not (plugin_root / "skills" / "spec-retirer" / "SKILL.md").exists()

    mcp_servers = json_object(manifest["mcpServers"])
    server = json_object(mcp_servers["agent-practice-docs"])
    # Local mode names the checkout's own installed entry point directly instead of
    # launching through `uv run`, so no uv process outlives the MCP server (and holds the
    # shared uv cache lock). The `semantic` dev dependency group already populates it.
    # The expected path is derived, not literal `.venv/bin`: build_plugin.py's
    # _resolve_local_bin_dir honours UV_PROJECT_ENVIRONMENT when it is set (this
    # container sets it to `.venv-container`), and the subprocess above inherits that
    # same environment, so a hardcoded `.venv` would fail wherever that variable is set.
    assert server["command"] == str(_expected_local_entry_point())
    assert json_list(server["args"]) == ["mcp"]
    assert server["startup_timeout_sec"] == MCP_STARTUP_TIMEOUT_SEC
    assert server["tool_timeout_sec"] == MCP_TOOL_TIMEOUT_SEC


def test_build_plugin_generates_claude_repo_pinned_marketplace(tmp_path: Path) -> None:
    target = tmp_path / "claude-repo"
    subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "claude",
            "--mode",
            "repo",
            "--target",
            str(target),
            "--repo-ref",
            "v9.9.9",
        ],
        cwd=ROOT,
        check=True,
    )

    marketplace = load_json_object(target / ".claude-plugin" / "marketplace.json")
    assert marketplace["name"] == "agent-practice-docs-repo"
    plugins = json_list(marketplace["plugins"])
    first_plugin = json_object(plugins[0])
    assert first_plugin["source"] == "./plugins/agent-practice-docs"

    plugin_root = target / "plugins" / "agent-practice-docs"
    manifest = load_json_object(plugin_root / ".claude-plugin" / "plugin.json")
    author = json_object(manifest["author"])
    assert author["name"] == "sengine-team"
    assert (plugin_root / "skills" / "using-agent-practice-docs" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-cleanup" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-retirer" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-migrator" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-migrator" / "agents" / "openai.yaml").exists()
    assert not (plugin_root / "skills" / "spec-retirer" / "SKILL.md").exists()

    mcp_servers = json_object(manifest["mcpServers"])
    server = json_object(mcp_servers["agent-practice-docs"])
    args = json_list(server["args"])
    assert server["command"] == "uvx"
    assert args == [
        "--python",
        "3.13",
        "--from",
        "agent-practice-docs[semantic] @ git+https://github.com/sengine-team/agent-practice-docs@v9.9.9",
        "agent-practice-docs",
        "mcp",
    ]
    assert server["startup_timeout_sec"] == MCP_STARTUP_TIMEOUT_SEC
    assert server["tool_timeout_sec"] == MCP_TOOL_TIMEOUT_SEC


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_build_plugin_generates_host_bridge_marketplace(tmp_path: Path, host: str) -> None:
    target = tmp_path / f"{host}-bridge"
    subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            host,
            "--mode",
            "bridge",
            "--target",
            str(target),
            "--bridge-command",
            "/home/user/.local/bin/agent-practice-docs-host-bridge",
            "--cachebuster",
            "test",
        ],
        cwd=ROOT,
        check=True,
    )

    manifest_dir = ".claude-plugin" if host == "claude" else ".codex-plugin"
    plugin_root = target / "plugins" / "agent-practice-docs"
    manifest = load_json_object(plugin_root / manifest_dir / "plugin.json")

    # The bridge manifest launches the host wrapper, not uv/uvx/the package.
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    assert server["command"] == "/home/user/.local/bin/agent-practice-docs-host-bridge"
    assert json_list(server["args"]) == ["mcp"]
    assert "env" not in server
    assert server["startup_timeout_sec"] == MCP_STARTUP_TIMEOUT_SEC
    assert server["tool_timeout_sec"] == MCP_TOOL_TIMEOUT_SEC
    assert manifest["version"] == f"{PROJECT_VERSION}+bridge.test"

    # The wrapper owns the runtime: no uv/uvx/[semantic]/shared-daemon env leaks in.
    blob = json.dumps(manifest)
    assert "uvx" not in blob
    assert "--find-links" not in blob
    assert "[semantic]" not in blob
    assert "AGENT_PRACTICE_DOCS_EMBED" not in blob

    # Skills, hooks, and process docs are preserved exactly as in the other modes.
    assert (plugin_root / "skills" / "using-agent-practice-docs" / "SKILL.md").exists()
    assert (plugin_root / "skills" / "doc-cleanup" / "SKILL.md").exists()
    assert (plugin_root / "hooks" / "hooks.json").exists()
    assert (plugin_root / "hooks" / "completion_gate.py").exists()
    assert (plugin_root / "docs" / "process" / "context-curation.md").exists()


def test_build_plugin_rejects_repo_url_userinfo(tmp_path: Path) -> None:
    target = tmp_path / "codex-repo"
    result = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "repo",
            "--target",
            str(target),
            "--repo-url",
            "https://ghp_EXAMPLESECRET@github.com/org/repo",
            "--repo-ref",
            "v1.2.3",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "must not include credentials" in result.stderr
    assert not target.exists()


def test_build_plugin_rejects_repo_url_query_secret(tmp_path: Path) -> None:
    target = tmp_path / "codex-repo"
    result = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "repo",
            "--target",
            str(target),
            "--repo-url",
            "https://github.com/org/repo?token=ghp_EXAMPLESECRET",
            "--repo-ref",
            "v1.2.3",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "must not include credentials" in result.stderr
    assert "ghp_EXAMPLESECRET" not in result.stderr
    assert not target.exists()


def test_build_plugin_rejects_token_scp_style_repo_url(tmp_path: Path) -> None:
    target = tmp_path / "codex-repo"
    result = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "repo",
            "--target",
            str(target),
            "--repo-url",
            "ghp_EXAMPLESECRET@github.com:org/repo",
            "--repo-ref",
            "v1.2.3",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "scp-style user must be 'git'" in result.stderr
    assert "ghp_EXAMPLESECRET" not in result.stderr
    assert not target.exists()


def test_build_plugin_rejects_branch_repo_ref(tmp_path: Path) -> None:
    target = tmp_path / "codex-repo"
    result = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "repo",
            "--target",
            str(target),
            "--repo-ref",
            "main",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "semver tag or full commit SHA" in result.stderr
    assert not target.exists()


def test_build_plugin_rejects_short_commit_sha_repo_ref(tmp_path: Path) -> None:
    target = tmp_path / "codex-repo"
    result = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "repo",
            "--target",
            str(target),
            "--repo-ref",
            "123abcd",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "full commit SHA" in result.stderr
    assert not target.exists()


def test_repo_owned_plugin_artifact_validator_passes() -> None:
    subprocess.run(
        ["make", "build-plugins-local"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["make", "build-plugins-repo"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    result = subprocess.run(
        ["uv", "run", "python", "scripts/validate_plugin_artifacts.py"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "Repo-owned plugin artifact validation passed" in result.stdout


def test_build_plugin_refuses_to_delete_unmarked_external_target(tmp_path: Path) -> None:
    target = tmp_path / "victim"
    target.mkdir()
    (target / "important.txt").write_text("keep\n", encoding="utf-8")

    result = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "local",
            "--target",
            str(target),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert (target / "important.txt").read_text(encoding="utf-8") == "keep\n"
    assert "refusing to remove existing unmarked target" in result.stderr


def test_build_plugin_marketplace_identity_comes_from_mode(tmp_path: Path) -> None:
    target = tmp_path / "custom-name"
    subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "local",
            "--target",
            str(target),
        ],
        cwd=ROOT,
        check=True,
    )

    marketplace = load_json_object(target / ".agents" / "plugins" / "marketplace.json")
    assert marketplace["name"] == "agent-practice-docs-local"
    interface = json_object(marketplace["interface"])
    assert interface["displayName"] == "Agent Practice Docs Local"


def test_build_plugin_default_local_cachebuster_changes(tmp_path: Path) -> None:
    one = tmp_path / "one"
    two = tmp_path / "two"
    for target in (one, two):
        subprocess.run(
            [
                "uv",
                "run",
                "python",
                "scripts/build_plugin.py",
                "--host",
                "codex",
                "--mode",
                "local",
                "--target",
                str(target),
            ],
            cwd=ROOT,
            check=True,
        )

    one_manifest = load_json_object(
        one / "plugins" / "agent-practice-docs" / ".codex-plugin" / "plugin.json"
    )
    two_manifest = load_json_object(
        two / "plugins" / "agent-practice-docs" / ".codex-plugin" / "plugin.json"
    )
    v1 = json_string(one_manifest["version"])
    v2 = json_string(two_manifest["version"])
    assert v1 != v2
    assert v1.startswith(f"{PROJECT_VERSION}+local.")
    assert v2.startswith(f"{PROJECT_VERSION}+local.")


def test_sdist_excludes_dev_and_build_artifacts(tmp_path: Path) -> None:
    out_dir = tmp_path / "dist"
    subprocess.run(
        ["uv", "build", "--sdist", "--out-dir", str(out_dir)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    archives = sorted(out_dir.glob("*.tar.gz"))
    assert [archive.name for archive in archives] == [
        f"agent_practice_docs-{PROJECT_VERSION}.tar.gz"
    ]
    template_sources = {
        "research": "docs/research/TEMPLATE.md",
        "spec": "docs/specs/TEMPLATE.md",
        "plan": "docs/plans/TEMPLATE.md",
        "runbook": "docs/runbooks/TEMPLATE.md",
        "decision": "docs/decisions/TEMPLATE.md",
        "issue": "docs/issues/TEMPLATE.md",
    }
    with tarfile.open(archives[0]) as archive:
        names = archive.getnames()
        for kind, source_path in template_sources.items():
            member = next(name for name in names if name.endswith(source_path))
            extracted = archive.extractfile(member)
            assert extracted is not None
            assert extracted.read() == (ROOT / source_path).read_bytes(), kind

    assert any(name.endswith("/src/agent_practice_docs/__init__.py") for name in names)
    assert any(name.endswith("/skills/using-agent-practice-docs/SKILL.md") for name in names)
    assert any(name.endswith("/skills/context-curator/SKILL.md") for name in names)
    assert any(name.endswith("/skills/doc-migrator/SKILL.md") for name in names)
    assert any(name.endswith("/skills/doc-migrator/agents/openai.yaml") for name in names)
    default_templates = tuple(f"/{path}" for path in template_sources.values())
    assert all(any(name.endswith(template) for name in names) for template in default_templates)
    forbidden = (
        "/.github/",
        "/.superpowers/",
        "/dist/",
        "/scripts/",
        "/tests/",
        "/Makefile",
        "/install.sh",
        "/uv.lock",
    )
    assert not any(any(part in f"/{name}" for part in forbidden) for name in names)
    assert not any(
        "/docs/" in name and not any(name.endswith(template) for template in default_templates)
        for name in names
    )

    unpacked = tmp_path / "unpacked"
    with tarfile.open(archives[0]) as archive:
        archive.extractall(unpacked, filter="data")
    source_root = next(unpacked.iterdir())
    wheel_dir = tmp_path / "wheel"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(wheel_dir), str(source_root)],
        check=True,
        capture_output=True,
        text=True,
    )
    wheel = next(wheel_dir.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        wheel_names = archive.namelist()
        for kind, source_path in template_sources.items():
            package_path = f"agent_practice_docs/templates/{kind}.md"
            assert package_path in wheel_names
            assert archive.read(package_path) == (ROOT / source_path).read_bytes()


def test_pyproject_and_precommit_define_dev_gates() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    groups = pyproject["dependency-groups"]
    lint_deps = "\n".join(groups["lint"])

    assert pyproject["tool"]["uv"]["required-version"] == ">=0.11.16"
    assert any(item["include-group"] == "lint" for item in groups["dev"])
    assert any(item["include-group"] == "test" for item in groups["dev"])
    assert "pre-commit" in lint_deps
    assert "gitlint" in lint_deps
    assert pyproject["tool"]["ruff"]["line-length"] == 100
    assert pyproject["tool"]["basedpyright"]["include"] == [
        "src",
        "tests",
        "scripts",
        "marketplace",
    ]
    assert "/tests" in pyproject["tool"]["hatch"]["build"]["targets"]["sdist"]["exclude"]
    assert "/skills" in pyproject["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]

    precommit = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    for expected in (
        "default_install_hook_types: [pre-commit, commit-msg]",
        "pre-commit/pre-commit-hooks",
        "gitleaks/gitleaks",
        "astral-sh/ruff-pre-commit",
        "uv-lock-check",
        "basedpyright",
        "jorisroovers/gitlint",
    ):
        assert expected in precommit

    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "uv sync --locked --group all-dev --extra semantic" in workflow
    assert "make ci" in workflow
    assert "make repo-ref-check" in workflow
    assert "startsWith(github.ref, 'refs/tags/')" in workflow
