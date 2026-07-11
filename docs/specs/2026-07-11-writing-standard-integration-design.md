---
Status: draft
Owner: agentic-docs-maintainer
Created: 2026-07-11
Last verified: 2026-07-11
Kind: spec
Level: C1
Supersedes: N/A
---

# Native writing standard: docgraph owns the readability rule and the freeze contract

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-07-11
- **Audience:** decision-record
- **Read when:** wiring the writing-docs readability pass into docgraph, or exposing docgraph's communication standard to an agent in a repo that has no `docgraph.toml`
- **Search terms:** writing standard, readability, communication standard, frozen regions, writing-docs plugin, freeze contract, avoided-words, zero-config
- **Relates to:** [read surface](../architecture/read-surface.md)
- **Evidence:** `src/docgraph/parse.py`, `src/docgraph/checks.py`, `src/docgraph/config.py`, `src/docgraph/server.py`, plus the writing-docs plugin (external, in the shared-devtools repo)

## Problem

The writing-docs plugin and docgraph edit the same markdown files from opposite ends and don't share a contract. The plugin's readability editor rewrites prose and must leave "machine-consumed structured regions" untouched; docgraph parses those exact regions as authoritative fields. Today the editor only *guesses* which regions those are — it freezes YAML frontmatter by default, but learns about the `## Agent Index` block and required-section headings only from a hand-written "project convention file" that docgraph-mcp doesn't have. The freeze list and the parse surface can drift apart with nothing to catch it.

Two gaps follow from that missing contract:

1. **No single source of truth.** The readability standard lives in the plugin (`readability-rule.md`), the freeze list lives (or should) in a per-project convention doc, and the parse surface lives in docgraph's code. Three copies, no sync.
2. **The standard is trapped behind a repo.** The most broadly useful part of the rule — the *communication* layer (main point first, plain words, audience frame) — governs how an agent talks to a user in any context. Today an agent can only reach it by loading a plugin, and the doc-freeze machinery assumes a docgraph project. There is no way to ask docgraph "what is the communication standard?" from a repo that has no `docgraph.toml`.

## Goals

- **G1.** docgraph becomes the single source of truth for the writing standard: the standard text and the avoided-words list ship as docgraph package data, and the machine-region freeze list is *derived from parser config*, not hand-maintained.
- **G2.** Split the standard into two named scopes: `communication` (repo-independent, governs user-facing agent output) and `doc` (repo-dependent, governs editing files in a docgraph project). `doc` is a superset of `communication`.
- **G3.** Expose both scopes over CLI and MCP. The `communication` scope must resolve with **zero config** — from any directory, including one with no `docgraph.toml` and no git repo.
- **G4.** Expose the freeze contract (`docgraph writing frozen-regions`) so the writing-docs editor freezes *exactly* what docgraph parses, derived from `Config` (defaults when no toml).
- **G5.** Keep docgraph's existing `check` gate (`dangling`, `field_conflict`, `missing_frontmatter`) as the objective backstop that proves the machine regions survived an edit. Add a targeted `writing verify` for byte-level freeze-region survival against a base ref.
- **G6.** Turn the writing-docs plugin into a thin consumer: when it runs inside a docgraph repo, its editor sources the standard and the freeze list from docgraph instead of from its bundled copy.

## Non-goals

- **Not** moving the judgment-heavy rewrite into docgraph. The `readability-editor` agent stays in the plugin; docgraph provides the *standard*, the *contract*, and the *verification*, not the rewrite. docgraph ships no LLM agent.
- **Not** changing the parse contract or the metadata precedence (Agent Index still wins over frontmatter on conflict). This spec reads config; it does not alter `_node_from` or bump `schema_version`.
- **Not** auto-running the readability pass inside docgraph tools. Editing prose remains an explicit, user-initiated action; docgraph only serves the standard and checks the result.
- **Not** solving heading-rename safety beyond what already exists. The editor's inbound-ref grep plus docgraph's `dangling` check remain the two guards; we surface the frozen headings so the editor rarely reaches that path.

