---
Status: draft
Owner: docgraph
Created: 2026-08-08
Last verified: 2026-08-12
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: N/A
Disposition: Stub. Proposes collapsing four same-shape tool families to cut the MCP tool surface from 28 tools to 17.
---

# MCP Tool Surface Consolidation

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-08-12
- **Audience:** reference
- **Read when:** adding a `docgraph_*` MCP tool, or reducing the token cost of the tool catalog.
- **Do not read when:** debugging tool behavior. This spec covers surface shape, not semantics.
- **Primary paths:** `src/docgraph/server.py`
- **Search terms:** tool surface, tool catalog, schema tokens, consolidation, action parameter
- **Relates to:** [MCP / CLI parity](../architecture/mcp-cli-parity.md), which carries
  the deferred tool-discovery contract
- **Evidence:** Claude Code context-usage output from a 2026-08-08 machine-configuration session

## Problem

docgraph registers 28 MCP tools whose schemas total 7,364 tokens. That is 79% of the
MCP tool weight in a Claude Code session that also has Gmail, Google Calendar, Google
Drive, and the IDE server connected. Those four servers together cost 1,905 tokens.

Half of docgraph's weight sits in four families where each member is the same tool with
a different verb:

| Family            | Tools | Tokens |
|-------------------|-------|--------|
| `handoff_*`       | 7     | 1,673  |
| `semantic_daemon_*` | 4   | 620    |
| `writing_*`       | 2     | 807    |
| `doc_retirer_*`   | 2     | 608    |
| **Total**         | **15**| **3,708** |

Every one of those schemas repeats the same `repo: str | None` parameter and the same
error envelope. The catalog pays for the repetition once per tool.

The remaining weight is concentrated in four wide tools: `docgraph_show` (587),
`docgraph_search` (574), `docgraph_writing_standard` (439), and `docgraph_check` (422).
These are fat because their docstrings inline enum documentation. `docgraph_show`
documents seven `body_mode` values in prose.

### Is this worth doing?

Not for context savings alone. Claude Code defers MCP tool definitions by default, so
28 tool names cost roughly 300 tokens at session start and the 7,364 is only paid for
tools actually called. On a 1M window that ceiling is 0.7%.

The case for doing it is tool selection, not tokens. Seven handoff tools with
overlapping names make an agent pick wrong or search twice. The token reduction is a
side effect worth taking while the code is open.

Hosts without tool search still pay the full 7,364 upfront. That includes Claude Code
behind a custom `ANTHROPIC_BASE_URL`, Microsoft Foundry on Azure, and any host that
loads catalogs eagerly. For those, this change is a straight 40% cut.

## Goals

- Collapse the four families above into four tools that take an `action` parameter.
- Cut the catalog from 28 tools to 17.
- Cut total schema tokens from 7,364 to about 4,400, a 40% reduction.
- Keep every current capability reachable. No behavior is removed.
- Keep the error envelope and `repo` resolution identical.

## Non-goals

- Changing search, graph, indexing, or handoff semantics.
- Touching the CLI surface. `docgraph <subcommand>` stays as it is.
- Removing `docgraph_show` or `docgraph_search` parameters. They are wide because the
  work is wide.
- Optimizing for hosts that do not support deferred loading. They benefit, but they do
  not drive the design.

## Design

### Lever 1: collapse same-shape families

Replace each family with one tool that dispatches on a required `action` literal.

```
docgraph_handoff(action, ...)
    action: "name" | "active" | "list" | "check_pointers" | "scan" | "retire" | "prune"

docgraph_daemon(action, ...)
    action: "status" | "ensure" | "stop" | "kill"

docgraph_writing(action, ...)
    action: "standard" | "frozen_regions"

docgraph_doc_retirer(action, ...)
    action: "plan" | "apply"
```

Parameters that apply to only some actions become optional, documented per action in
the enum description. The dispatcher validates that required parameters for the chosen
action are present and returns the standard error envelope when they are not.

Estimated result:

| Family              | Tokens now | After  | Saved  |
|---------------------|------------|--------|--------|
| `docgraph_handoff`  | 1,673      | ~320   | ~1,350 |
| `docgraph_daemon`   | 620        | ~180   | ~440   |
| `docgraph_writing`  | 807        | ~430   | ~380   |
| `docgraph_doc_retirer` | 608     | ~340   | ~270   |
| **Total**           | **3,708**  | **~1,270** | **~2,440** |

The "after" column is an estimate from schema shape, not a measurement. Measure with
`/context` after implementing.

### Lever 2: move enum prose out of docstrings

`docgraph_show`, `docgraph_search`, and `docgraph_check` carry their option
documentation in the function docstring, which FastMCP copies into the tool
description. Move each enum's explanation into a per-parameter `Field(description=...)`
and keep the docstring to one line.

This does not reduce total bytes on its own. It reduces them only if the parameter
descriptions are shorter than the prose they replace, which they should be once the
mode list is a typed literal rather than a sentence. Estimated saving is about 500
tokens across the three tools. Confirm before committing to the number.

### Known snag

`docgraph_handoff_scan` returns `list[McpObject]`. The other six handoff tools return
`McpObject`. A single `docgraph_handoff` tool needs a union return type, which widens
the schema and eats into the saving. Two options:

1. Wrap `scan` results in an object with a `findings` list. Uniform return, small
   change to the `handoff-scan` caller in `skills/create-handoff`.
