---
kind: process
status: active
last_verified: 2026-12-09
---

# AGENT-PRACTICE-DOCS.md

Historical receipts preserve original identifiers and commands; see the [pre-migration repository snapshot](https://github.com/sengine-team/agent-practice-docs/tree/5115f3655f1967ff794d5ec4bcf763517746a8ed) for pre-rename transcripts and checksums.

## Agent Index

- **Kind:** process
- **Status:** active
- **Last verified:** 2026-12-09
- **Read when:** starting agent-practice-docs work, retrieving or authoring repo docs, or checking doc lifecycle state.
- **Search terms:** agent-practice-docs rules, retrieval ladder, lifecycle semantics, context bootstrap, write safety.

## Retrieval — fallback ladder

Use in order; stop when results are found:

1. MCP `agent_practice_docs_search` / `agent_practice_docs_neighbors` (preferred).
2. `agent-practice-docs search` / `agent-practice-docs neighbors` via CLI when MCP is absent.
3. `rg` over `docs/` and read each hit's `## Agent Index`.

An empty search result is not proof of absence; broaden with `rg` and check `agent-practice-docs status`.

## Context budget discipline

Keep tool output compact; load full bodies only when needed:

1. `agent_practice_docs_search(limit=3, view="compact")` — check path, title, status, score, and caution first (`limit=3` default; widen only for broad sweeps).
2. `agent_practice_docs_show(body_mode="agent_index+headings")` — inspect Agent Index and headings without body prose.
3. `agent_practice_docs_show(body_mode="section", heading=..., max_chars=4000)` — load one named section.
4. `agent_practice_docs_show(body_mode="full")` only when sectioned context is insufficient.

Reindex same-turn after editing indexed docs. Never skip required current-state, intent, or governance reads.

## Running checks in large or orchestrated repos

Run `agent-practice-docs check` once from the controller and pass its output to review subagents rather than re-running per subagent. Use `--baseline` (`--update-baseline .agent-practice-docs/baseline.json`) and `--summary` / `--types` to keep checks cheap; see [discovery & indexing](docs/architecture/discovery-indexing.md) § Check performance.

## Lifecycle semantics

Nodes carry `status` (`draft -> active -> implemented -> retired`) and `provenance`. Do not rely on retired, superseded, abandoned, or stale nodes as current truth. With workflow checks enabled, inferred-live docs report `legacy_unverified` until verified and declared.

## Injected ground truth (authored, not synthesised)

- [docs/context/current-state.md](docs/context/current-state.md) — current operational state, active work, and risks.
- [docs/context/intent-map.md](docs/context/intent-map.md) — active, deferred, and rejected bets.
- [docs/context/decisions.md](docs/context/decisions.md) — durable decisions with rationale (append only; never rewrite prior entries; use `docs/decisions/` for per-decision lifecycles).

## Workflow skill routing

- `doc-retirer`: retirement, deletion, tombstones, and supersession (including `kind=spec`). Run in an isolated worktree for write retirements.
- `doc-cleanup`: mechanical cleanup only (never retires). After `doc-cleanup` or `context-curator`, ask the user a multiple-choice question on any retirement candidates before running `doc-retirer`.
- `status-reconciler`: resolves `field_conflict` findings (frontmatter vs Agent Index).
- Completion gate: reindex and run `agent-practice-docs check --strict` after `.md` edits; run `agent-practice-docs doctor md --repo .` before manually debugging Markdown/Git discovery state.

## Authoring docs (indexable by default)

Every authored `.md` file must carry YAML frontmatter or an `## Agent Index` with `status` and `last_verified`, link from an existing governed doc so it is not an `orphan`, and be staged with `git add` (required before discovery when `index_untracked = false`). Mark non-doc build inputs with `<!-- agent-practice-docs: ignore -->` or `agent-practice-docs.toml` `exclude`.

### Authoring by kind

Start from the canonical template or `agent-practice-docs new <kind> <slug>`:

| Kind | Folder | Template | Prescribed sections |
| --- | --- | --- | --- |
| `feature` | `docs/features/` | `docs/features/TEMPLATE.md` | Sub-features · How to get to it · Driving it · Gotchas |
| `research` | `docs/research/` | `docs/research/TEMPLATE.md` | Goal · Method · Evidence · Conclusions · Next steps · What this does NOT establish |
| `spec` | `docs/specs/` | `docs/specs/TEMPLATE.md` | Problem · Goals · Non-goals · Design · Error handling · Testing · Adversarial Review · Resolution |
| `plan` | `docs/plans/` | `docs/plans/TEMPLATE.md` | Goal · Architecture · Tech Stack · Global Constraints + per-task Files / Interfaces / Steps |
| `runbook` | `docs/runbooks/` | `docs/runbooks/TEMPLATE.md` | Trigger · Preconditions · Steps · Verification · Rollback |
| `decision` | `docs/decisions/` | `docs/decisions/TEMPLATE.md` | Context · Decision · Consequences · Supersedes / Superseded-by |
| `issue` | `docs/issues/` | `docs/issues/TEMPLATE.md` | Summary · Impact · Environment / versions · Evidence · Root-cause hypotheses · Defects to fix · Next steps · Resolution |

Feature requests are an `issue` subtype: copy `docs/feature-requests/TEMPLATE.md` and set `Request type: Feature request`.

## Write-safety rules

- Preserve user changes; check `git status` before moving or deleting files you did not author.
- Never promote raw agent memory to instruction without evidence.
- Every doc edit must pass `agent-practice-docs check --strict` and reindex before completion.