## Design

The design is three layers: **content** (the standard as data), **derivation** (the freeze contract from config), and **exposure** (CLI + MCP, with a zero-config path). The writing-docs plugin becomes a consumer of all three.

### The two scopes

The standard splits along the line the readability rule already draws between "reader-facing prose" and "machine-consumed regions":

| Scope | Governs | Needs a repo? | Contents |
|---|---|---|---|
| `communication` | How an agent's user-facing output reads, anywhere | No | Audience frame; the six prose criteria; `avoided-words`; fidelity rule |
| `doc` | Editing a markdown file in a docgraph project | Yes (defaults OK) | Everything in `communication`, plus the freeze contract for that repo/file and the fact-preservation ledger requirement |

`doc` embeds `communication` verbatim, so there is one body of prose criteria and no drift between "how you write to a user" and "how you write in a doc."

### Layer 1 — Content as package data

Vendor the canonical standard into the package under `src/docgraph/writing/`:

```
src/docgraph/writing/
  __init__.py
  standard.py                    # loaders + scope assembly + freeze derivation
  data/
    communication-standard.md    # audience frame + six criteria + fidelity (canonical)
    avoided-words.md             # the word-level blocklist (canonical)
    doc-editing-addendum.md      # freeze-contract explainer + fact-preservation ledger
```

`communication-standard.md` and `avoided-words.md` are the canonical originals. The writing-docs plugin's `readability-rule.md` / `avoided-words.md` become **generated vendors** of these files, with a sync check in shared-devtools' dist pipeline (the same pattern the repo already uses to vendor `dist/claude-*`). Canonical lives in docgraph; the plugin carries a copy for standalone use and a test asserts they match.

Each standard file carries a `standard_version` integer in its own frontmatter. `standard.py` reads it and every exposure surfaces it, so a consumer can detect a stale vendored copy.

### Layer 2 — The freeze contract, derived from config

Add `compute_frozen_regions(text: str, cfg: Config) -> list[FrozenRegion]` to `standard.py`. It reports the regions a rewrite must leave byte-for-byte, computed from the parser and config — never hand-listed:

| Region | Source | Present when |
|---|---|---|
| YAML frontmatter block | `parse._parse_metadata` line span | Doc opens with a `---` fence |
| `## Agent Index` heading + bullet block | `parse._parse_agent_index` span | `cfg.convention == "agent-index"` |
| Required-section headings | `cfg.required_sections[kind]` | Doc's `kind` has required sections |
| Inbound-linked headings | heading slugs referenced by `#slug` elsewhere in the graph | Best-effort; `dangling` is the backstop |

```python
@dataclass
class FrozenRegion:
    kind: str          # "frontmatter" | "agent_index" | "required_heading" | "linked_heading"
    line_start: int    # 1-based, inclusive
    line_end: int      # 1-based, inclusive
    slug: str | None   # for heading regions
    reason: str        # human-readable why-frozen, for the editor's ledger
```

Because `load_config` returns `Config()` when no `docgraph.toml` exists, the derivation runs with defaults (`convention = "agent-index"`, `required_sections = {}`): frontmatter and any Agent Index block are still frozen, required-heading freezing is simply empty. **No toml is required for a usable freeze contract.**

### Layer 3 — Exposure over CLI and MCP

**CLI** — a new `writing` Typer group (sibling of `migrate-docs`, `handoff`, `doctor`):

```
docgraph writing standard  [--scope communication|doc] [--format text|json]
docgraph writing frozen-regions [FILE] [--repo PATH] [--json]
docgraph writing verify   [--base GITREF] [--repo PATH] [--json]
```

