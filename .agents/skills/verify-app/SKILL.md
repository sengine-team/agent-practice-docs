---
name: verify-app
description: Verify Agent Practice Docs through its CLI, stdio MCP server and lifecycle hook in a disposable Git repository.
kind: process
status: active
last_verified: 2026-12-11
---

# Verify Agent Practice Docs

## Launch

Start a Bash shell at the checkout root. Keep it open through cleanup. The fixture uses lexical search and needs no model or listening port.

```bash
source_root=$(pwd -P)
uv sync --locked
export PATH="$source_root/.venv/bin:$PATH"
export AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1
proof=$(mktemp -d)
mkdir "$proof/repo" "$proof/hooks"
cp scripts/completion_gate.py "$proof/hooks/"
cd "$proof/repo"
git init -q
```

The copy of the hook uses the checkout CLI on PATH. This exercises the hook command without loading a host plugin manifest.

## Doctor

Check for Git and uv before launch. After launch, verify the installed package version and feature support in the empty fixture.

```bash
command -v git uv agent-practice-docs
python -c 'from importlib.metadata import version; print(version("agent-practice-docs"))'
agent-practice-docs new feature doctor --dry-run
```

The preview must contain a feature document with a Driving it heading.

## Drive

Follow the [feature index](../../../docs/features/README.md) in table order. Use the same scratch repository for each row. After scaffolding and indexing, the CLI and MCP drivers can retrieve the same Lantern document. Run the lifecycle checks last so the deliberately broken link only affects that walkthrough.

For `feat.repeat-search`, use this client from the fixture. It checks each response before sending the next request over the same stdio connection.

```bash
python - <<'PY'
import asyncio
import os
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    server = StdioServerParameters(
        command="agent-practice-docs", args=["mcp"], env=dict(os.environ)
    )
    async with stdio_client(server) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            for attempt in (1, 2):
                reply = await session.call_tool(
                    "agent_practice_docs_search",
                    {"query": "lantern", "kinds": ["feature"], "view": "compact"},
                )
                assert not reply.isError, reply.content
                result = reply.structuredContent["result"]
                paths = [row["path"] for row in result["results"]]
                assert "docs/features/lantern.md" in paths, paths
                print(attempt, paths)

asyncio.run(main())
PY
```

## Evidence

Save one line per command in `$proof/results.txt` using the format below. Capture the exit status immediately after each command.

```text
feature ID | command | exit status | observation | verdict
```

Mark Pass when the observation matches the walkthrough, Fail when it differs, or Unrun with the reason when a prerequisite is missing.

## Cleanup

The MCP client closes the server when it exits. After recording the results, remove the disposable repository and hook copy. Keep the summary for the run report.

```bash
cd "$source_root"
rm -rf -- "${proof:?}/repo" "$proof/hooks"
cat "$proof/results.txt"
```

## Helpers

The checkout supplies the hook driver in `scripts/completion_gate.py`. The Python MCP client comes from the locked project environment.

## Feature-to-Source Map

Paths beginning with `interfaces/`, `index/`, `retrieval/` or `workflows/` are relative to `src/agent_practice_docs/`.

| Walkthrough | Source paths |
| --- | --- |
| [Scaffold and index](../../../docs/features/scaffold-and-index.md) | `interfaces/cli/documents.py`, `workflows/documents/scaffold_doc.py`, `interfaces/cli/index_commands.py`, `index/indexer.py` |
| [Retrieve documents](../../../docs/features/retrieve-documents.md) | `interfaces/cli/documents.py`, `retrieval/search.py`, `index/graph.py` |
| [Repeat MCP search](../../../docs/features/repeat-mcp-search.md) | `interfaces/mcp/document_tools.py`, `interfaces/mcp/state.py`, `retrieval/search.py` |
| [Lifecycle checks](../../../docs/features/lifecycle-checks.md) | `skills/doc-cleanup/SKILL.md`, `workflows/maintenance/cleanup.py`, `workflows/documents/checks.py`, `hooks/hooks.json`, `scripts/completion_gate.py` |
