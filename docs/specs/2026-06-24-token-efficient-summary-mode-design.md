---
Status: implemented
Owner: CT
Created: 2026-06-24
Last verified: 2026-06-26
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
- **Read when:** changing docgraph MCP/CLI retrieval payloads, the parser
  heading substrate, plugin-shipped skills, Superpowers adapter
  preflight/postflight behavior, or context-budget guidance for agents using
  docgraph.
- **Do not read when:** only editing unrelated docs, changing the indexer
  backend, or debugging semantic embedding quality with no MCP payload impact.
- **Search terms:** summary mode, token budget, compact find_docs, body_mode,
  view, section read, agent index view, docgraph skill guidance, context
  efficient retrieval, MCP payload size, truncation metadata, parser heading
  spans.

## 1. Problem

Docgraph improves context selection, but naive use can spend too much model
context on tool output:

- `find_docs` can return verbose snippets for more hits than the task needs.
- `get_doc(include_body=true)` loads whole files when only the Agent Index,
  headings, or one section is needed.
- Repeated overlapping searches add output tokens without materially improving
  recall.
- Plugin-shipped skills currently tell agents what to read, but not how to keep
  the retrieval path compact.

The goal is not to make agents read less important context. The goal is to make
the default path precise: retrieve enough to act safely, then widen only when
evidence says the task needs it.

## 2. Core Decision

Add a **summary mode** to docgraph's MCP/CLI surfaces and update plugin-shipped
skills to prefer compact retrieval patterns.

The design has two parts:

1. **Skill guidance:** shipped skills should instruct agents to use low-output
   docgraph patterns by default.
2. **MCP/CLI summary surfaces:** docgraph should expose compact payload variants
   so agents do not need full document bodies to inspect Agent Indexes,
   headings, or one named section.

This is a usability and cost-control change. It must not weaken lifecycle
filtering, stale/superseded handling, governance preflight, or strict postflight
checks. In particular it must preserve:

- The `get_doc` **node-gating** invariant: body text is returned only when the
  path resolves to an indexed doc node.
- The `resolve_within` path-escape safety check, which runs on every `get_doc`
  call regardless of body mode.
- `docgraph check` semantics: snippets feed only `find_docs` output; no check
  consumes snippet text, so changing snippet shape must not change check
  results.

## 3. Resolved Design Decisions

These resolve the open questions from the prior draft. They are normative.

### D1 - One expanded surface, not new tools (params, not surfaces)

`get_doc_section` and `get_agent_index` are **not** added as separate MCP tools.
Instead, `view` is added to `find_docs`/`docgraph_search` and `body_mode` (plus
slice params) is added to `get_doc`/`docgraph_show`. Rationale: fewer tool
surfaces to keep in MCP-to-CLI parity, and a single doc-fetch entry point that
already enforces node-gating and `resolve_within`. Exact names, defaults, and
return schemas are in Section 4.

### D2 - Heading match by slug; parser gains a heading substrate

Heading matching for `body_mode=section` is **by slug**: the requested `heading`
is normalized with the existing `github_slug()` algorithm and compared against
each heading's slug. This is case-insensitive and punctuation-tolerant, and it
is the same identity the graph already uses to resolve `#anchor` link targets,
so anchors and section reads agree. Duplicate human-readable headings are made
unique by `SlugCounter` (`foo`, `foo-1`, `foo-2`); a bare `--section "Name"`
normalizes to the base slug and therefore resolves to the **first** occurrence,
while a verbatim suffixed slug (`foo-1`) selects a later one. A missing heading
returns the available headings and no body (Section 6). Matching a high-level
heading - notably the H1 document title - returns its whole section, which is
~the entire document; use `body_mode=range` for a tight slice (Section 4.2 note).

Substrate change (required, because `ParsedDoc` exposes `heading_slugs` only -
no per-heading text and no line spans):

- Add a `ParsedHeading` dataclass to `src/docgraph/parse.py`:

  ```text
  ParsedHeading:
    text: str        # raw heading inline content
    slug: str        # github_slug of text (same value as its heading_slugs entry)
    level: int       # heading depth 1..6, from the heading token tag (h1..h6)
    line: int        # 1-indexed start line of the heading (token.map[0] + 1)
    end_line: int    # 1-indexed EXCLUSIVE end of the section span
  ```