- `standard --scope communication` reads only package data and **must not touch the repo, the index, or the config file**. It runs from any working directory, including outside a git repo. This is the zero-config path.
- `standard --scope doc` appends the doc-editing addendum and, if a repo resolves, the freeze summary.
- `frozen-regions FILE` prints the `FrozenRegion` list for one doc (JSON for the editor to consume); with no FILE, prints the contract *shape* (which region kinds are active under this repo's config).
- `verify --base <ref>` fails if any frozen region in a touched doc differs from `<ref>` — a byte-level survival check stronger than the generic graph checks, meant to run right after a readability pass.

**MCP** — the server is currently all tools with no resources or prompts. Add both:

- Tools (thin, for agents that call rather than subscribe):
  - `docgraph_writing_standard(scope: str = "communication", repo: str | None = None)`
  - `docgraph_writing_frozen_regions(file: str | None = None, repo: str | None = None)`
- Resources (for clients that load standing context):
  - `docgraph://writing/communication-standard`
  - `docgraph://writing/avoided-words`
  - `docgraph://writing/frozen-regions` (repo-scoped)
- Prompt: `communication-standard` — one-shot injection of the `communication` scope for a client that wants it as a system-level frame.

The `communication` tool, resource, and prompt are served from **static package data and registered independently of `Tools.get`/the index**, so they resolve even when the repo has no docgraph index, no `docgraph.toml`, and no markdown. This is the MCP half of the zero-config requirement (G3): `build_server(repo)` registers the communication surfaces before, and without dependence on, the index-backed tools.

### The writing-docs plugin becomes a consumer

The dependency inverts. Today the plugin owns the rule and defers to an absent project convention file. After this spec:

1. **In a docgraph repo:** the `edit-for-readability` skill, before dispatching the editor, calls `docgraph writing frozen-regions <file>` and passes the region list plus `docgraph writing standard --scope doc` into the `readability-editor`. The editor freezes exactly docgraph's parse surface — no guessing, no per-repo convention doc to maintain.
2. **Outside a docgraph repo:** the plugin falls back to its vendored `readability-rule.md` (the generated copy of docgraph's canonical `communication-standard.md`). Behavior is unchanged for non-docgraph projects.
3. **The convention-file seam** the rule already describes ("a project convention file names which blocks these are; where a project defines one, its list governs") is satisfied by a live query to docgraph rather than a static doc. docgraph *is* the convention source.

### The closed verification loop

The two systems form a loop, not two disconnected tools:

1. **Edit** — the editor rewrites prose, freezing the regions docgraph reported.
2. **Verify** — the pass *touched* the file, tripping `enforce_frontmatter_on_touched`; `missing_frontmatter` confirms metadata survived, `field_conflict` confirms frontmatter and Agent Index still agree, `dangling` confirms no heading rename orphaned an anchor, and `writing verify --base <ref>` confirms every frozen region is byte-identical.
3. **Gate** — `docgraph check --strict` (plus `writing verify`) is the objective pass/fail on whether the editor honored the contract. The editor *preserves*; docgraph *proves* preservation. Neither trusts the other.

## Error handling

- **No repo / no `docgraph.toml`, `communication` scope:** succeeds with defaults. Never errors on a missing config — that is the whole point of the scope.
- **No repo, `doc` scope or `frozen-regions`:** emit a clear message that the freeze contract needs a repo, and still return the `communication` body plus an empty freeze list, rather than failing hard.
- **Unparseable target file** (`frozen-regions FILE`): return the frontmatter freeze region if the `---` fence is intact; warn that heading/Agent-Index regions could not be located, so the editor errs toward freezing more, not less.
- **Stale vendored plugin copy:** the `standard_version` mismatch surfaces in the plugin's output and fails the shared-devtools sync test; it never silently serves an old rule.
- **`writing verify` with an unresolvable base ref:** exit non-zero with the resolution error, matching how `enforce_frontmatter_on_touched` already reports an unresolvable `frontmatter_base` via `workflow_config`.
- **MCP communication surface when the index is cold:** served from static data, so it returns normally; index errors are confined to the index-backed tools.

## Testing

- **Zero-config unit:** `docgraph writing standard --scope communication` from a temp dir with no repo, no git, no toml returns the full body and a `standard_version`.
- **Config-default derivation:** `compute_frozen_regions` on a frontmatter+Agent Index doc under `Config()` (no toml) freezes both blocks; required-heading set is empty.
- **Config-driven derivation:** with `required_sections = {spec: ["Adversarial Review"]}`, that heading appears as a `required_heading` region for a `kind: spec` doc.
- **Scope superset:** the `doc` body contains the `communication` body verbatim (guards against drift).
- **Vendored-copy parity:** shared-devtools test asserts the plugin's `readability-rule.md` / `avoided-words.md` byte-match docgraph's canonical files (or the generated vendor of them).
- **Freeze survival:** `writing verify --base <ref>` fails when a frozen region is altered and passes when only prose changed — driven by a fixture with a before/after edit.
- **MCP registration:** communication tool, resource, and prompt resolve on a server built over an empty/indexless repo.
- **Round-trip regression:** the existing parse/indexer suite (72 tests) still passes; no parse-contract change.

## Adversarial Review

- **Two sources of truth despite the goal.** The plugin lives in a different repo (shared-devtools), so a copy of the standard must exist there for standalone use. If the sync check is weak, the copies drift and the "single source of truth" claim is false in practice. Mitigation: canonical-in-docgraph + generated vendor + a byte-match test that fails the dist build; treat the plugin copy as build output, never hand-edited.
- **`frozen-regions` is only as good as the parser.** If the editor trusts the region list and the parser misses a machine region (a metadata dialect docgraph doesn't parse), the editor may rewrite something a *different* tool consumes. Mitigation: the list is advisory-to-freeze-more, never freeze-less; `dangling`/`field_conflict` remain independent backstops; document that the contract covers only what docgraph itself parses.
- **Zero-config scope invites scope creep.** Once `communication` resolves anywhere, it is tempting to make docgraph a general "writing standard server" and accrete rules. Mitigation: the content is frozen to the readability rule's six criteria plus avoided-words; new rules require a `standard_version` bump and a spec, not an ad-hoc edit.
- **MCP surface coupling.** Registering resources/prompts is new for this server (all-tools today). If the communication surface accidentally depends on `Tools.get`, the zero-config guarantee silently breaks the first time someone points the server at an unindexed repo. Mitigation: an explicit test that builds a server over an empty dir and resolves the communication resource; keep registration ordered before index-backed tools.
- **Heading-rename residue.** `linked_heading` freezing is best-effort (it can't see links in repos docgraph doesn't index, e.g. a sibling codebase). A rename can still orphan an out-of-graph anchor. Mitigation: this is unchanged from today; `dangling` covers in-graph links and the editor's own grep covers the local file. We state the limit rather than claim total coverage.
- **Precedence divergence resurfaces.** Because Agent Index still wins over frontmatter, a doc with both must have both frozen — the derivation already does this, but a future flip to frontmatter-wins must keep both on the freeze list. Mitigation: freeze both blocks regardless of precedence; note the coupling here so a precedence change doesn't silently narrow the freeze set.
- **Rejected alternative — ship the editor in docgraph.** Considered making `docgraph writing edit` dispatch a rewrite. Rejected: it puts an LLM agent and a model dependency inside a deterministic graph tool, and duplicates the plugin's judgment layer. docgraph stays data + contract + verification.
- **Rejected alternative — per-repo convention doc.** Considered keeping the hand-written `docs/process/writing-style.md` as the freeze source. Rejected: it is the exact drift this spec removes; the freeze list must be derived from the same config the parser reads, so the two can never disagree.

## Resolution

_Draft._ When accepted: set frontmatter + Agent Index `Status: accepted`, record the approving session or PR here, and link this spec from the intent-map and an implementation plan under `docs/plans/`. When superseded: set `Status: retired` and route through `doc-retirer`.
