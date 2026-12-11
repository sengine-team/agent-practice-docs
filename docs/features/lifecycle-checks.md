---
Kind: feature
Status: active
Last verified: 2026-12-11
Actors: [human, llm]
Surfaces: [cli, skill, hook]
---

# Preview cleanup and check a broken link

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-11
- **Read when:** You need to verify how a documentation change affects cleanup and completion.

## Sub-features

- `feat.preview-cleanup` (llm / skill, cli) previews the doc-cleanup skill’s mechanical changes.
- `feat.strict-links` (human, llm / cli) reports a new dangling reference.
- `feat.stop-gate` (llm / hook) compares the edit with the session snapshot.

## How to get to it

Use the committed fixture from [Scaffold and index](scaffold-and-index.md) and the hook copy from the [verification skill](../../.agents/skills/verify-app/SKILL.md).

## Driving it

1. Follow the [doc-cleanup skill](../../skills/doc-cleanup/SKILL.md) to preview cleanup with `agent-practice-docs cleanup --dry-run --json`. Check for `applied: false` and the proposed operations list.
2. Run `agent-practice-docs check --strict --summary`. Expect exit 0. Run `python "$proof/hooks/completion_gate.py" --snapshot`. Check that `.agent-practice-docs/session-baseline.json` exists.
3. Append a broken link in the fixture with `echo '[Missing](docs/missing.md)' >>README.md`. Run `agent-practice-docs reindex` and repeat the strict check. Expect exit 1 and `dangling=1`.
4. Run `echo '{}' | python "$proof/hooks/completion_gate.py" --gate`. Expect exit 2 and a new dangling reference on stderr.
5. Run `git restore README.md` in the fixture, reindex and repeat the strict check. Expect exit 0.

## Gotchas

The draft fixture can produce a feature-map advisory on a successful strict check. SessionStart records the baseline before the edit. Stop uses it to identify newly introduced dangling references.