- **Root-cause frontmatter fix (replaces the earlier "exclude the frontmatter
  region" plan).** `parse.py` builds a bare `MarkdownIt()` with no front-matter
  plugin, so a doc's leading YAML frontmatter `---...---` is parsed as a setext
  H2 and the whole frontmatter block currently lands in `heading_slugs` as a
  bogus entry (verified: the first slug is the concatenated frontmatter, e.g.
  `status-draftlast-verified-...disposition-x`). The fix is to add
  `front_matter_plugin` from `mdit_py_plugins.front_matter` to the parser
  (`MarkdownIt().use(front_matter_plugin)`), so the frontmatter becomes a single
  `front_matter` token and never enters the heading walk at all.
  `mdit-py-plugins` is **not** currently a dependency (only
  `markdown-it-py>=4.2,<5` is present; `import mdit_py_plugins` raises
  `ModuleNotFoundError`), so the implementation adds it to `pyproject.toml` +
  `uv.lock`.
- Add `headings: list[ParsedHeading]` to `ParsedDoc`. With the plugin in place
  the walk sees only real heading tokens, so `heading_slugs` and `headings` are
  computed cleanly from the same walk and share slug values.
- **Consequence (intended):** `heading_slugs` CHANGES for frontmatter docs - it
  drops the junk leading entry and now begins at the first real heading. That
  entry never matched any real heading slug, so `Node.headings`, the indexer's
  `heading_index`, anchor/link resolution, `missing_section` (required-section)
  checks, and `docgraph check --strict` stay green; real heading slugs and their
  `-N` dedup suffixes are unchanged. Task 1 verifies this on the real corpus.
  `_parse_metadata` (the YAML reader) is independent of MarkdownIt and is
  unaffected.
- The markdown tokens carry what is needed: `heading_open` tokens expose `.tag`
  (`h1`..`h6`) and `.map` (`[start, end]`, 0-indexed, end-exclusive), and the
  parser already reads the following `inline` token for heading text.
- **Section span rule:** for each entry in `headings` (document order, real
  headings only), `end_line` is the start line of the next heading whose
  `level <= this.level` (its next same-or-higher-level sibling/ancestor), or
  `line_count + 1` (EOF) if none. A section therefore includes its nested
  subsections, which is the expected behavior for `body_mode=section`. Section
  text is `body.splitlines()[line-1 : end_line-1]`.

### D3 - Agent Index is re-parsed on demand, not persisted on Node

`view=agent_index` and `body_mode=agent_index` re-parse the in-memory body
(`index.bodies[path]`, already retained by the indexer) via `parse_markdown`,
reading `ParsedDoc.agent_index`. The Agent Index is **not** added to `Node`.
Rationale: bodies are already in memory, re-parse is cheap, and `Node` stays
lean (no schema/DB growth, no cache-churn risk). The richer headings view
(text + line spans) likewise re-parses the body, because `Node.headings` carries
slugs only.

### D4 - Default view stays `snippet`; skills own the budget

- `find_docs` default `view` stays `"snippet"` for backward compatibility. It is
  not flipped to `compact` in this version; revisit only at a major version.
- Skills explicitly pass `view="compact"` and `limit=3` in the recommended
  preflight. `limit=3` is the shared skill default; a skill MAY declare a wider
  default when its task is inherently broad (for example migration or curation
  sweeps). Width is a per-skill choice above a shared floor, not a single global
  constant.
- Section/range character capping: the API parameter `max_chars` defaults to
  `0` (= unlimited) so programmatic callers are never silently truncated. The
  "conservative cap" is applied by **skill guidance** (for example
  `--max-chars 4000` on section reads), not as a hidden API default. This
  refines the prior draft's "conservative default cap" language: the budget is
  guided, not implicit.

## 4. Summary Mode API

V1 adds optional payload controls without breaking existing callers.

### 4.1 `find_docs` / `docgraph_search`

Signature (added params in **bold** prose; existing params unchanged):

```text
docgraph_search(
  query: str,
  limit: int = 10,                 # skills pass 3
  kinds: list[str] | None = None,
  levels: list[str] | None = None,
  statuses: list[str] | None = None,
  view: str = "snippet",           # "snippet" | "compact" | "agent_index"
  max_snippet_chars: int = 160,    # snippet view only; 0 = unlimited
  repo: str | None = None,
)
```

| View | Payload per row |
|---|---|
| `snippet` | Current behavior: metadata plus `snippet` (capped at `max_snippet_chars`). Default for backward compatibility. |
| `compact` | `path`, `title`, `kind`, `level`, `status`, `score`, `stale_since`, `excluded_reason`, `caution`, `reindexed_at`; **no** `snippet` key. |
| `agent_index` | Compact fields plus `agent_index` (parsed key/value map) and `headings` (slug + text + line); **no** prose body. |

- `max_snippet_chars` applies only to `snippet` view; `0` means uncapped. It is
  ignored for `compact`/`agent_index` (those rows carry no snippet).
- Unknown `view` raises a validation error.
- Lifecycle filtering, ranking, and `limit` semantics are unchanged; `view` only
  reshapes included rows.

Row schema examples:

```text
# view="compact" row
{ "path": "...", "title": "...", "kind": "spec", "level": "I2",
  "status": "draft", "score": 1.23, "stale_since": null,
  "excluded_reason": null, "caution": null, "reindexed_at": "..." }

# view="agent_index" row adds:
  "agent_index": { "kind": "spec", "status": "draft", "read_when": "...", ... },
  "headings": [ { "slug": "1-problem", "text": "1. Problem", "line": 24 }, ... ]
```

### 4.2 `get_doc` / `docgraph_show`

```text
docgraph_show(
  path: str,
  body_mode: str = "none",   # none | agent_index | headings |
                             # agent_index+headings | section | range | full
  heading: str | None = None,    # section mode (matched by slug)
  start_line: int | None = None, # range mode (1-indexed, inclusive)
  end_line: int | None = None,   # range mode (1-indexed, inclusive)
  max_chars: int = 0,            # section/range cap; 0 = unlimited
  include_body: bool = False,    # back-compat
  repo: str | None = None,
)
```

**Mode precedence (back-compat rule):** the effective mode is `body_mode` when
`body_mode != "none"`; otherwise it falls back to `include_body` (`True` => full
body, `False` => metadata only). So `include_body=True` keeps returning the full
body exactly as today, `body_mode="full"` is equivalent, and supplying both lets
`body_mode` win. (Callers wanting metadata-only should leave both at default.)

**Node-gating invariant:** `resolve_within` runs first on every call. Any
body-bearing key (`agent_index`, `headings`, `section`/`range` body, `full`
body) is populated only when the path resolves to an indexed doc node. If
`node is None`, the response is the metadata envelope with `node: null` and no
body-bearing keys, regardless of `body_mode`.

Common envelope (always present): `{ "node": {...} | null, "reindexed_at": "...",
"body_mode": "<effective>" }`.

**Body source (single source of truth):** every body-bearing mode -
`agent_index`, `headings`, `section`, `range`, `full` - reads from
`index.bodies[rel]` (the in-memory body the indexer retains, decoded with
`errors="replace"`), never a fresh disk read. `_ensure_fresh` already refreshes
`index.bodies` on change, so heading line numbers (parsed from the same body)
and `range`/`section` slices cannot desync from each other.

| Mode | Added keys |
|---|---|
| `none` | (envelope only) |
| `agent_index` | `agent_index: {k: v} \| null` |
| `headings` | `headings: [{text, slug, level, line, end_line}]`, `line_count`, `word_count`, `parse_warnings` |
| `agent_index+headings` | union of the two above |
| `section` | `heading` (matched slug), `heading_text`, `start_line`, `end_line`, `body`, `returned_chars`, `total_chars`, `truncated` |
| `range` | `start_line`, `end_line`, `body`, `returned_chars`, `total_chars`, `truncated` |
| `full` | `body`, `returned_chars`, `total_chars`, `truncated: false` (whole body; `max_chars` ignored, matching `include_body=true`) |

**H1/section note (F7):** `section` returns the matched heading's whole span,
including nested subsections. Matching the H1 document title therefore returns
roughly the entire document; callers wanting a tight slice should use
`body_mode=range` instead.

Section-not-found payload (no body): `{ ...envelope, "error":
"heading_not_found", "requested_heading": "...", "available_headings":
[{slug, text, line}] }`. There is no "ambiguous heading" case: `SlugCounter`
makes every slug unique (`foo`, `foo-1`, ...), so a base name resolves
deterministically to the first occurrence and a suffixed slug selects a specific
later one.

### 4.3 Output size / truncation metadata

- `max_chars = 0` is the unlimited sentinel; any positive value caps `body`. A
  negative `max_chars` raises a validation error (`ValueError`).
- When a positive `max_chars` cuts output: `body` is the first `max_chars`
  characters, `truncated: true`, `returned_chars = max_chars`,
  `total_chars = len(full slice)`. The section/range `start_line`/`end_line`
  are still returned, so the caller can request a narrower follow-up slice with
  `body_mode=range`.
- All sizes are reported in **characters and counts**, never model tokens.
- Compact search rows carry no snippet; `agent_index` rows carry no prose body.

### 4.4 CLI parity

CLI is human-readable by default and adds `--json` (boolean) for agents and
tests, matching the repo convention used by `check`, `index-health`, `cleanup`,
and `migrate-docs` (only `graph` uses `--format`, because it has three output
formats). The CLI `show` command today emits **no body at all** (only node
JSON); closing that gap is in scope.

```bash
docgraph search "query" --limit 3 --view compact
docgraph search "query" --view agent_index --json
docgraph show docs/specs/example.md --body-mode agent_index+headings --json
docgraph show docs/specs/example.md --section "Open Questions" --max-chars 4000
docgraph show docs/specs/example.md --range 40:90
docgraph show docs/specs/example.md --body-mode full          # closes no-body gap
```

`--section X` maps to `body_mode=section, heading=X`. `--range A:B` maps to
`body_mode=range, start_line=A, end_line=B`.

**Shared envelope (required for true parity):** CLI `search`/`show` today are a
separate code path - they never import `Tools`, emit no envelope, no
`reindexed_at`, and use a different serializer (`_jsonable`) - so byte-equal
output is impossible without refactor. The CLI `--json` paths MUST route through
the **same shared row/envelope builder** the MCP tools use, so a parity test can
call both surfaces and assert equal dicts.

### 4.5 MCP <-> CLI parity table

| Capability | MCP (tool / param) | CLI (command / flag) | Notes |
|---|---|---|---|
| Ranked search | `docgraph_search(query, limit, kinds, levels, statuses)` | `docgraph search QUERY --limit --kind --level --status` | Existing; unchanged. |
| Search view | `docgraph_search(view=...)` | `docgraph search --view snippet\|compact\|agent_index` | New both sides. |
| Snippet cap | `docgraph_search(max_snippet_chars=...)` | `docgraph search --max-snippet-chars N` | New both sides; `0` = unlimited. |
| Search JSON output | structured JSON (native) | `docgraph search --json` | CLI emits text only today; add `--json` via the shared row builder. |
| Doc metadata | `docgraph_show(path)` | `docgraph show PATH` | CLI emits node JSON; keep. |
| Body none / full | `docgraph_show(body_mode / include_body)` | `docgraph show --body-mode none\|full` | **CLI `show` emits no body today; this closes the gap.** |
| Agent Index view | `docgraph_show(body_mode=agent_index)` | `docgraph show --body-mode agent_index` | New both sides. |
| Headings view | `docgraph_show(body_mode=headings)` | `docgraph show --body-mode headings` | New both sides. |
| Combined orientation | `docgraph_show(body_mode=agent_index+headings)` | `docgraph show --body-mode agent_index+headings` | New both sides. |
| Named section | `docgraph_show(body_mode=section, heading=...)` | `docgraph show --section NAME` | Slug match. New both sides. |
| Line range | `docgraph_show(body_mode=range, start_line, end_line)` | `docgraph show --range A:B` | New both sides. |
| Char cap | `docgraph_show(max_chars=...)` | `docgraph show --max-chars N` | New both sides; `0` = unlimited. |
| Show JSON output | structured JSON (native) | `docgraph show --json` | New CLI flag; routes through the shared envelope builder for field-for-field parity. |

## 5. Skill Guidance

The plugin should ship a short "context budget discipline" section in relevant
skills, especially `skills/superpowers-adapter/SKILL.md`.

Default guidance:

- Use one targeted `find_docs` query first. Default to `limit=3` and
  `view="compact"`; raise the limit or widen the view only when the task is
  broad or the first pass misses.
- Prefer one broad query over several overlapping queries.
- Read whole bodies only when the whole body is needed for the decision or edit.
- Prefer Agent Index, headings, and specific sections before full bodies.
- Once the target file is known, use exact local checks such as `rg -n`,
  `sed -n`, or `git diff` instead of another docgraph search.
- Reindex after edits to docgraph-indexed docs as same-turn hygiene, before
  handing the turn back; avoid repeated reindexes inside one turn unless a later
  edit invalidated an earlier reindex.
- Keep required governance reads intact. Token-saving guidance may change how
  context is fetched, not whether required context is considered.

Recommended preflight pattern:

```text
find_docs(query, limit=3, view="compact")
  -> inspect returned path/title/status/score/caution
  -> get_doc(path, body_mode="agent_index+headings")
  -> get_doc(path, body_mode="section", heading=..., max_chars=4000)
       (or local sed/rg for the exact section)
  -> get_doc(path, body_mode="full") only when sectioned context is insufficient
  -> after doc edits, reindex once before final verification/handback
```

The adapter must still read `docs/context/current-state.md` for every task and
`docs/context/intent-map.md` when direction/priority is involved. Summary mode
may satisfy those reads with targeted sections when the task is narrow, but it
must not ignore explicit warnings, active blockers, rejected directions, or
relevant needs-owner-decision entries.

## 6. Error Handling

- Unknown `view` or `body_mode` values raise a validation error.
- Missing heading in `section` mode returns available headings and no body text.
- Duplicate human headings are uniquely slugged (`foo`, `foo-1`); a bare name
  resolves to the first occurrence. There is no separate "ambiguous heading"
  error case.
- Invalid line ranges (non-integer, `start_line < 1`, `start_line > end_line`,
  or beyond EOF) raise a validation error.
- Negative `max_chars` raises a validation error.
- Lifecycle filtering is unchanged from current `find_docs`; summary mode only
  changes the shape of included results.
- Node-gating and `resolve_within` are enforced before any body work.

## 7. Tests

Add tests for:

- `parse_markdown` populates `headings` with text, level, 1-indexed `line`, and
  the section-span `end_line`, including a nested-subsection case.
- **Frontmatter fixture (F1, root-cause):** for a doc WITH YAML frontmatter,
  assert (a) `headings[0]` is the first real H1/H2 (not the frontmatter) and (b)
  `heading_slugs` no longer contains the junk frontmatter slug. Plus a corpus
  gate: `docgraph check --strict` and the `missing_section`/anchor checks stay
  green after the parser change (dropped entries never matched a real slug).
- `find_docs(view="compact")` omits the `snippet` key and all body text.
- `find_docs(view="agent_index")` returns parsed Agent Index fields and headings.
- `find_docs(max_snippet_chars=N)` caps snippet length; `0` is uncapped.
- `get_doc(body_mode="agent_index+headings")` returns no body prose.
- `get_doc(body_mode="section", heading=...)` returns only the requested section;
  slug match is case-insensitive; missing heading returns `available_headings`.
- `get_doc(body_mode="range", start_line, end_line)` returns the exact slice;
  invalid ranges error.
- truncation metadata (`truncated`, `returned_chars`, `total_chars`) is present
  when `max_chars` cuts output.
- node-gating: `get_doc` on a non-node path returns `node: null` and no body in
  every `body_mode`; `resolve_within` still rejects path escapes.
- negative `max_chars` raises a validation error.
- existing `include_body=true` callers still receive full bodies.
- CLI `--view`/`--body-mode`/`--section`/`--range`/`--max-chars`/`--json`
  match MCP behavior; CLI `show --body-mode full` now emits a body.
- **Structural parity (F3):** call `docgraph show ... --json` (and `search
  ... --json`) and the matching MCP tool, and assert the returned dicts are
  equal - the first parity test forcing CLI through the shared envelope builder.

## 8. Migration Plan

**Status: implemented (2026-06-26).** All six plan tasks landed on branch
`track-te`, TDD per task: parser heading substrate + `front_matter_plugin`
(`mdit-py-plugins` added to `pyproject.toml`/`uv.lock`); `search.py`
compact/`agent_index` views + `max_snippet_chars`; `server.py`
`find_docs`/`docgraph_search` view wiring; `server.py`
`get_doc`/`docgraph_show` body modes + truncation (shared `build_doc_payload`
reading `index.bodies`, node-gating + `resolve_within` preserved);
`cli.py` parity via the shared row/envelope builders with a dict-equality
parity test; and the context-budget skill guidance + plugin artifacts.
`heading_slugs` dropping the junk frontmatter entry was corpus-verified to keep
`docgraph check --strict`, `missing_section`, and anchor resolution green.

The concrete TDD task breakdown lives in
`docs/plans/2026-06-25-token-efficient-summary-mode.md`. Summary:

1. Parser substrate (`ParsedHeading` + line spans) + `front_matter_plugin` to
   stop frontmatter parsing as a heading (corpus-verified `docgraph check`).
2. `search.py` compact/agent_index views and `max_snippet_chars`.
3. `server.py` `find_docs`/`docgraph_search` wiring.
4. `server.py` `get_doc`/`docgraph_show` `body_mode` + truncation metadata,
   preserving node-gating and `resolve_within`.
5. `cli.py` parity flags, closing the no-body gap.
6. Skill guidance + plugin artifact regeneration.

All `server.py`, `cli.py`, and `Tools.get_doc` edits must be serialized against
any other server-touching work (single-writer per file).

## 9. Non-Goals

- Do not remove existing full-body access.
- Do not weaken required preflight/postflight context reads.
- Do not add model token accounting to docgraph MCP tools; character counts are
  enough.
- Do not make agents rely on snippets as evidence for edits.
- Do not rework the semantic search ranker as part of this change.
- Do not persist the Agent Index onto `Node` (re-parse on demand).

## 10. Acceptance Criteria

- Agents can discover relevant docs with compact search results and load only
  Agent Index/headings/sections until full body context is necessary.
- Existing callers that use `find_docs` and `get_doc(include_body=true)`
  continue to work unchanged.
- Plugin-shipped skills include concise guidance for minimizing docgraph tool
  output.
- Summary-mode truncation is explicit and requestable in follow-up slices.
- Governance workflows remain lifecycle-aware and do not skip required
  current-state, intent, or postflight checks.
- `docgraph check` output is unaffected by snippet/view changes.

## Adversarial Review

Stage: design.
Source: docgraph strict check during commit of an existing draft spec; a
follow-up technical review resolving the open design questions; and a red-team
pass returning PLAN-READY-WITH-FIXES (F1-F7), all applied.
Accepted findings:
- The original draft left D1-D4 open; they are now resolved normatively in
  Section 3 with exact names, defaults, and schemas.
- (F1, HIGH; resolved at root cause) `parse.py` uses a bare `MarkdownIt()` with
  no front-matter plugin, so a doc's leading frontmatter `---...---` parses as a
  setext H2 and pollutes `heading_slugs` today (verified). The owner-preferred
  fix is the root cause: add `front_matter_plugin` (`mdit-py-plugins`, not yet a
  dependency) so frontmatter is a `front_matter` token, never a heading.
  Consequence: `heading_slugs` legitimately CHANGES for frontmatter docs (drops
  the junk entry); the "byte-identical heading_slugs" constraint is therefore
  dropped in favor of a corpus gate proving `docgraph check --strict`,
  `missing_section`, and anchor/`heading_index` resolution stay green (the junk
  never matched a real slug). A frontmatter fixture + corpus gate are required
  (Section 7, plan Task 1).
- (F2, MED) All body modes read `index.bodies[rel]` so heading line numbers and
  range/section slices cannot desync (Section 4.2 body-source note).
- (F3, MED) CLI `show`/`search` are a separate code path with no envelope; true
  parity requires routing CLI `--json` through the shared envelope builder, with
  a dict-equality parity test (Sections 4.4, 7).
- (F4, MED) CLI uses `--json` (repo convention), not `--format json`.
- (F5/F6/F7, LOW) No "ambiguous heading" case (slugs are unique; bare name -> first);
  negative `max_chars` -> `ValueError`; `section` on the H1 returns ~the whole
  document (use `range` for a tight slice).
- `ParsedDoc` exposed `heading_slugs` only, so `section`/`headings`/`range`
  views had no substrate; D2 specifies the precise `parse.py` change and the
  section-span rule, preserving `heading_slugs` so link/anchor resolution and
  `docgraph check` are unchanged.
- Node-gating and `resolve_within` could be silently bypassed by a new body
  path; Section 4.2 makes both invariants explicit and test-required.
Residual risks:
- The `max_chars=0`-unlimited default trades a guaranteed payload ceiling for
  predictable, non-surprising programmatic output; skills must actually pass a
  cap for the budget benefit to land. This is enforced only by guidance + dogfood,
  not by the API.
- Section-span inclusion of nested subsections may return more than a caller
  expects for a high-level heading; callers wanting a tight slice use `range`.
- Plugin artifact regeneration is required for skill guidance to ship; a missed
  regeneration would leave the API improved but the guidance stale.
