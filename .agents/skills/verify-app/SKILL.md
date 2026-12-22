---
name: verify-app
description: Verify Agent Practice Docs through its CLI, stdio MCP server, lifecycle hook and unified four-host installer in a disposable Git repository.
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
proof=$(mktemp -d /var/tmp/apd-verify.XXXXXX)
mem_proof=$(mktemp -d "${XDG_RUNTIME_DIR:-$HOME/.cache}/apd-mem.XXXXXX")
chmod 700 "$mem_proof"
mkdir "$proof/repo" "$proof/hooks"
cp scripts/completion_gate.py "$proof/hooks/"
cd "$proof/repo"
git init -q
```

Using `/var/tmp/apd-verify.XXXXXX` keeps Unix socket paths short. Putting `$mem_proof` under `$XDG_RUNTIME_DIR` or `$HOME/.cache` avoids world-writable ancestors rejected by private memory configuration checks. The copy of the hook uses the checkout CLI on PATH. This exercises the hook command without loading a host plugin manifest.

## Doctor

Check for Git, Bash, just and uv before launch. After launch, verify the installed package version, feature scaffolding and installer help in the empty fixture.

```bash
command -v git bash just uv agent-practice-docs
python -c 'from importlib.metadata import version; print(version("agent-practice-docs"))'
agent-practice-docs new feature doctor --dry-run
sh "$source_root/install.sh" --help
```

The preview must contain a feature document with a `Driving it` heading, and `install.sh --help` must list `claude`, `codex`, `grok` and `agy`.

## Drive

Follow the [feature index](../../../docs/features/README.md) in table order. Use the same scratch repository for the repo walkthroughs, isolate memory and semantic socket paths under `$proof/`, and run `./install.sh` dry-runs from `$source_root` with `AGENT_PRACTICE_DOCS_DIST_DIR="$proof/dist"`. Run `lifecycle-checks` last so the deliberately broken link only affects that walkthrough.

For `feat.repeat-search`, use this client from `$proof/repo`. It checks each response before sending the next request over the same stdio connection.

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

Mark `Pass` when the observation matches the walkthrough, `Fail` when it differs, or `Unrun` with the reason when a prerequisite is missing or destructive/external side effects apply.

## Cleanup

The MCP client closes the server when it exits. After recording the results, remove the disposable scratch directories. Keep the summary for the run report.

```bash
cd "$source_root"
cat "$proof/results.txt"
rm -rf -- "${proof:?}" "${mem_proof:?}"
```

## Helpers

The checkout supplies the hook driver in `scripts/completion_gate.py` and the installer in `install.sh`. The Python MCP client comes from the locked project environment.

## Feature-to-Source Map

Paths beginning with `interfaces/`, `index/`, `memory/`, `retrieval/`, `semantic/`, `workflows/` or `writing/` are relative to `src/agent_practice_docs/`.

| Walkthrough | Source paths |
| --- | --- |
| [Scaffold and index](../../../docs/features/scaffold-and-index.md) | `interfaces/cli/documents.py`, `workflows/documents/scaffold_doc.py`, `interfaces/cli/index_commands.py`, `index/indexer.py` |
| [Retrieve documents](../../../docs/features/retrieve-documents.md) | `interfaces/cli/documents.py`, `retrieval/search.py`, `index/graph.py` |
| [Repeat MCP search](../../../docs/features/repeat-mcp-search.md) | `interfaces/mcp/document_tools.py`, `interfaces/mcp/state.py`, `retrieval/search.py` |
| [Writing readability](../../../docs/features/writing-readability.md) | `interfaces/cli/writing_commands.py`, `interfaces/mcp/writing_tools.py`, `writing/standard.py`, `writing/scan/rules.py`, `writing/check/`, `writing/edit/` |
| [Session handoffs](../../../docs/features/session-handoffs.md) | `interfaces/cli/workflow_commands.py`, `interfaces/mcp/handoff_tools.py`, `workflows/documents/handoff.py`, `skills/create-handoff/SKILL.md`, `skills/pickup-handoff/SKILL.md` |
| [Scoped memory](../../../docs/features/scoped-memory.md) | `interfaces/cli/memory_commands.py`, `interfaces/mcp/memory_tools.py`, `memory/`, `workflows/promotion/` |
| [Semantic daemon and config](../../../docs/features/semantic-daemon-and-config.md) | `interfaces/cli/semantic_commands.py`, `interfaces/mcp/daemon_tools.py`, `semantic/settings.py`, `semantic/daemon_client/` |
| [Install host plugins](../../../docs/features/install-host-plugins.md) | `install.sh`, `scripts/build_plugin.py`, `scripts/plugin_registration.py`, `scripts/install-writing-docs.sh`, `scripts/writing-docs-host.sh`, `justfile` |
| [Lifecycle checks](../../../docs/features/lifecycle-checks.md) | `skills/doc-cleanup/SKILL.md`, `workflows/maintenance/cleanup.py`, `workflows/documents/checks.py`, `hooks/hooks.json`, `scripts/completion_gate.py` |
