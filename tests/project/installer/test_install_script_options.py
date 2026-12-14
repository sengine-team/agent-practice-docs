"""Install targets, install script modes and dry-run options, and wheel publishing."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

from scripts import build_plugin
from tests.conftest import json_object, json_string
from tests.project.install_support import PROJECT_VERSION, ROOT, minimal_shell_path

RELEASE_PIN = (ROOT / "release-pin.txt").read_text(encoding="utf-8").strip()


def test_justfile_exposes_local_and_repo_pinned_install_targets() -> None:
    justfile = (ROOT / "justfile").read_text(encoding="utf-8")

    for target in (
        "install *args:",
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
        assert target in justfile

    assert "./install.sh local" in justfile
    assert "./install.sh repo" in justfile
    assert '@./install.sh "$@"' in justfile
    assert "uv run python scripts/build_plugin.py" in justfile
    assert "uv run python scripts/validate_plugin_artifacts.py" in justfile
    assert "uv run python scripts/mcp_startup_smoke.py" in justfile
    assert "--fixture-repo" in justfile
    assert "--disable-semantic" in justfile
    assert "--call-find-docs" in justfile
    assert '--find-query "repo-wide doc discovery"' in justfile
    assert "--expect-path docs/architecture/discovery-indexing.md" in justfile
    assert "--expect-backend hybrid" in justfile
    assert "rm -f dist/*.tar.gz dist/*.whl" in justfile
    assert "git ls-files --error-unmatch" in justfile
    assert "dist/codex-local/plugins/agent-practice-docs/.codex-plugin/plugin.json" in justfile
    assert "dist/claude-local/plugins/agent-practice-docs/.claude-plugin/plugin.json" in justfile
    assert "dist/codex-repo/plugins/agent-practice-docs/.codex-plugin/plugin.json" in justfile
    assert "dist/claude-repo/plugins/agent-practice-docs/.claude-plugin/plugin.json" in justfile
    assert "--host codex" in justfile
    assert "--host claude" in justfile
    assert "codex plugin remove agent-practice-docs@agent-practice-docs-local" in justfile
    assert "codex plugin remove agent-practice-docs@agent-practice-docs-repo" in justfile
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-local"
        in justfile
    )
    assert (
        "claude plugin uninstall --scope user agent-practice-docs@agent-practice-docs-repo"
        in justfile
    )
    assert "AGENT_PRACTICE_DOCS_REQUIRE_SEMANTIC=1 uv run pytest" in justfile
    assert (
        "release-check: ci-core repo-ref-check mcp-startup-smoke-repo release-source-check"
        in justfile
    )
    assert (
        "ci-core: pre-commit-check test plugin-check mcp-startup-smoke semantic-smoke build"
        in justfile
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
    assert (
        "agent-ops trust-codex-hooks --plugin agent-practice-docs@agent-practice-docs-repo"
        in result.stdout
    )

    local = subprocess.run(
        [str(script), "local", "--host", "none", "--dry-run"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "cd " in local.stdout
    assert "scripts.local_entry install" in local.stdout
    assert "--editable" not in local.stdout


@pytest.mark.parametrize(
    "command",
    [
        ("./install.sh", "local", "--host", "none"),
        ("just", "install-agent-practice-docs", "acp"),
    ],
    ids=("cli", "acp"),
)
def test_local_entry_refuses_a_symlink_into_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: tuple[str, ...]
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "agent-practice-docs").symlink_to(ROOT / "install.sh")
    tool_bin = tmp_path / "tool-bin"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR", str(bin_dir))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tool_bin))
    monkeypatch.setenv(
        "PATH", minimal_shell_path(tmp_path, extra_commands=("uv", "python3", "just"))
    )
    result = subprocess.run(command, cwd=ROOT, check=False, capture_output=True, text=True)

    assert result.returncode == 1
    assert "inside the checkout" in result.stderr
    assert not tool_bin.exists()


def test_local_cli_and_acp_use_the_same_installed_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool_bin = tmp_path / "tool-bin"
    tool_bin.mkdir()
    link = tool_bin / "agent-practice-docs"
    link.symlink_to(ROOT / "install.sh")
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tool_bin))
    monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
    monkeypatch.setenv(
        "PATH", minimal_shell_path(tmp_path, extra_commands=("uv", "python3", "just"))
    )
    cli = ["./install.sh", "local", "--host", "none"]
    subprocess.run(cli, cwd=ROOT, check=True, capture_output=True, text=True)
    acp = subprocess.run(
        ["just", "install-agent-practice-docs", "acp"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    entry = json_object(json.loads(acp.stdout))
    assert link.is_symlink()
    assert link.resolve() == Path(json_string(entry["command"]))
    assert entry["args"] == ["mcp"]
    subprocess.run([*cli, "--uninstall"], cwd=ROOT, check=True, capture_output=True, text=True)
    assert not link.is_symlink()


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
        "PATH": minimal_shell_path(tmp_path),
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
