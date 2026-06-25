---
Status: draft
Owner: CT
Created: 2026-06-24
Last verified: 2026-06-24
Kind: spec
Level: I2
Supersedes: N/A
Promotes to: N/A
Disposition: Design for reducing docgraph context load while preserving retrieval quality and governance checks.
---

# Token-Efficient Docgraph Summary Mode - Design

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** I2
- **Read when:** changing docgraph MCP/CLI retrieval payloads, plugin-shipped skills, Superpowers adapter preflight/postflight behavior, or context-budget guidance for agents using docgraph.
- **Do not read when:** only editing unrelated docs, changing the indexer backend, or debugging semantic embedding quality with no MCP payload impact.
- **Search terms:** summary mode, token budget, compact find_docs, get_doc_section, get_agent_index, docgraph skill guidance, context efficient retrieval, MCP payload size.

## 1. Problem

Docgraph improves context selection, but naive use can spend too much model context on
tool output:

- `find_docs` can return verbose snippets for more hits than the task needs.
- `get_doc(include_body=true)` loads whole files when only the Agent Index, headings, or
  one section is needed.
- Repeated overlapping searches add output tokens without materially improving recall.
- Plugin-shipped skills currently tell agents what to read, but not how to keep the
  retrieval path compact.

The goal is not to make agents read less important context. The goal is to make the
default path precise: retrieve enough to act safely, then widen only when evidence says
the task needs it.

## 2. Core Decision

Add a **summary mode** to docgraph's MCP/CLI surfaces and update plugin-shipped skills to
prefer compact retrieval patterns.

The design has two parts:

1. **Skill guidance:** shipped skills should instruct agents to use low-output docgraph
   patterns by default.
2. **MCP/CLI summary surfaces:** docgraph should expose compact payload variants so
   agents do not need full document bodies to inspect Agent Indexes, headings, or one
   named section.

This is a usability and cost-control change. It must not weaken lifecycle filtering,
stale/superseded handling, governance preflight, or strict postflight checks.

## 3. Skill Guidance

The plugin should ship a short "context budget discipline" section in relevant skills,
especially `skills/superpowers-adapter/SKILL.md`.

Default guidance:

- Use one targeted `find_docs` query first. Default to `limit=3`; raise the limit only
  when the task is broad or the first pass misses.
- Prefer one broad query over several overlapping queries.
- Read whole bodies only when the whole body is needed for the decision or edit.
- Prefer Agent Index, headings, and specific sections before full document bodies.
- Once the target file is known, use exact local checks such as `rg -n`, `sed -n`, or
  `git diff` instead of another docgraph search.
- Reindex after edits to docgraph-indexed docs as same-turn hygiene. Reindex is cheap
  enough that agents should prefer doing it before they hand the turn back, especially
  after specs, process docs, Agent Index metadata, or plugin-shipped skill guidance
  change.
- Avoid starting a new user-visible turn only to reindex. If reindex is needed, include
  it in the turn that made or verified the change.
- Avoid repeated reindexes inside one turn unless a later edit invalidated an earlier
  reindex.
- Keep required governance reads intact. Token-saving guidance may change how context is
  fetched, not whether required context is considered.

Recommended preflight pattern:

```text
find_docs(query, limit=3, view="compact")
  -> inspect returned path/title/status/score/caution
  -> get_doc(path, body_mode="agent_index+headings")
  -> get_doc_section(path, heading=...) or local sed/rg for exact section
  -> get_doc(path, body_mode="full") only when sectioned context is insufficient
  -> after doc edits, reindex once before final verification/handback
```

The adapter should still read `docs/context/current-state.md` for every task and
`docs/context/intent-map.md` when direction/priority is involved. Once summary mode
exists, it may satisfy those reads with targeted sections when the task is narrow, but
it must not ignore explicit warnings, active blockers, rejected directions, or relevant
needs-owner-decision entries.

## 4. Summary Mode API

V1 should add optional payload controls without breaking existing callers.

### `find_docs`

Add optional parameters:

```text
view: "snippet" | "compact" | "agent_index"
max_snippet_chars: int
```

Behavior:

| View | Payload |
|---|---|
| `snippet` | Current behavior: metadata plus snippet. Default for backward compatibility. |
| `compact` | `path`, `title`, `kind`, `level`, `status`, `score`, `stale_since`, `excluded_reason`, `caution`, `reindexed_at`; no snippet body. |
| `agent_index` | Compact fields plus parsed Agent Index keys and headings; no prose body. |

`limit` remains required behaviorally important. Skills should default to `limit=3`.

### `get_doc`

Keep `include_body` for compatibility, but add:

