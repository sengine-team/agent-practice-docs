---
Status: retired
Owner: agent-practice-docs
Created: 2026-08-27
Last verified: 2026-12-18
Kind: issue
Level: I1
---

# `writing standard --scope doc` returns a different shape on the CLI than over MCP, and `active_region_kinds` is a list on one and a dict on the other

Current CLI and MCP source call the same `doc_standard_payload` for document scope. See the [writing reference](../architecture/writing-standard.md) for the current contract. The deployed-version statements below are historical.

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-12-18
- **Resolution:** Resolved
- **Severity:** Medium — a consumer written against one surface breaks on the other, and MCP/CLI parity is this repo's stated release contract
- **Affected version:** `agentic-docs-mcp 0.9.6`, `src/agent_practice_docs/cli.py` and `src/agent_practice_docs/server.py`
- **Audience:** investigation
- **Read when:** a consumer reading the writing standard works over one surface and fails over the other, or you are changing either `writing standard` implementation.
- **Search terms:** writing standard, scope doc, freeze_contract, active_region_kinds, addendum, MCP CLI parity, shape divergence, writing frozen-regions
- **Relates to:** [MCP / CLI parity](../architecture/mcp-cli-parity.md); [writing standard](../architecture/writing-standard.md)

## Summary

The CLI and the MCP tool return different JSON for the same request. Ask either
for the writing standard at `doc` scope and you get different key names,
different value types, and the addendum in a different place. One key name,
`active_region_kinds`, carries a list on the CLI and a dict over MCP.

This repo treats MCP/CLI parity as a tested release contract, and the writing
surfaces were never brought under it. Found on 2026-08-27 while writing the
architecture doc for the subsystem.

## Impact

- **A consumer written against one surface breaks on the other.** The intended
  arrangement is that an outside tool queries agent-practice-docs at runtime when it is
  present. Which surface it reaches through decides what it must parse.
- **The same key name means two different types.** `active_region_kinds` is
  `dict[str, bool]` from `agent_practice_docs_writing_standard` at `doc` scope, and
  `list[str]` from `agent-practice-docs writing frozen-regions` with no file argument. Code
  that indexes it correctly for one is wrong for the other.
- Not silent in the crashing sense: a consumer hits a `TypeError` or a missing
  key rather than reading a wrong value. But nothing warns at build time.

## Environment / versions

```
agentic-docs-mcp 0.9.6
CLI:  src/agentic_docs/cli.py, the `writing` Typer group
MCP:  src/agentic_docs/server.py, agentic_docs_writing_standard / agentic_docs_writing_frozen_regions
```

## Evidence

Three divergences, all at `--scope doc`.

1. **The addendum.** The CLI concatenates it into `body`:
   `body = f"{communication}\n\n{addendum}"`. MCP returns `body` and `addendum`
   as separate keys. So `body` means different content depending on the surface.

2. **The freeze summary key.** The CLI emits `freeze_contract` as a
   `list[str]`. MCP emits `active_region_kinds` as a `dict[str, bool]` with all
   four kinds present, including `"linked_heading": false`.

3. **The same name, two types.** `agent-practice-docs writing frozen-regions` with no file
   emits `active_region_kinds` as a `list[str]`. That is the same key name MCP
   uses for a dict.

Repo resolution also differs: the CLI walks ancestors for a `.git` marker in its
own helper, while MCP calls `agent_practice_docs.repo.resolve_repo`. The two can disagree
about whether a directory is a repo.

## Root-cause hypotheses

1. The two surfaces were written separately against the same design and never
   diffed against each other. The parity contract covers repo resolution, issue
   shape and the canonical tool set; nothing extends it to payload shape for a
   tool added later.
2. No test compares the two surfaces' output for the same request, so the
   divergence has never had a chance to fail.

## Defects to fix

1. Pick one shape for `doc` scope and make both surfaces return it. Prefer the
   MCP shape: keeping `body` and `addendum` separate lets a caller use the
   standard without the addendum, and the dict form of the region summary is
   self-describing where a bare list is not.
2. Rename or retype so one key name means one type. Whichever way it goes,
   `active_region_kinds` must not be a list in one place and a dict in another.
3. Add a parity test comparing both surfaces for the same request, so this class
   of drift fails rather than accumulating.
4. Decide whether the CLI should use `resolve_repo` instead of its own `.git`
   walk, so the two agree about what counts as a repo.

## Next steps

- Defect 1 is a breaking change for anyone already parsing the CLI's `doc`
  output. Check whether the `writing-docs` plugin in `shared-devtools` parses it
  before changing the shape, since that is the one known consumer, and it could
  not be located from here.
- Defects 2 and 3 are safe to do first and independently.

## What is NOT broken

- `communication` scope is consistent across both surfaces and is the path a
  zero-config consumer actually uses.
- Both surfaces return correct content. Nothing here is wrong, only shaped
  differently.
- `agent-practice-docs check --strict` passes; this produces no finding, because it is a
  payload-shape question the checker has no view of.

## Resolution

Resolved in `ecd9f34` (first released in v0.11.0). The CLI command and the MCP tool both build their payload with `doc_standard_payload` in `src/agent_practice_docs/writing/check/payload.py`. On 2026-12-18 the installed 0.15.1 runtime returned the same keys on both surfaces: `active_region_kinds`, `addendum`, `body`, `engine`, `repo`, `scope` and `standard_version`. `active_region_kinds` is a dictionary on both.
