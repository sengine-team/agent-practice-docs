# DOCGRAPH.md

## Agent Index
- **Kind:** process
- **Status:** active
- **Last verified:** 2026-06-25
- **Read when:** starting docgraph work, retrieving repo docs, checking doc
  lifecycle state, or updating docgraph-managed context.
- **Search terms:** docgraph rules, retrieval ladder, lifecycle semantics,
  context bootstrap, write safety.

## Retrieval — fallback ladder

Use in order; stop when results are found:

1. MCP `find_docs` / `doc_neighbors` — preferred (in-session, ranked).
2. `docgraph search` / `docgraph neighbors` via Bash — MCP absent, package installed.
3. `rg` over `docs/` — docgraph absent; read each hit's `## Agent Index`.

Empty-result rule: an empty `find_docs` result is not proof of absence.
Broaden with `rg` before concluding no doc exists. A truly empty index is a
build failure; check `docgraph status`.

## Lifecycle semantics

Nodes carry `status` (draft → active → implemented → retired) and
`provenance`. Retired, superseded, abandoned, or stale nodes are not current
truth; do not rely on them. `provenance: inferred` plus age over 30 days means
legacy-unverified; require human-verified status.

## Injected ground truth (authored, not synthesised)

- [docs/context/current-state.md](docs/context/current-state.md) — operational
  digest: what matters now, in-flight work, risks.
- [docs/context/intent-map.md](docs/context/intent-map.md) — active/deferred/
  rejected bets; "do not build yet" items.
- [docs/context/decisions.md](docs/context/decisions.md) — append-only durable
  decisions with rationale (never overwrite).

## Commands

- `docgraph search <query> [--kind] [--status]` — ranked retrieval.
- `docgraph neighbors <path>` — inbound/outbound refs.
- `docgraph check [--advisory|--strict]` — integrity gate.
- `docgraph status` — health: node/edge/issue counts.
- `docgraph reindex` — rebuild after writes.

## Workflow skill routing

- Use `doc-retirer` for retirement, deletion, tombstones, supersession, and
  "what do we keep" decisions. For implemented specs, use its kind=spec profile.
- Use `doc-cleanup` only for mechanical cleanup: formatting, metadata
  normalization, generated detritus, empty folders, or exact duplicates.
- After any Superpowers verification step: run doc-retirer if a spec was
  implemented, then context-curator, then `docgraph check --strict`, then emit a
  postflight manifest.

## Write-safety rules

- Preserve user changes. Never move or delete files you did not author this
  session without a git-clean check first.
- doc-retirer must run in an isolated worktree for write retirements.
- Invoke required Superpowers skills before task actions.
- Never promote raw agent memory to instruction without evidence.
- Every write must pass `docgraph check --strict` and reindex before it is
  retrievable truth.
