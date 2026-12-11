#!/usr/bin/env python3
"""agent-practice-docs completion-verification gate (SessionStart --snapshot / Stop --gate)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, cast

Runner = Callable[[list[str]], "tuple[int, str]"]
CommandRunner = Callable[[list[str], Mapping[str, str]], "tuple[int, str]"]
_CLI_COMMAND = "agent-practice-docs"
_PLUGIN_MANIFESTS = (
    Path(".codex-plugin") / "plugin.json",
    Path(".claude-plugin") / "plugin.json",
)
_ANTIGRAVITY_MCP_CONFIG = Path("mcp_config.json")


class AgentPracticeDocsInvocation(NamedTuple):
    """One way to run the agent-practice-docs CLI: argv plus the env the manifest pins on it.

    The MCP manifest carries the shared-daemon settings (socket dir, socket id,
    connect-only). Dropping them makes the CLI spawn its own private model copy on the
    default socket instead of joining the shared daemon, so argv and env travel together.
    """

    argv: list[str]
    env: dict[str, str]


@dataclass
class GateResult:
    block: bool
    reason: str = ""
    new_advisories: list[str] = field(default_factory=list)


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else ""


def changed_md(repo: Path, start_sha: str) -> list[str]:
    out: set[str] = set()
    if start_sha:
        for line in _git(repo, "diff", "--name-only", f"{start_sha}..HEAD").splitlines():
            if line.endswith(".md"):
                out.add(line.strip())
    for line in _git(repo, "status", "--porcelain").splitlines():
        name = line[3:].strip()
        if name.endswith(".md"):
            out.add(name)
    return sorted(out)


def _string_keyed_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, object] = {}
    for key, item in cast("dict[object, object]", value).items():
        if not isinstance(key, str):
            return None
        result[key] = item
    return result


def _string_list(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    result: list[str] = []
    for item in cast("list[object]", value):
        if not isinstance(item, str):
            return None
        result.append(item)
    return result


def _string_env(value: object) -> dict[str, str] | None:
    mapping = _string_keyed_dict(value)
    if mapping is None:
        return None
    result: dict[str, str] = {}
    for key, item in mapping.items():
        if not isinstance(item, str):
            return None
        result[key] = item
    return result


def _json_object(path: Path) -> dict[str, object] | None:
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return _string_keyed_dict(raw)


def _agent_practice_docs_cli_command(command: str, args: list[str]) -> list[str] | None:
    if command in {"uv", "uvx"}:
        if args[-2:] == [_CLI_COMMAND, "mcp"]:
            return [command, *args[:-1]]
        return None
    command_path = Path(command)
    if command_path.is_absolute() and command_path.name == _CLI_COMMAND and args == ["mcp"]:
        return [command]
    return None


def agent_practice_docs_command_from_plugin(
    plugin_root: Path,
) -> AgentPracticeDocsInvocation | None:
    """Derive the CLI invocation from the manifest's agent-practice-docs MCP server entry.

    A manifest whose ``env`` block is present but is not a string-to-string mapping is
    skipped rather than run bare: the env block is what points the CLI at the shared
    daemon, so running without it is worse than trying the next manifest. The skip is
    announced on stderr, because when every manifest is malformed the caller falls back
    to a bare ``agent-practice-docs`` on PATH with no env, which is the private-daemon spawn this
    whole path exists to avoid.
    """
    for manifest_relpath in _PLUGIN_MANIFESTS:
        manifest = _json_object(plugin_root / manifest_relpath)
        if manifest is None:
            continue
        mcp_servers = _string_keyed_dict(manifest.get("mcpServers"))
        if mcp_servers is None:
            continue
        server = _string_keyed_dict(mcp_servers.get("agent-practice-docs"))
        if server is None:
            continue
        command = server.get("command")
        args = _string_list(server.get("args"))
        if not isinstance(command, str) or args is None:
            continue
        raw_env = server.get("env")
        env = {} if raw_env is None else _string_env(raw_env)
        if env is None:
            print(
                f"agent-practice-docs gate: ignoring {manifest_relpath}: its agent-practice-docs env block is not a "
                "string-to-string mapping; the shared-daemon settings cannot be applied",
                file=sys.stderr,
            )
            continue
        cli_command = _agent_practice_docs_cli_command(command, args)
        if cli_command is not None:
            return AgentPracticeDocsInvocation(cli_command, env)
    antigravity_config = _json_object(plugin_root / _ANTIGRAVITY_MCP_CONFIG)
    if antigravity_config is None:
        return None
    mcp_servers = _string_keyed_dict(antigravity_config.get("mcpServers"))
    if mcp_servers is None:
        return None
    server = _string_keyed_dict(mcp_servers.get("apd"))
    if server is None:
        return None
    command = server.get("command")
    args = _string_list(server.get("args"))
    if not isinstance(command, str) or args is None:
        return None
    raw_env = server.get("env")
    env = {} if raw_env is None else _string_env(raw_env)
    if env is None:
        print(
            "agent-practice-docs gate: ignoring mcp_config.json: its apd env block is not a "
            "string-to-string mapping; the shared-daemon settings cannot be applied",
            file=sys.stderr,
        )
        return None
    cli_command = _agent_practice_docs_cli_command(command, args)
    return AgentPracticeDocsInvocation(cli_command, env) if cli_command is not None else None


_BLOCKING_TYPES = {"dangling"}


def run_snapshot(repo: Path, baseline_path: Path, run_agent_practice_docs: Runner) -> None:
    """Record a blocking-only baseline for the current HEAD.

    Uses ``--blocking-only`` so the baseline and the gate use the same type set
    (symmetry — otherwise baseline-only advisories would re-appear as absent and
    falsely land in the ``resolved`` bucket on the next gate run).
    """
    run_agent_practice_docs(
        ["check", "--repo", str(repo), "--update-baseline", str(baseline_path), "--blocking-only"]
    )


def run_gate(
    repo: Path,
    baseline_path: Path,
    start_sha: str,
    stop_hook_active: bool,
    run_agent_practice_docs: Runner,
) -> GateResult:
    if stop_hook_active:
        return GateResult(block=False)
    if not changed_md(repo, start_sha):
        return GateResult(block=False)
    if not baseline_path.exists():
        return GateResult(block=False, reason="no baseline snapshot; gate skipped")
    run_agent_practice_docs(["reindex", "--repo", str(repo)])
    # --blocking-only skips the repo-wide reference scan (orphan computation), making
    # the gate fast.  Advisory findings (orphan/field_conflict/legacy_unverified) are
    # no longer surfaced per-stop — that is a deliberate tradeoff accepted in P1.
    # NOTE: _BLOCKING_TYPES={"dangling"} is narrower than blocking_capable_types() (the
    # full error set).  The gate therefore blocks on a subset of true strict-blockers;
    # broadening _BLOCKING_TYPES to match is out of P1 scope.
    args = [
        "check",
        "--repo",
        str(repo),
        "--json",
        "--baseline",
        str(baseline_path),
        "--blocking-only",
    ]
    _, out = run_agent_practice_docs(args)
    try:
        raw_payload: object = json.loads(out or "{}")
    except json.JSONDecodeError:
        return GateResult(
            block=False, reason="agent-practice-docs check produced no JSON; gate skipped"
        )
    payload = _string_keyed_dict(raw_payload)
    if payload is None:
        return GateResult(
            block=False, reason="agent-practice-docs check JSON was not a JSON object; gate skipped"
        )
    baseline_issues = _string_keyed_dict(payload.get("baseline_issues")) or {}
    new_issues_raw = baseline_issues.get("new")
    new_issues = cast("list[object]", new_issues_raw) if isinstance(new_issues_raw, list) else []
    new_types: list[str] = []
    for issue_raw in new_issues:
        issue = _string_keyed_dict(issue_raw)
        if issue is None:
            continue
        issue_type = issue.get("type")
        if isinstance(issue_type, str):
            new_types.append(issue_type)
    blocking = [t for t in new_types if t in _BLOCKING_TYPES]
    advisories = [t for t in new_types if t not in _BLOCKING_TYPES]
    if blocking:
        return GateResult(
            block=True, reason=f"new dangling reference(s): {blocking}", new_advisories=advisories
        )
    return GateResult(block=False, new_advisories=advisories)


def _plugin_root() -> Path:
    return Path(__file__).resolve().parents[1]


def agent_practice_docs_commands(plugin_root: Path) -> list[AgentPracticeDocsInvocation]:
    """The manifest-pinned invocation first, then a bare ``agent-practice-docs`` on PATH.

    The fallback reuses the manifest env, because the env selects which daemon to talk
    to, not which binary to run.
    """
    commands: list[AgentPracticeDocsInvocation] = []
    env: dict[str, str] = {}
    plugin_invocation = agent_practice_docs_command_from_plugin(plugin_root)
    if plugin_invocation is not None:
        commands.append(plugin_invocation)
        env = plugin_invocation.env
    commands.append(AgentPracticeDocsInvocation([_CLI_COMMAND], env))
    return commands


def run_agent_practice_docs_command(argv: list[str], env: Mapping[str, str]) -> tuple[int, str]:
    child_env = {**os.environ, **env} if env else None
    r = subprocess.run(argv, capture_output=True, text=True, check=False, env=child_env)
    return (r.returncode, r.stdout)


def agent_practice_docs_runner_from_commands(
    commands: Sequence[AgentPracticeDocsInvocation],
    run_command: CommandRunner = run_agent_practice_docs_command,
) -> Runner:
    def run(args: list[str]) -> tuple[int, str]:
        last_result: tuple[int, str] | None = None
        for command in commands:
            try:
                result = run_command([*command.argv, *args], command.env)
            except OSError:
                continue
            last_result = result
            returncode, stdout = result
            if returncode == 0 or stdout:
                return result
        return last_result or (127, "")

    return run


def _uvx_agent_practice_docs() -> Runner:
    return agent_practice_docs_runner_from_commands(agent_practice_docs_commands(_plugin_root()))


def _scratch(repo: Path) -> tuple[Path, Path]:
    d = repo / ".agent-practice-docs"
    return d / "session-baseline.json", d / "session-start-sha"


def _read_start_sha(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_snapshot_scratch(repo: Path, baseline_path: Path, sha_path: Path) -> bool:
    try:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        sha_path.write_text(_git(repo, "rev-parse", "HEAD").strip(), encoding="utf-8")
    except OSError:
        return False
    return True


def _hook_input() -> dict[str, object]:
    raw_input = sys.stdin.read() if not sys.stdin.isatty() else "{}"
    try:
        raw_hook_input: object = json.loads(raw_input or "{}")
    except json.JSONDecodeError:
        return {}
    return _string_keyed_dict(raw_hook_input) or {}


def hook_repository(hook_input: Mapping[str, object]) -> Path | None:
    if os.environ.get("AGENT_PRACTICE_DOCS_HOOK_HOST") != "agy":
        return Path.cwd()
    cwd = hook_input.get("cwd")
    if not isinstance(cwd, str):
        return None
    repo = Path(cwd)
    if not repo.is_dir() or repo.resolve() == _plugin_root():
        return None
    return repo


def main(argv: list[str]) -> int:
    needs_input = "--gate" in argv or os.environ.get("AGENT_PRACTICE_DOCS_HOOK_HOST") == "agy"
    hook_input = _hook_input() if needs_input else {}
    repo = hook_repository(hook_input)
    if repo is None:
        return 0
    baseline_path, sha_path = _scratch(repo)
    run = _uvx_agent_practice_docs()
    if "--snapshot" in argv:
        if not _write_snapshot_scratch(repo, baseline_path, sha_path):
            return 0
        run_snapshot(repo, baseline_path, run)
        return 0
    if "--gate" in argv:
        start_sha = _read_start_sha(sha_path)
        res = run_gate(
            repo, baseline_path, start_sha, bool(hook_input.get("stop_hook_active")), run
        )
        for adv in res.new_advisories:
            print(f"agent-practice-docs: new advisory: {adv}", file=sys.stderr)
        if res.block:
            print(f"agent-practice-docs gate: {res.reason}", file=sys.stderr)
            return 2  # exit 2 => Claude Code blocks the stop, stderr shown to the model
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
