"""build_plugin marketplace output, repo URL checks, and the untouched checkout dist/."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts import build_plugin
from tests.conftest import json_list, json_object, json_string, load_json_object
from tests.project.install_support import (
    CLAUDE_PLUGIN_LIST_TEMPLATE,
    CODEX_PLUGIN_LIST_TEMPLATE,
    PROJECT_VERSION,
    ROOT,
    fake_bridge_wrapper,
    fake_host_cli_with_plugin_list,
)

MCP_STARTUP_TIMEOUT_SEC = 600


MCP_TOOL_TIMEOUT_SEC = 600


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
    if os.name == "nt":
        return venv_dir / "Scripts" / "agent-practice-docs.exe"
    return venv_dir / "bin" / "agent-practice-docs"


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
    install tests run with cwd=ROOT, so `just test` rewrote dist/claude-bridge and
    dist/codex-bridge in place. Those are the marketplace roots a running Claude or
    Codex session loads the plugin from. Running the suite inside a container
    therefore stamped container paths into the artifacts the host was using, which
    is how a SessionStart hook ended up pointing at /workspaces/... on the host.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_host_cli_with_plugin_list(
        bin_dir / "codex", tmp_path / "codex.log", CODEX_PLUGIN_LIST_TEMPLATE.format(mode="bridge")
    )
    fake_host_cli_with_plugin_list(
        bin_dir / "claude",
        tmp_path / "claude.log",
        CLAUDE_PLUGIN_LIST_TEMPLATE.format(mode="bridge"),
    )
    fake_bridge_wrapper(bin_dir / "agent-practice-docs-host-bridge", tmp_path / "wrapper.log")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AGENT_PRACTICE_DOCS_BIN_DIR": str(tmp_path / "shim-bin"),
    }

    before = _checkout_dist_snapshot()
    result = subprocess.run(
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


@pytest.mark.skipif(os.name == "nt", reason="justfile recipes need a POSIX shell")
def test_just_plugin_build_leaves_the_checkout_dist_untouched() -> None:
    """The justfile build recipes stage artifacts too, and hardcoded dist/ paths.

    install.sh is not the only writer: `just build-plugins-local` and
    `just build-plugins-repo` pass --target dist/<host>-<mode> literally, and a test
    runs both from the checkout. One staging location has to answer to one setting,
    or the next writer reintroduces this.
    """
    before = _checkout_dist_snapshot()
    subprocess.run(
        ["just", "build-plugins-local"],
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


def test_build_plugin_generates_grok_plugin_at_the_staged_plugin_root(tmp_path: Path) -> None:
    target = tmp_path / "grok-local"

    assert (
        build_plugin.main(
            ["--host", "grok", "--mode", "local", "--target", str(target), "--cachebuster", "test"]
        )
        == 0
    )

    plugin_root = target / "plugins" / "agent-practice-docs"
    manifest = load_json_object(plugin_root / ".claude-plugin" / "plugin.json")
    assert manifest["version"] == f"{PROJECT_VERSION}+local.test"
    assert (plugin_root / "skills" / "using-agent-practice-docs" / "SKILL.md").is_file()
    assert (plugin_root / "hooks" / "hooks.json").is_file()


def test_build_plugin_generates_clean_antigravity_bundle(tmp_path: Path) -> None:
    target = tmp_path / "agy-local"

    assert (
        build_plugin.main(
            ["--host", "agy", "--mode", "local", "--target", str(target), "--cachebuster", "test"]
        )
        == 0
    )

    manifest = load_json_object(target / ".antigravity-plugin" / "plugin.json")
    assert manifest["version"] == f"{PROJECT_VERSION}+local.test"
    assert not (target / "hooks" / "hooks.json").exists()
    assert (target / "hooks.json").is_file()
    assert (target / "skills" / "using-agent-practice-docs" / "SKILL.md").is_file()

    mcp_config = load_json_object(target / "mcp_config.json")
    servers = json_object(mcp_config["mcpServers"])
    server = json_object(servers["apd"])
    assert "startup_timeout_sec" not in server
    assert "tool_timeout_sec" not in server


def test_build_plugin_publishes_an_immutable_content_addressed_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot_parent = tmp_path / "snapshots"
    target = tmp_path / "logical-gy"
    arguments = [
        "--host",
        "agy",
        "--mode",
        "repo",
        "--target",
        str(target),
        "--snapshot-parent",
        str(snapshot_parent),
        "--repo-ref",
        "v9.9.9",
    ]

    assert build_plugin.main(arguments) == 0
    first = Path(capsys.readouterr().out.strip())
    assert first.parent == snapshot_parent
    assert first.name.startswith("logical-gy-")
    assert (first / build_plugin.BUILD_MARKER).is_file()

    assert build_plugin.main(arguments) == 0
    second = Path(capsys.readouterr().out.strip())
    assert second == first
    assert not list(snapshot_parent.glob(".logical-gy.*"))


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
    assert author["name"] == "ntwest"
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
    assert (plugin_root / "docs" / "process" / "spec-lifecycle.md").exists()
    assert {
        path.name for path in (plugin_root / "docs" / "process").iterdir() if path.is_file()
    } == {"context-curation.md", "spec-lifecycle.md"}


def test_build_plugin_reads_bridge_command_from_environment(tmp_path: Path) -> None:
    target = tmp_path / "codex-bridge"
    wrapper = tmp_path / "agent-practice-docs-host-bridge"
    result = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "scripts/build_plugin.py",
            "--host",
            "codex",
            "--mode",
            "bridge",
            "--target",
            str(target),
            "--cachebuster",
            "test",
        ],
        cwd=ROOT,
        env={**os.environ, "AGENT_PRACTICE_DOCS_BRIDGE_COMMAND": str(wrapper)},
        check=True,
    )
    assert result.returncode == 0

    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / ".codex-plugin" / "plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    assert server["command"] == str(wrapper)


@pytest.mark.parametrize(
    ("bridge_command", "message"),
    [(None, "bridge mode requires --bridge-command"), ("relative-wrapper", "absolute path")],
)
def test_build_plugin_rejects_unconfigured_or_relative_bridge_command(
    tmp_path: Path, bridge_command: str | None, message: str
) -> None:
    target = tmp_path / "codex-bridge"
    arguments = [
        "uv",
        "run",
        "python",
        "scripts/build_plugin.py",
        "--host",
        "codex",
        "--mode",
        "bridge",
        "--target",
        str(target),
    ]
    if bridge_command is not None:
        arguments.extend(["--bridge-command", bridge_command])
    result = subprocess.run(arguments, cwd=ROOT, capture_output=True, text=True, check=False)

    assert result.returncode != 0
    assert message in result.stderr
    assert not target.exists()


def test_build_plugin_uses_configured_socket_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool_bin_dir = tmp_path / "tool-bin"
    tool_bin_dir.mkdir()
    entry_point = tool_bin_dir / "agent-practice-docs"
    entry_point.write_text("#!/usr/bin/env sh\n", encoding="utf-8")
    entry_point.chmod(0o755)
    socket_dir = tmp_path / "sockets"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(socket_dir))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "custom-owner")

    target = tmp_path / "codex-client"
    build_plugin.build_plugin(
        host="codex",
        mode="client",
        target=target,
        local_source=ROOT,
        repo_url="https://github.com/sengine-team/agent-practice-docs",
        repo_ref="v0.14.0",
        tool_bin_dir=str(tool_bin_dir),
        cachebuster=None,
    )

    manifest = load_json_object(
        target / "plugins" / "agent-practice-docs" / ".codex-plugin" / "plugin.json"
    )
    server = json_object(json_object(manifest["mcpServers"])["agent-practice-docs"])
    env = json_object(server["env"])
    assert env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR"] == str(socket_dir)
    assert env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID"] == "custom-owner"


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


@pytest.mark.skipif(os.name == "nt", reason="justfile recipes need a POSIX shell")
def test_repo_owned_plugin_artifact_validator_passes() -> None:
    subprocess.run(
        ["just", "build-plugins-local"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["just", "build-plugins-repo"],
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