```text
body_mode:
  "none"
  "agent_index"
  "headings"
  "agent_index+headings"
  "section"
  "range"
  "full"
heading: string | null
start_line: int | null
end_line: int | null
max_chars: int | null
```

Behavior:

- `none` returns metadata only.
- `agent_index` returns parsed Agent Index only.
- `headings` returns headings, line count, word count, and parse warnings.
- `agent_index+headings` returns both compact orientation surfaces.
- `section` returns the named heading section, bounded by `max_chars` when supplied.
- `range` returns an explicit line range.
- `full` matches `include_body=true`.

If both `include_body` and `body_mode` are supplied, `body_mode` wins.

### CLI parity

Expose matching CLI flags:

```bash
docgraph search "query" --limit 3 --view compact
docgraph show docs/specs/example.md --body-mode agent_index+headings
docgraph show docs/specs/example.md --section "Open Questions" --max-chars 4000
docgraph show docs/specs/example.md --range 40:90
```

CLI output should remain human-readable by default and support `--format json` for
agents and tests.

## 5. Output Size Rules

Summary mode should enforce predictable payload size:

- Compact search rows should avoid snippets entirely.
- Section output should default to a conservative character cap unless `max_chars=0`
  explicitly means unlimited.
- Truncated section output must include `truncated: true`, `returned_chars`,
  `total_chars`, and enough line/heading metadata for the caller to request the next
  slice.
- Full-body output should remain explicit.

The MCP tools do not need to report model token accounting. They should report payload
sizes in characters and counts so agents can reason about context cost.

## 6. Error Handling

- Unknown `view` or `body_mode` values return a validation error.
- Missing headings in `section` mode return available headings and no body text.
- Ambiguous headings return matching headings with line numbers and no body text.
- Invalid line ranges return a validation error.
- Lifecycle filtering remains the same as current `find_docs`; summary mode only changes
  the shape of included results.

## 7. Tests

Add tests for:

- `find_docs(view="compact")` omits snippets and body text.
- `find_docs(view="agent_index")` returns parsed Agent Index fields and headings.
- `get_doc(body_mode="agent_index+headings")` returns no body prose.
- `get_doc(body_mode="section", heading=...)` returns only the requested section.
- truncation metadata is present when `max_chars` cuts output.
- existing `include_body=true` callers still receive full bodies.
- CLI flags match MCP behavior in JSON mode.

## 8. Migration Plan

Phase 1 - API design and tests:

- add payload-shape tests over a small fixture repo;
- implement MCP parameters behind backward-compatible defaults;
- add CLI flags and JSON tests.

Phase 2 - Skill guidance:

- update `skills/superpowers-adapter/SKILL.md` with context budget discipline;
- review `context-curator`, `doc-migrator`, and `spec-retirer` for any places that
  should prefer summary mode before full-body reads;
- reinstall/generate plugin artifacts so the guidance ships with the plugin.

Phase 3 - Dogfood:

- run the adapter on a real repo task and compare context output against the prior
  full-body pattern;
- verify that ordinary doc edits reindex in the same turn, not as a follow-up turn;
- keep any mandatory governance misses as blocking defects.

## 9. Non-Goals

- Do not remove existing full-body access.
- Do not weaken required preflight/postflight context reads.
- Do not add model token accounting to docgraph MCP tools; character counts are enough.
- Do not make agents rely on snippets as evidence for edits.
- Do not rework the semantic search ranker as part of this change.

## 10. Acceptance Criteria

- Agents can discover relevant docs with compact search results and load only Agent
  Index/headings/sections until full body context is necessary.
- Existing callers that use `find_docs` and `get_doc(include_body=true)` continue to work.
- Plugin-shipped skills include concise guidance for minimizing docgraph tool output.
- Summary-mode truncation is explicit and requestable in follow-up slices.
- Governance workflows remain lifecycle-aware and do not skip required current-state,
  intent, or postflight checks.

## Adversarial Review

Stage: design.
Source: docgraph strict check during commit of an existing draft spec.
Accepted findings: added the required metadata block and this review section so
the draft participates in the governed spec lifecycle.
Residual risks: the API shape and open questions have not had a separate
technical adversarial review in this commit; resolve them before implementation.

## 11. Open Questions

1. Should `get_doc_section` and `get_agent_index` be separate MCP tools, or should
   `get_doc(body_mode=...)` remain the single expanded surface?
2. Should the default `find_docs` view stay `snippet` forever for compatibility, or move
   to `compact` in a future major version?
3. Should skills use `limit=3` universally, or should each skill declare its own default
   retrieval width?
4. Should section mode match headings exactly, case-insensitively, or by slug?
