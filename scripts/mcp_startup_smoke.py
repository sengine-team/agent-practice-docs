from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import cast

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

EXPECTED_TOOLS = {
    "find_docs",
    "doc_neighbors",
    "get_doc",
    "list_issues_tool",
    "reindex",
    "status",
}
FIXTURE_QUERY = "unique boundary smoke token"
FIXTURE_DOC = "docs/a.md"


def main() -> int:
    args = _parse_args()
    try:
        command, command_args, manifest_timeout = _load_mcp_command(args.manifest)
        timeout_sec = args.timeout_sec if args.timeout_sec is not None else manifest_timeout
        if args.fixture_repo:
            with tempfile.TemporaryDirectory(prefix="docgraph-mcp-smoke-") as tmp:
                cwd = _create_fixture_repo(Path(tmp))
                anyio.run(_smoke, command, command_args, cwd, timeout_sec, True)
        else:
            anyio.run(_smoke, command, command_args, args.cwd, timeout_sec, args.call_find_docs)
    except TimeoutError:
        print("MCP startup smoke timed out", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"MCP startup smoke failed: {exc}", file=sys.stderr)
        return 1
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Smoke-test a generated docgraph MCP command.")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("dist/codex-local/plugins/docgraph/.codex-plugin/plugin.json"),
        help="Generated plugin manifest containing the MCP command.",
    )
    parser.add_argument(
        "--cwd",
        type=Path,
        default=Path("."),
        help="Working directory to launch the MCP server from.",
    )
    parser.add_argument(
        "--timeout-sec",
        type=float,
        default=None,
        help="Startup timeout for initialize/list-tools/tool call; defaults to manifest value.",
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
    return parser.parse_args()


def _load_mcp_command(manifest_path: Path) -> tuple[str, list[str], float]:
    raw_data: object = json.loads(manifest_path.read_text(encoding="utf-8"))
    data = _json_object(raw_data, str(manifest_path))
    mcp_servers = _json_object(data.get("mcpServers"), f"{manifest_path} mcpServers")
    server = _json_object(mcp_servers.get("docgraph"), f"{manifest_path} docgraph server")
    command = server.get("command")
    if not isinstance(command, str):
        raise TypeError(f"{manifest_path} docgraph command must be a string")
    raw_args = server.get("args")
    if not isinstance(raw_args, list):
        raise TypeError(f"{manifest_path} docgraph args must be a string list")
    raw_arg_items = cast(list[object], raw_args)
    if not all(isinstance(item, str) for item in raw_arg_items):
        raise TypeError(f"{manifest_path} docgraph args must be a string list")
    timeout = server.get("startup_timeout_sec")
    if not isinstance(timeout, int | float):
        raise TypeError(f"{manifest_path} docgraph startup_timeout_sec must be numeric")
    return command, cast(list[str], raw_arg_items), float(timeout)


async def _smoke(
    command: str,
    command_args: list[str],
    cwd: Path,
    timeout_sec: float,
    call_find_docs: bool,
) -> None:
    env = {**os.environ, "DOCGRAPH_DISABLE_SEMANTIC": "1"}
    params = StdioServerParameters(command=command, args=command_args, cwd=str(cwd), env=env)
    with anyio.fail_after(timeout_sec):
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_result = await session.list_tools()
                tool_names = {tool.name for tool in tools_result.tools}
                if call_find_docs:
                    find_result = await session.call_tool(
                        "find_docs", {"query": FIXTURE_QUERY, "limit": 5}
                    )
                    _assert_fixture_hit(find_result.model_dump())

    missing = EXPECTED_TOOLS - tool_names
    if missing:
        missing_text = ", ".join(sorted(missing))
        raise RuntimeError(f"missing expected tools: {missing_text}")
    print("MCP startup smoke passed: " + ", ".join(sorted(tool_names)))


def _create_fixture_repo(root: Path) -> Path:
    docs = root / "docs"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text(f"# Boundary Smoke\n\n{FIXTURE_QUERY}\n", encoding="utf-8")
    (root / "docgraph.toml").write_text('roots = ["docs"]\nmode = "filesystem"\n', encoding="utf-8")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    return root


def _assert_fixture_hit(result: dict[str, object]) -> None:
    structured = _json_object(result.get("structuredContent"), "call_tool structuredContent")
    hits = structured.get("result")
    if not isinstance(hits, list):
        raise TypeError("find_docs structured result must be a list")
    hit_items = cast(list[object], hits)
    paths = {
        item.get("path") for item in (_json_object(item, "find_docs hit") for item in hit_items)
    }
    if FIXTURE_DOC not in paths:
        raise RuntimeError(f"find_docs did not return fixture doc {FIXTURE_DOC}; got {paths}")


def _json_object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError(f"{label} must be a JSON object")
    return cast(dict[str, object], value)


if __name__ == "__main__":
    sys.exit(main())