2. Leave `scan` as its own tool. Consolidate the other six. Saves less, changes less.

Option 1 is preferred. It keeps the surface at one handoff tool and the wrapper is a
better shape for a tool that can also report "nothing found".

## Open questions

- Does FastMCP generate a smaller schema for a `Literal[...]` action parameter than for
  separate tools? The saving estimates assume yes. Verify on one family before doing
  all four.
- Should `action` be required, or should each tool have a sensible default? A default
  makes the common call shorter but hides the other actions from an agent skimming the
  schema. Leaning required.
- Do the shipped skills under `skills/` reference the old tool names directly? If so
  they need updating in the same change, and `tests/test_plugin_packaging.py` should
  assert the new names.
- Is a deprecation window needed, or can the old names go in one release? docgraph is
  at 0.9.1 and the consumers are known, so one release looks fine.

## Adversarial Review

- **Stage:** Design stub.
- **Source:** Repository dogfood check and source-contract review on 2026-08-12.
- **Accepted finding:** The Agent Index evidence entry presented a slash command as a
  repository path. The entry now records the same provenance as plain prose.
- **Residual risks:** The schema-token estimates remain unmeasured. The action dispatch,
  handoff scan return shape, skill migrations, and deprecation policy require review
  before this design can be accepted.

## Verification

- `/context` in Claude Code reports docgraph at 17 tools and under 4,600 tokens.
- Every action reachable through the new tools has a test that was previously a test of
  the standalone tool.
- `tests/test_plugin_packaging.py` asserts the new tool names appear in the generated
  host artifacts and the old ones do not.
- The `using-docgraph` skill names the consolidated tools.

## Resolution

**Not accepted. Stays draft.** The headline problem is real; the proposed fix is not
the cheapest one available. `Literal` typing on the enum-valued tool parameters landed
as a separate change instead. The family-collapse (Lever 1) is deferred.

**The baseline number was wrong.** The real tool surface is about 4,220 tokens, not the
7,364 this spec claims. 7,364 implies about 2.06 characters per token. No tokenizer
produces that ratio; every common tokenizer runs closer to 3–4 characters per token on
this kind of text. The 7,364 figure was never measured against a tokenizer — it should
not have driven the goals section.

**The collapse saves about 736 tokens, not the ~2,440 this spec claims.** The "after"
column in the Lever 1 table drops each family's docstrings entirely. They do not
disappear — an agent still needs to know what `docgraph_handoff(action="scan")` does,
so that prose has to live somewhere: in the collapsed tool's docstring, in a per-action
`Field(description=...)`, or in a skill. The estimate counted removing it as savings.

**62% of the surface is parameter schema, not docstrings.** Docstrings are the smaller
share. The single largest line item is `repo: str | None = None`, repeated 24 times
across the 28 tools at 82 characters each in the emitted schema — 13% of the whole
surface by itself. Collapsing four families into four tools removes at most a handful
of those 24 repetitions; it does not touch the other 20.

**Lever 2 is dropped as written.** Moving enum prose into `Field(description=...)` was
estimated to save about 500 tokens across `docgraph_show`, `docgraph_search`, and
`docgraph_check`. Measured, those three tools' docstrings hold 244 tokens combined —
under half the claimed saving even if every word of it were deleted.
`docgraph_check` has no enum prose in its docstring at all; there is nothing there to
move. And the schema those tools emit today carries no `description` keys anywhere.
Adding `Field(description=...)` does not shrink the docstring's replacement — it adds a
new key-value pair to every parameter's schema, which is more bytes than the docstring
it was meant to replace.

**Collapsing `writing_*` saves 152 characters.** That is the entire yield of the
best-case family in Lever 1, and it is not worth a breaking rename for.

**The spec missed a documented contract.** `docs/architecture/mcp-cli-parity.md` is an
active C1 doc that names the seven `handoff_*` tools individually as the tested release
contract, while the CLI keeps its `handoff` subcommand group unchanged. Collapsing the
seven tools into one breaks that documented name parity and forces
`mcp-cli-parity.md` to be rewritten — a cost this spec never accounted for.

**What actually shipped, and what it cost.** `Literal` typing on nine enum-valued MCP
tool parameters across five tools landed first, as its own change, independent of this
spec. It made the surface **larger, not smaller**: 13,159 characters to 13,846, a rise
of 687. A JSON Schema enum block costs more than the compact docstring list it
replaces, even though the docstrings shrank. Anyone reading this spec for a way to cut
context should not reach for that change; it buys tool selection and correctness, and
it charges bytes for them.

What it bought was worth the bytes. Three silent acceptances no test had encoded now
fail up front: `direction="bogus"` on `docgraph_neighbors` used to fall through both
branches and behave like `"both"`, an unknown `kinds` value matched nothing and
returned empty results, and unknown `edge_kinds` were swallowed by a `try`/`except`.
Validation also moved ahead of the work, so a bad `format` on `docgraph_graph` no
longer costs a possible index rebuild first.

That result sharpens the case against Lever 1 rather than softening it. If exposing
seven values in a schema costs bytes, then collapsing four families behind one
`action` parameter has to expose those actions the same way to be usable at all — and
the spec's ~2,440-token estimate assumed the opposite.

The family collapse is deferred pending a fresh decision scoped to the `handoff_*`
family alone, the one family where the token count and the tool-selection argument
both still hold up.
