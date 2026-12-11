---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [human, llm]
Surfaces: [cli, mcp, skill]
---

# Create, inspect and retire session handoffs

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** You need to name a session handoff, inspect active handoffs or retire a completed handoff chain.

## Sub-features

- `feat.handoff-name` (human, llm / cli, mcp, skill) generates a timestamped handoff filename from a short slug.
- `feat.handoff-active` (human, llm / cli, mcp, skill) lists live handoffs, selects the active handoff and scans it for redaction issues.
- `feat.handoff-retire` (human, llm / cli, mcp) archives a superseded handoff and records its successor.

## How to get to it

Run `agent-practice-docs handoff ...` from the committed scratch repository in [Scaffold and index](scaffold-and-index.md), invoke the `agent_practice_docs_handoff_*` MCP tools, or follow the `create-handoff` and `pickup-handoff` skills.

## Driving it

1. Run `h1="docs/handoff/$(agent-practice-docs handoff name checkpoint-a)"`. Expect exit 0 and a filename matching `YYYY-MM-DD-HHMMSS-checkpoint-a.md`.
2. Create `docs/handoff/` and write a minimal active handoff file at `$h1`, then run `agent-practice-docs handoff list --json` and `agent-practice-docs handoff active --json`. Expect exit 0 and `$h1` in both outputs (`selected` in `active`).
3. Run `agent-practice-docs handoff scan "$h1"`. Expect exit 0 with empty stdout when no secret or redaction match is present.
4. Generate a second path with `h2="docs/handoff/$(agent-practice-docs handoff name checkpoint-b)"`, write it as the successor, and run `agent-practice-docs handoff retire "$h1" "$h2"`. Expect exit 0 and the archived copy under `docs/_archive/handoff/`. Remove `docs/handoff` and `docs/_archive` before continuing.

## Gotchas

`handoff name` prints only the basename; place the file under `docs/handoff/`. Live handoff directories are excluded from the main documentation graph by default so session notes never trigger orphan errors.
