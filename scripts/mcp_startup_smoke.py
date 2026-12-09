from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

EXPECTED_TOOLS = {
    "agent_practice_docs_search",
    "agent_practice_docs_neighbors",
    "agent_practice_docs_show",
    "agent_practice_docs_check",
    "agent_practice_docs_reindex",
    "agent_practice_docs_status",
}
FIXTURE_QUERY = "unique boundary smoke token"
FIXTURE_DOC = "docs/a.md"


@dataclass(frozen=True)
class McpCommand:
    command: str
    args: list[str]
    startup_timeout_sec: float
    tool_timeout_sec: float
    env: dict[str, str] = field(default_factory=dict)


def main() -> int:
    args = _parse_args()
    fixture_repo = bool(args.fixture_repo)
    call_find_docs = bool(args.call_find_docs)
    disable_semantic = bool(args.disable_semantic)
    repo = cast("Path | None", args.repo)
    find_query = cast("str | None", args.find_query)
    expected_paths = cast("list[str]", args.expect_path or [])
    expected_backend = cast("str | None", args.expect_backend)
    allow_lexical_fallback = bool(args.allow_lexical_fallback)

    if fixture_repo:
        find_query = find_query or FIXTURE_QUERY
        expected_paths = expected_paths or [FIXTURE_DOC]
    elif expected_paths and not call_find_docs:
        print("--expect-path requires --call-find-docs unless --fixture-repo", file=sys.stderr)
        return 2
    elif call_find_docs and find_query is None:
        print(
            "--call-find-docs requires --find-query unless --fixture-repo is used", file=sys.stderr
        )
        return 2
    elif find_query is not None and not call_find_docs:
        print("--find-query requires --call-find-docs unless --fixture-repo", file=sys.stderr)
        return 2

    try:
        mcp_command = load_mcp_command(args.manifest)
        startup_timeout_sec = (
            args.timeout_sec if args.timeout_sec is not None else mcp_command.startup_timeout_sec
        )
        tool_timeout_sec = (
            args.timeout_sec if args.timeout_sec is not None else mcp_command.tool_timeout_sec
        )
        if fixture_repo:
            with tempfile.TemporaryDirectory(prefix="agent-practice-docs-smoke-") as tmp:
                cwd = _create_fixture_repo(Path(tmp))
                anyio.run(
                    _smoke,
                    mcp_command.command,
                    mcp_command.args,
                    mcp_command.env,
                    cwd,
                    repo,
                    startup_timeout_sec,
                    tool_timeout_sec,
                    find_query,
                    expected_paths,
                    expected_backend,
                    allow_lexical_fallback,
                    disable_semantic,
                )
        else:
            anyio.run(
                _smoke,
                mcp_command.command,
                mcp_command.args,
                mcp_command.env,
                args.cwd,
                repo,
                startup_timeout_sec,
                tool_timeout_sec,
                find_query if call_find_docs else None,
                expected_paths,
                expected_backend,
                allow_lexical_fallback,
                disable_semantic,
            )
    except TimeoutError:
        print("MCP startup smoke timed out", file=sys.stderr)
        return 1
    except BaseExceptionGroup as exc:
        print(f"MCP startup smoke failed: {_format_exception(exc)}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"MCP startup smoke failed: {_format_exception(exc)}", file=sys.stderr)
        return 1
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Smoke-test a generated agent-practice-docs MCP command."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("dist/codex-local/plugins/agent-practice-docs/.codex-plugin/plugin.json"),
        help="Generated plugin manifest containing the MCP command.",
    )
    parser.add_argument(
        "--cwd",
        type=Path,
        default=Path(),
        help="Working directory to launch the MCP server from.",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="Repository path passed to the MCP command.",
    )
    parser.add_argument(
        "--timeout-sec",
        type=float,
        default=None,
        help="Override both startup and tool-call timeouts; defaults to manifest values.",
    )
    parser.add_argument(
        "--fixture-repo",
        action="store_true",
        help="Create a temporary repo and assert find_docs returns the fixture doc.",
    )
    parser.add_argument(
        "--call-find-docs",
        action="store_true",
        help="Call find_docs in the provided --cwd instead of only listing tools.",
    )
    parser.add_argument(
        "--find-query",
        default=None,
        help="Query to pass to find_docs. Required with --call-find-docs outside --fixture-repo.",
    )
    parser.add_argument(
        "--expect-path",
        action="append",
        default=[],
        help="Path that must be present in find_docs results. May be repeated.",
    )
    parser.add_argument(
        "--disable-semantic",
        action="store_true",
        help="Set AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1 for deterministic lexical-only smoke tests.",
    )
    parser.add_argument(
        "--expect-backend",
        choices=("lexical", "hybrid"),
        default=None,
        help="Call status and require the reported backend. 'hybrid' also requires embeddings.",
    )
    parser.add_argument(
        "--allow-lexical-fallback",
        action="store_true",
        help=(
            "Client-mode: when --expect-backend hybrid but no daemon is reachable "
            "(server reports lexical), skip cleanly (exit 0) instead of failing. "
            "Use for the owner-container run where the shared GPU daemon may be down."
        ),
    )
    return parser.parse_args()


