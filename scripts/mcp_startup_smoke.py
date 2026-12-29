from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import tempfile
from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

if not __package__:  # run by path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.smoke_assertions import (
    assert_find_hits,
    assert_status,
    find_docs_tool_args,
    status_backend,
    status_tool_args,
)
from scripts.smoke_manifest import load_mcp_command

if TYPE_CHECKING:
    from scripts.smoke_manifest import McpCommand

_LOG = logging.getLogger(__name__)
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
class SmokeLaunch:
    """The server to start, where to start it and how long to wait."""

    command: McpCommand
    cwd: Path
    repo: Path | None
    startup_timeout_sec: float
    tool_timeout_sec: float
    disable_semantic: bool


@dataclass(frozen=True)
class SmokeExpectation:
    """What the running server has to answer."""

    find_query: str | None
    expected_paths: list[str]
    expected_backend: str | None
    allow_lexical_fallback: bool


def main() -> int:
    args = _parse_args()
    usage_error = _usage_error(args)
    if usage_error is not None:
        print(usage_error, file=sys.stderr)
        return 2
    try:
        _run_smoke(args)
    except TimeoutError:
        print("MCP startup smoke timed out", file=sys.stderr)
        return 1
    except (BaseExceptionGroup, Exception) as exc:
        print(f"MCP startup smoke failed: {_format_exception(exc)}", file=sys.stderr)
        _LOG.error("MCP startup smoke traceback", exc_info=True)
        return 1
    return 0


def _usage_error(args: argparse.Namespace) -> str | None:
    if args.fixture_repo:
        return None
    if args.expect_path and not args.call_find_docs:
        return "--expect-path requires --call-find-docs unless --fixture-repo"
    if args.call_find_docs and args.find_query is None:
        return "--call-find-docs requires --find-query unless --fixture-repo is used"
    if args.find_query is not None and not args.call_find_docs:
        return "--find-query requires --call-find-docs unless --fixture-repo"
    return None


def _expectation(args: argparse.Namespace) -> SmokeExpectation:
    find_query = cast("str | None", args.find_query)
    expected_paths = cast("list[str]", args.expect_path or [])
    if args.fixture_repo:
        find_query = find_query or FIXTURE_QUERY
        expected_paths = expected_paths or [FIXTURE_DOC]
    elif not args.call_find_docs:
        find_query = None
    return SmokeExpectation(
        find_query=find_query,
        expected_paths=expected_paths,
        expected_backend=cast("str | None", args.expect_backend),
        allow_lexical_fallback=bool(args.allow_lexical_fallback),
    )


def _run_smoke(args: argparse.Namespace) -> None:
    command = load_mcp_command(args.manifest)
    override = cast("float | None", args.timeout_sec)
    launch = SmokeLaunch(
        command=command,
        cwd=args.cwd,
        repo=cast("Path | None", args.repo),
        startup_timeout_sec=command.startup_timeout_sec if override is None else override,
        tool_timeout_sec=command.tool_timeout_sec if override is None else override,
        disable_semantic=bool(args.disable_semantic),
    )
    if not args.fixture_repo:
        anyio.run(_smoke, launch, _expectation(args))
        return
    with tempfile.TemporaryDirectory(prefix="agent-practice-docs-smoke-") as tmp:
        fixture = replace(launch, cwd=_create_fixture_repo(Path(tmp)))
        anyio.run(_smoke, fixture, _expectation(args))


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


def merge_env(manifest_env: dict[str, str], disable_semantic: bool) -> dict[str, str]:
    # Precedence (lowest → highest): ambient os.environ, then the manifest `env`
    # block (client-mode daemon-connect vars win over the harness process env),
    # then the explicit --disable-semantic CLI override on top of both.
    env = dict(os.environ)
    env.update(manifest_env)
    if disable_semantic:
        env["AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC"] = "1"
    return env


async def _smoke(launch: SmokeLaunch, expected: SmokeExpectation) -> None:
    env = merge_env(launch.command.env, launch.disable_semantic)
    command_args = list(launch.command.args)
    if launch.repo is not None:
        command_args.extend(["--repo", str(launch.repo)])

    params = StdioServerParameters(
        command=launch.command.command, args=command_args, cwd=str(launch.cwd), env=env
    )
    async with AsyncExitStack() as stack:
        read, write = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read, write))
        with anyio.fail_after(launch.startup_timeout_sec):
            await session.initialize()
            tools_result = await session.list_tools()
            tool_names = {tool.name for tool in tools_result.tools}

        missing = EXPECTED_TOOLS - tool_names
        if missing:
            missing_text = ", ".join(sorted(missing))
            raise RuntimeError(f"missing expected tools: {missing_text}")

        if expected.find_query is not None:
            await _check_search(session, launch, expected)
        if expected.expected_backend is not None and not await _check_backend(
            session, launch, expected.expected_backend, expected.allow_lexical_fallback
        ):
            return

    print("MCP startup smoke passed: " + ", ".join(sorted(tool_names)))


async def _check_search(
    session: ClientSession, launch: SmokeLaunch, expected: SmokeExpectation
) -> None:
    assert expected.find_query is not None
    with anyio.fail_after(launch.tool_timeout_sec):
        find_result = await session.call_tool(
            "agent_practice_docs_search",
            find_docs_tool_args(expected.find_query, 5, launch.repo),
        )
    assert_find_hits(find_result.model_dump(), expected.expected_paths)


async def _check_backend(
    session: ClientSession, launch: SmokeLaunch, expected_backend: str, allow_fallback: bool
) -> bool:
    """Assert the reported backend; False means the hybrid proof was skipped."""
    with anyio.fail_after(launch.tool_timeout_sec):
        status_result = await session.call_tool(
            "agent_practice_docs_status", status_tool_args(launch.repo)
        )
    status_payload = status_result.model_dump()
    backend, embeddings_available = status_backend(status_payload)
    # Client-mode: proving hybrid needs a live shared-GPU daemon. When it is
    # down the server degrades to lexical; skip cleanly (exit 0) rather than
    # hard-failing CI, which has no such daemon. This is why the hybrid proof
    # gates the manual owner-container run, not CI.
    if (
        expected_backend == "hybrid"
        and allow_fallback
        and not (backend == "hybrid" and embeddings_available)
    ):
        print(
            "MCP startup smoke skipped: expected hybrid but no daemon reachable "
            f"(backend={backend!r}, embeddings_available={embeddings_available})"
        )
        return False
    assert_status(status_payload, expected_backend)
    return True


def _create_fixture_repo(root: Path) -> Path:
    docs = root / "docs"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text(f"# Boundary Smoke\n\n{FIXTURE_QUERY}\n", encoding="utf-8")
    (root / "agent-practice-docs.toml").write_text(
        'roots = ["docs"]\nmode = "filesystem"\n', encoding="utf-8"
    )
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    return root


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
