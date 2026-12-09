---
kind: process
status: active
last_verified: 2026-11-30
---

# AGENT-PRACTICE-DOCS.md

Historical receipts preserve the identifiers and commands they recorded. The surrounding prose uses current project names. For original transcripts, benchmark inputs and recorded checksums, see the [pre-migration repository snapshot](https://github.com/sengine-team/agent-practice-docs/tree/5115f3655f1967ff794d5ec4bcf763517746a8ed).

## Agent Index

- **Kind:** process
- **Status:** active
- **Last verified:** 2026-11-30
- **Read when:** starting agent-practice-docs work, retrieving repo docs, checking doc
  lifecycle state, updating agent-practice-docs-managed context, or before creating or
  editing any `.md` file.
- **Search terms:** agent-practice-docs rules, retrieval ladder, lifecycle semantics,
  context bootstrap, write safety.

## Retrieval — fallback ladder

Use in order; stop when results are found:

1. MCP `agent_practice_docs_search` / `agent_practice_docs_neighbors` — preferred (in-session, ranked).
2. `agent-practice-docs search` / `agent-practice-docs neighbors` via Bash — MCP absent, package installed.
3. `rg` over `docs/` — agent-practice-docs absent; read each hit's `## Agent Index`.

Empty-result rule: an empty `agent_practice_docs_search` result is not proof of absence.
Broaden with `rg` before concluding no doc exists. A truly empty index is a
build failure; check `agent-practice-docs status`.

## Context budget discipline

Keep tool output compact; load full bodies only when the decision or edit needs
them. Default ladder:

1. `agent_practice_docs_search(limit=3, view="compact")` — one targeted query; read
   path/title/status/score/caution before any body. `limit=3` is the shared
   default; widen only for inherently broad sweeps.
2. `agent_practice_docs_show(body_mode="agent_index+headings")` — orient on the Agent Index and
   section map with no prose body.
3. `agent_practice_docs_show(body_mode="section", heading=..., max_chars=4000)` — one named
   section under a char cap (or `rg -n` / `sed -n` once the file is known).
4. `agent_practice_docs_show(body_mode="full")` only when sectioned context is insufficient.

Reindex same-turn after editing indexed docs. This budget never overrides
required current-state, intent, or governance reads.

## Running checks in orchestrated / large repos

`agent-practice-docs check` rebuilds the index on every CLI run (no cross-invocation cache),
so in a large repo it costs seconds — not milliseconds. When you orchestrate review
subagents, keep the loop cheap:

- **Run `check` once from the controller, not per subagent.** Run it once, then hand
  the result to review subagents as evidence; a subagent inspects the diff/content
  and re-runs `check` only with a stated reason. Re-running the full check per
  fan-out multiplies the fixed cost and was the dominant cost in practice — not the
  command itself.
- **Adopt a baseline.** `agent-practice-docs check --update-baseline .agent-practice-docs/baseline.json`
  once, then `--baseline …` thereafter, so only *new* issues surface (the completion
  gate already works this way). Advisories block no gate; a baseline keeps them from
  burying regressions.
- **Shrink work and payload.** `--summary` for a digest; `--types dangling` (or the
  types you care about) to skip irrelevant findings; narrow `--repo`/roots to the
  edited subtree; tighten `reference_exclude` so the repo-wide source scan does not
  re-read vendored/generated files. (`--limit` only truncates *display*, not compute.)
- **Advisories are signal-to-noise, not failure.** Only `error` blocks `--strict`,
  and only a *new* `dangling` blocks the completion gate. Clear real metadata debt
  (`legacy_unverified`/`field_conflict`/`orphan`) incrementally via the
  curator/reconciler/migrator skills rather than letting the baseline ossify.

The two mechanisms that made this cheap — reference-scan gating and the
incremental parse-cache build — are described in
[discovery & indexing](docs/architecture/discovery-indexing.md)
§ Check performance.

## Lifecycle semantics

Nodes carry `status` (draft → active → implemented → retired) and
`provenance`. Retired, superseded, abandoned, or stale nodes are not current
truth; do not rely on them. With workflow and legacy checks enabled, every
inferred-live status is `legacy_unverified`, regardless of age. Verify and
declare its status.

## Injected ground truth (authored, not synthesised)

- [docs/context/current-state.md](docs/context/current-state.md) — operational
  digest: what matters now, in-flight work, risks.
- [docs/context/intent-map.md](docs/context/intent-map.md) — active/deferred/
  rejected bets; "do not build yet" items.
- [docs/context/decisions.md](docs/context/decisions.md) — durable decisions
  with rationale. Append new entries; never rewrite a prior entry's own text or
  date. A reversed decision gets a new entry that marks the old one superseded
  and links to it, rather than deleting it. For a per-decision lifecycle with
  a `Supersedes / Superseded-by` section, use the `decision` kind in
  `docs/decisions/` instead (see § Authoring by kind below).

## Commands

- `agent-practice-docs search <query> [--kind] [--status]` — ranked retrieval.
- `agent-practice-docs neighbors <path>` — inbound/outbound refs.
- `agent-practice-docs check [--advisory|--strict]` — integrity gate.
- `agent-practice-docs status` — health: node/edge/issue counts.
- `agent-practice-docs reindex` — rebuild after writes.
- `agent-practice-docs doctor md --repo .` — read-only Markdown/Git state diagnostic to
  run before manually diagnosing tracked-missing, untracked, ignored, excluded,
  or non-canonical Markdown paths.

## Workflow skill routing

- Use `doc-retirer` for retirement, deletion, tombstones, supersession, and
  "what do we keep" decisions. For implemented specs, use its kind=spec profile.
- Use `doc-cleanup` only for mechanical cleanup: formatting, metadata
  normalization, generated detritus, empty folders, or exact duplicates.
- After `doc-cleanup` (and after `context-curator` when both run), ask the
  user a multiple-choice question about any retirement candidates the pass
  found: retire all listed, choose which, or skip for now. Run `doc-retirer`
  only on their answer. See its "Retirement offer after cleanup" section.
- A `field_conflict` finding (frontmatter vs Agent Index disagree) routes to `status-reconciler`.
- After any Superpowers verification step: run status-reconciler (if
  `field_conflict` findings exist), then doc-retirer if a spec was implemented
  and the user agrees, then context-curator, then `agent-practice-docs check --strict`,
  then emit a postflight manifest.
- Completion verification: reindex + `agent-practice-docs check` (new-vs-session-baseline)
  after any `.md` change; a new `dangling` blocks completion. The agent-practice-docs plugin
  hooks enforce this; see the completion-gate spec.

## Authoring docs (indexable by default)

Every `docs/**` or `.md` file you author is documentation and MUST be indexable
the moment you write it — do this as you write, not after `agent-practice-docs check` flags it:

- **Metadata block:** give it YAML frontmatter or an `## Agent Index` carrying at
  least `status` and `last verified`, so it is `declared`, not `legacy_unverified`.
- **Link it:** reference it from an existing governed doc (its parent spec/plan, or
  `current-state.md` / `intent-map.md`) so it is not an `orphan`.
- **Stage it:** `git add` before the final reindex and integrity check so the
  authored patch is reviewable. Git mode includes unignored untracked files by
  default. A repo can set `index_untracked = false`; in that configuration, a
  new doc must be staged before discovery or links to it will dangle.

**Exception — build-consumption markdown:** `.md` written solely to be consumed by
a build/render step (templates, generated fragments, fixtures) — not as repo
documentation — must be kept OUT of the index, via a `agent-practice-docs.toml` `exclude` glob
or a top-of-file `<!-- agent-practice-docs: ignore -->` marker. If it is not authored
documentation, mark it ignored; never leave it as an unverified node.

### Authoring by kind

For each governed doc kind there is a canonical folder, a template to copy (or a
`agent-practice-docs new` one-liner that copies and fills it automatically), and a set of
prescribed `##` sections. Start from the template — do not invent structure.

| Kind | Folder | Template | Prescribed sections | `agent-practice-docs new` |
| --- | --- | --- | --- | --- |
| `research` | `docs/research/` | `docs/research/TEMPLATE.md` | Goal · Method · Evidence · Conclusions · Next steps · What this does NOT establish | `agent-practice-docs new research <slug>` |
| `spec` | `docs/specs/` | `docs/specs/TEMPLATE.md` | Problem · Goals · Non-goals · Design · Error handling · Testing · Adversarial Review · Resolution | `agent-practice-docs new spec <slug>` |
| `plan` | `docs/plans/` | `docs/plans/TEMPLATE.md` | Goal · Architecture · Tech Stack · Global Constraints + per-task: Files / Interfaces / Steps | `agent-practice-docs new plan <slug>` |
| `runbook` | `docs/runbooks/` | `docs/runbooks/TEMPLATE.md` | Trigger · Preconditions · Steps · Verification · Rollback | `agent-practice-docs new runbook <slug>` |
| `decision` | `docs/decisions/` | `docs/decisions/TEMPLATE.md` | Context · Decision · Consequences · Supersedes / Superseded-by | `agent-practice-docs new decision <slug>` |
| `issue` | `docs/issues/` | `docs/issues/TEMPLATE.md` | Summary · Impact · Environment / versions · Evidence · Root-cause hypotheses · Defects to fix · Next steps · Resolution | `agent-practice-docs new issue <slug>` |

Feature requests are an `issue` subtype, not a separate kind. For requested
capabilities that are not defects, copy `docs/feature-requests/TEMPLATE.md` and
set `Request type: Feature request`; use `docs/issues/TEMPLATE.md` for bugs,
regressions, and investigations.

## Write-safety rules

- Preserve user changes. Never move or delete files you did not author this
  session without a git-clean check first.
- doc-retirer must run in an isolated worktree for write retirements.
- Invoke required Superpowers skills before task actions.
- Never promote raw agent memory to instruction without evidence.
- Every write must pass `agent-practice-docs check --strict` and reindex before it is
  retrievable truth.