def load_mcp_command(manifest_path: Path) -> McpCommand:
    raw_data: object = json.loads(manifest_path.read_text(encoding="utf-8"))
    data = _json_object(raw_data, str(manifest_path))
    mcp_servers = _json_object(data.get("mcpServers"), f"{manifest_path} mcpServers")
    server = _json_object(
        mcp_servers.get("agent-practice-docs"), f"{manifest_path} agent-practice-docs server"
    )
    command = server.get("command")
    if not isinstance(command, str):
        raise TypeError(f"{manifest_path} agent-practice-docs command must be a string")
    raw_args = server.get("args")
    if not isinstance(raw_args, list):
        raise TypeError(f"{manifest_path} agent-practice-docs args must be a string list")
    raw_arg_items = cast("list[object]", raw_args)
    if not all(isinstance(item, str) for item in raw_arg_items):
        raise TypeError(f"{manifest_path} agent-practice-docs args must be a string list")
    startup_timeout = server.get("startup_timeout_sec")
    if not isinstance(startup_timeout, int | float):
        raise TypeError(f"{manifest_path} agent-practice-docs startup_timeout_sec must be numeric")
    tool_timeout = server.get("tool_timeout_sec")
    if not isinstance(tool_timeout, int | float):
        raise TypeError(f"{manifest_path} agent-practice-docs tool_timeout_sec must be numeric")
    env = _load_env(server.get("env", {}), manifest_path)
    return McpCommand(
        command=command,
        args=cast("list[str]", raw_arg_items),
        startup_timeout_sec=float(startup_timeout),
        tool_timeout_sec=float(tool_timeout),
        env=env,
    )


def _load_env(raw_env: object, manifest_path: Path) -> dict[str, str]:
    # Absent `env` block preserves the prior behavior of launching with no manifest env.
    if not raw_env:
        return {}
    if not isinstance(raw_env, dict):
        raise TypeError(f"{manifest_path} agent-practice-docs env must be a JSON object")
    raw_items = cast("dict[object, object]", raw_env)
    env: dict[str, str] = {}
    for key, value in raw_items.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError(f"{manifest_path} agent-practice-docs env must be a string→string map")
        env[key] = value
    return env


def find_docs_tool_args(query: str, limit: int, repo: Path | None) -> dict[str, object]:
    args: dict[str, object] = {"query": query, "limit": limit}
    if repo is not None:
        args["repo"] = str(repo)
    return args


def status_tool_args(repo: Path | None) -> dict[str, object]:
    if repo is None:
        return {}
    return {"repo": str(repo)}


def merge_env(manifest_env: dict[str, str], disable_semantic: bool) -> dict[str, str]:
    # Precedence (lowest → highest): ambient os.environ, then the manifest `env`
    # block (client-mode daemon-connect vars win over the harness process env),
    # then the explicit --disable-semantic CLI override on top of both.
    env = dict(os.environ)
    env.update(manifest_env)
    if disable_semantic:
        env["AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC"] = "1"
    return env


def status_backend(result: dict[str, object]) -> tuple[str | None, bool]:
    structured = _json_object(result.get("structuredContent"), "status structuredContent")
    status = _json_object(structured.get("result"), "status result")
    backend = status.get("backend")
    embeddings_available = status.get("embeddings_available") is True
    return (backend if isinstance(backend, str) else None, embeddings_available)


