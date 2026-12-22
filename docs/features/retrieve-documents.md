---
Kind: feature
Status: active
Last verified: 2026-12-15
Actors: [human, llm]
Surfaces: [cli]
---

# Find a document, read a section and follow its links

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-15
- **Read when:** You need to find an indexed document and inspect a single section or link.

## Sub-features

- `feat.find-path` (human, llm / cli) returns a matching document path.
- `feat.read-section` (human, llm / cli) reads the named section at that path.
- `feat.trace-link` (human, llm / cli) identifies the document linking to it.

## How to get to it

Use the indexed repository from [Scaffold and index](scaffold-and-index.md). Run these commands from its root.

## Driving it

1. Run `agent-practice-docs search lantern --kind feature --view compact --json`. In `results`, find the path `docs/features/lantern.md` and status `draft`.
2. Pass that path to `agent-practice-docs show docs/features/lantern.md --section 'Driving it' --json`. Expect `body_mode` to be `section` and the body to start at the Driving it heading.
3. Run `agent-practice-docs neighbors docs/features/lantern.md`. Expect `referred_by: docs/features/lantern.md -> README.md`. Read that line from Lantern’s perspective. README.md contains the link to Lantern.

## Gotchas

Pass the repository-relative path from search to show and neighbors. Compact results omit body text. Search scores can vary as other documents enter the index. Neighbors returns
up to 50 edges by default. Pass `--limit 0` or `--all` if you need every edge.
