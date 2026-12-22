---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [llm]
Surfaces: [mcp]
---

# Repeat a search in one MCP session

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** You need to check whether a running MCP server can answer a second request.

## Sub-features

- `feat.repeat-search` (llm / mcp) returns the same matching path on two requests over one connection.

## How to get to it

Start in the indexed fixture from [Scaffold and index](scaffold-and-index.md). The [verification skill](../../.agents/skills/verify-app/SKILL.md) starts the checkout server over stdio and initializes the client.

## Driving it

1. Run the client in the verification skill. Its first call to `agent_practice_docs_search` uses query `lantern`, kind filter `["feature"]` and view `compact`.
2. Check the first response for `docs/features/lantern.md` in the results. The client prints the attempt number and matching paths.
3. Check the second line for attempt 2 and the same path. Both calls must succeed before the client exits.

## Gotchas

Keep the connection open between calls. Starting two clients tests two startups. Use the structured response to check each path, since a successful connection alone only proves the server started.