async def _smoke(
    command: str,
    command_args: list[str],
    manifest_env: dict[str, str],
    cwd: Path,
    repo: Path | None,
    startup_timeout_sec: float,
    tool_timeout_sec: float,
    find_query: str | None,
    expected_paths: list[str],
    expected_backend: str | None,
    allow_lexical_fallback: bool,
    disable_semantic: bool,
) -> None:
    env = merge_env(manifest_env, disable_semantic)
    command_args = list(command_args)
    if repo is not None:
        command_args.extend(["--repo", str(repo)])

    params = StdioServerParameters(command=command, args=command_args, cwd=str(cwd), env=env)
    async with AsyncExitStack() as stack:
        read, write = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read, write))
        with anyio.fail_after(startup_timeout_sec):
            await session.initialize()
            tools_result = await session.list_tools()
            tool_names = {tool.name for tool in tools_result.tools}

        missing = EXPECTED_TOOLS - tool_names
        if missing:
            missing_text = ", ".join(sorted(missing))
            raise RuntimeError(f"missing expected tools: {missing_text}")

        if find_query is not None:
            with anyio.fail_after(tool_timeout_sec):
                find_result = await session.call_tool(
                    "agent_practice_docs_search", find_docs_tool_args(find_query, 5, repo)
                )
            assert_find_hits(find_result.model_dump(), expected_paths)

        if expected_backend is not None:
            with anyio.fail_after(tool_timeout_sec):
                status_result = await session.call_tool(
                    "agent_practice_docs_status", status_tool_args(repo)
                )
            status_payload = status_result.model_dump()
            backend, embeddings_available = status_backend(status_payload)
            # Client-mode: proving hybrid needs a live shared-GPU daemon. When it is
            # down the server degrades to lexical; skip cleanly (exit 0) rather than
            # hard-failing CI, which has no such daemon. This is why the hybrid proof
            # gates the manual owner-container run, not CI.
            if (
                expected_backend == "hybrid"
                and allow_lexical_fallback
                and not (backend == "hybrid" and embeddings_available)
            ):
                print(
                    "MCP startup smoke skipped: expected hybrid but no daemon reachable "
                    f"(backend={backend!r}, embeddings_available={embeddings_available})"
                )
                return
            assert_status(status_payload, expected_backend)

    print("MCP startup smoke passed: " + ", ".join(sorted(tool_names)))


def _create_fixture_repo(root: Path) -> Path:
    docs = root / "docs"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text(f"# Boundary Smoke\n\n{FIXTURE_QUERY}\n", encoding="utf-8")
    (root / "agent-practice-docs.toml").write_text(
        'roots = ["docs"]\nmode = "filesystem"\n', encoding="utf-8"
    )
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    return root


def assert_find_hits(result: dict[str, object], expected_paths: list[str]) -> None:
    structured = _json_object(result.get("structuredContent"), "call_tool structuredContent")
    envelope = _json_object(structured.get("result"), "find_docs structured result")
    _assert_retrieval(envelope.get("retrieval"))
    hits = envelope.get("results")
    if not isinstance(hits, list):
        raise TypeError("find_docs envelope must carry a 'results' list")
    if not expected_paths:
        return
    hit_items = cast("list[object]", hits)
    paths = {
        item.get("path") for item in (_json_object(item, "find_docs hit") for item in hit_items)
    }
    missing = set(expected_paths) - paths
    if missing:
        raise RuntimeError(
            f"find_docs did not return expected paths {sorted(missing)}; got {paths}"
        )


def _assert_retrieval(value: object) -> None:
    retrieval = _json_object(value, "find_docs retrieval")
    backend = retrieval.get("backend")
    if backend not in {"hybrid", "lexical"}:
        raise TypeError("find_docs retrieval must carry a backend of 'hybrid' or 'lexical'")
    degraded = retrieval.get("degraded")
    if not isinstance(degraded, bool):
        raise TypeError("find_docs retrieval must carry a boolean 'degraded'")
    has_reason = "degraded_reason" in retrieval
    reason = retrieval.get("degraded_reason")
    if degraded:
        if not isinstance(reason, str) or not reason.strip():
            raise RuntimeError(
                "degraded find_docs retrieval must carry a concrete 'degraded_reason'"
            )
    elif has_reason:
        raise RuntimeError("healthy find_docs retrieval must omit 'degraded_reason'")


def assert_status(result: dict[str, object], expected_backend: str) -> None:
    structured = _json_object(result.get("structuredContent"), "status structuredContent")
    status = _json_object(structured.get("result"), "status result")
    backend = status.get("backend")
    if backend != expected_backend:
        raise RuntimeError(f"expected backend {expected_backend!r}; got {backend!r}")
    if expected_backend == "hybrid" and status.get("embeddings_available") is not True:
        raise RuntimeError("expected hybrid backend with embeddings_available=true")


def _json_object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError(f"{label} must be a JSON object")
    return cast("dict[str, object]", value)


def _format_exception(exc: BaseException) -> str:
    messages: list[str] = []

    def collect(current: BaseException) -> None:
        text = str(current)
        if text:
            label = current.__class__.__name__
            messages.append(text if current is exc else f"{label}: {text}")
        if isinstance(current, BaseExceptionGroup):
            for child in cast("tuple[BaseException, ...]", current.exceptions):
                collect(child)

    collect(exc)
    deduped = list(dict.fromkeys(messages))
    return "; ".join(deduped) if deduped else exc.__class__.__name__


if __name__ == "__main__":
    sys.exit(main())
