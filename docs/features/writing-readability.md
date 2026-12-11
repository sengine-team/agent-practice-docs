---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [human, llm]
Surfaces: [cli, mcp, skill]
---

# Check readability and edit within frozen regions

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** You need to fetch the writing standard, flag readability issues or run a freeze-checked editing session.

## Sub-features

- `feat.writing-standard` (human, llm / cli, mcp) emits the bundled writing standard document.
- `feat.writing-check` (human, llm / cli, mcp) scans a Markdown file for readability findings, references and protected spans.
- `feat.writing-session` (human, llm / cli, skill) prepares a scratch editing session and verifies that frozen regions stay intact before applying.

## How to get to it

Run `agent-practice-docs writing ...` from the indexed scratch repository in [Scaffold and index](scaffold-and-index.md), call `agent_practice_docs_writing_standard` and `agent_practice_docs_writing_check` over MCP, or follow the `write-readably` and `edit-for-readability` skills.

## Driving it

1. Run `agent-practice-docs writing standard`. Expect exit 0 and `# Communication Standard` on stdout.
2. Run `agent-practice-docs writing check README.md --format json`. Expect exit 0 and a JSON report containing `file`, `findings` and `protected`.
3. Run `agent-practice-docs writing prepare README.md --session "$proof/edit-session" --json`. Expect exit 0 with `candidate` and `session_sha256` fields.
4. Append a prose sentence to the `candidate` file, then run `agent-practice-docs writing verify-edit "$proof/edit-session" --session-sha256 <session_sha256> --apply --json`. Expect exit 0 with `"status": "pass"`, `"applied": true` and the new prose written to `README.md`.
5. Run `agent-practice-docs writing frozen-regions README.md --json`. Expect exit 0 with `file`, `regions` and `repo`. Restore `README.md` with `git restore README.md`.

## Gotchas

`writing check` findings are advisory and exit 0; exit 2 means unreadable input or invalid options. `writing prepare` requires a new, empty session folder. `writing verify-edit` defaults to dry-run (`applied: false`) unless `--apply` is passed, and documents containing raw `<...>` template placeholders return `status: "indeterminate"` for manual review.
