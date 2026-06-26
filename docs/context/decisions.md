---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: process
Level: I1
---

# Decisions

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-25
- **Read when:** you need the durable rationale behind a past decision before
  changing related behavior.
- **Search terms:** decisions log, rationale, durable decisions, append-only,
  superpowers move, doc statuses, durable memory.

> Append-only. Never edit or delete prior entries. Only entries with an
> `Evidence:` field are treated as durable. Field bullets use repo-root-relative
> code-span paths (not `../` markdown links) — see the 2026-06-25 dangling-edge
> note below.

### 2026-06-25 — Move misplaced docs out of `docs/superpowers/`
- **Context:** Five plans and two specs lived under `docs/superpowers/{plans,specs}/`, a non-canonical location.
- **Decision:** `git mv` all 7 into `docs/plans/` and `docs/specs/`; remove the empty `docs/superpowers/` tree.
- **Rationale:** Canonical homes are `docs/plans` and `docs/specs`; the doc-cleanup spec names these as misplaced; owner confirmed the move on 2026-06-25.
- **Evidence:** the doc-cleanup / index-health / MCP-parity spec ("move misplaced `docs/superpowers/**` into canonical folders"); 7 staged renames on branch `worktree-doc-migration-2026-06-25`.
- **Remaining work:** Decide whether the Superpowers adapter must stop emitting into `docs/superpowers/` so this does not regress (see `docs/context/intent-map.md` § Needs owner decision).

### 2026-06-25 — Declare evidence-backed lifecycle statuses
- **Context:** 3 plans were `legacy_unverified` (no metadata) and several shipped docs still read `active`.
- **Decision:** Declare `implemented` on 6 plans + 2 specs, `partial` on the repo-wide-discovery spec; leave `0001-self` active, process docs active, and CT's token-efficient draft `draft`.
- **Rationale:** Status should reflect shipped reality, not path inference; `implemented`/`partial` remove shipped docs from "current truth" while keeping them as record.
- **Evidence:** `src/docgraph/hybrid.py` + `tests/test_hybrid.py`; `src/docgraph/embed_daemon.py` + `tests/test_embed_daemon.py`; `src/docgraph/index_health.py`, `src/docgraph/cleanup.py`, `src/docgraph/doc_retire.py` + tests; non-md referral deferred per `docs/specs/2026-06-24-repo-wide-doc-discovery-design.md` Adversarial Review.
- **Remaining work:** None for status; retirement tracked below.

### 2026-06-25 — Defer, then execute, retirement of the two implemented specs
- **Context:** The single-semantic-model-daemon design spec and the doc-cleanup / index-health / MCP-parity spec are fully implemented and retire-eligible.
- **Decision:** First marked `implemented`; then (owner-approved) promoted durable behavior to `docs/architecture/docgraph-engine.md` and retired both in place via `doc-retirer apply`.
- **Rationale:** The `doc-retirer` plan engine returned `action: defer` (blocker `worktree_not_clean`) on the uncommitted tree — committing first cleared it; runbook also requires an architecture promotion target before removing a spec.
- **Evidence:** `docs/architecture/docgraph-engine.md`; `doc-retirer` plan/apply manifests; implementing code under `src/docgraph/`. See the engine's auto-appended retirement entries below.
- **Remaining work:** None.

### 2026-06-25 — Durable insights live in the repo, not per-machine memory
- **Context:** Session insights were first written to harness memory files under `~/.claude/.../memory/`, which are per-machine and not version-controlled.
- **Decision:** Treat `docs/context/decisions.md` and `docs/context/intent-map.md` as the durable home for cross-session truth; keep harness memories only as thin pointers. Propose a first-class docgraph durable-memory surface.
- **Rationale:** Owner noted harness memories "while useful are not durable"; durable truth should travel with the repo and be docgraph-governed.
- **Evidence:** This decisions log; the proposed bet in `docs/context/intent-map.md` § Active bets.
- **Remaining work:** Spec the docgraph durable-memory surface if pursued.

### 2026-06-25 — doc-migrator classify step should fan out subagents
- **Context:** Evidence-based classification of 13 docs ran in a single serial agent (~244s).
- **Decision:** Future `doc-migrator` classify/evidence passes should fan out one subagent per doc (or small batch).
- **Rationale:** Per-doc classification is independent and parallelizes cleanly; serial reading is the bottleneck.
- **Evidence:** This session's single-agent classify run duration (~244s) vs. independent per-doc work.
- **Remaining work:** Apply the improvement to the `doc-migrator` source skill (not the dist copy).

### 2026-06-25 — Use repo-root-relative code-span paths in decisions.md field bullets
- **Context:** A `- **Evidence:** [..](../architecture/docgraph-engine.md)` bullet produced a strict-blocking `dangling` error.
- **Decision:** In `decisions.md`, write field-bullet paths as repo-root-relative code spans (e.g. `` `docs/architecture/docgraph-engine.md` ``), never `../` markdown links.
- **Rationale:** `indexer.py` parses `- **Key:** value` rows anywhere in a doc; `Evidence` maps to an `evidence` edge whose target is resolved repo-root-relative (`repo_root / path_part`), so a `../`-relative path resolves outside the repo and dangles. The last `**Evidence:**` value in the file wins.
- **Evidence:** `src/docgraph/indexer.py` lines ~228-265 (evidence branch: `dst = path_part`, `resolved = (repo_root / path_part).exists()`); strict check `links.dangling` on this file before the fix.
- **Remaining work:** Consider hardening docgraph to normalize evidence-edge paths or scope field parsing to the Agent Index block.


## 2026-06-25 Doc Retirement

- Plan ID: `dd20bd82ad54adaa8819a2a86c318c10156cda068c0c4c0237d6e42f5664d128`
- Retired: `docs/specs/2026-06-24-single-semantic-model-daemon-design.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/docgraph-engine.md`
- Decision: Fully implemented; durable behavior promoted to docs/architecture/docgraph-engine.md.
- Retained evidence: `docs/architecture/docgraph-engine.md`


## 2026-06-25 Doc Retirement

- Plan ID: `dd20bd82ad54adaa8819a2a86c318c10156cda068c0c4c0237d6e42f5664d128`
- Retired: `docs/specs/2026-06-25-doc-cleanup-index-health-mcp-parity.md`
- Action: `retire_with_decision`
- Replacement: `docs/architecture/docgraph-engine.md`
- Decision: Fully implemented; durable behavior promoted to docs/architecture/docgraph-engine.md.
- Retained evidence: `docs/architecture/docgraph-engine.md`

### 2026-06-26 — Authored docs are indexable by default
- **Context:** New docs repeatedly landed as `orphan`/`dangling`/untracked until linked + staged, costing strict-check churn across this session.
- **Decision:** Any `docs/**`/`.md` authored as documentation must be made indexable AS it is written — a metadata block (`status` + `last verified`), a link from a governed doc, and `git add` before reindex. Build-consumption markdown (templates, generated fragments, fixtures) is kept OUT of the index via a `docgraph.toml` `exclude` glob or `<!-- docgraph: ignore -->`.
- **Rationale:** Frontloading the rule prevents the orphan/dangling/untracked friction instead of discovering it at `docgraph check`.
- **Evidence:** `DOCGRAPH.md` "Authoring docs (indexable by default)" section; the recurring orphan/dangling fixes this session.
- **Remaining work:** None for guidance; existing checks (`legacy_unverified`, `orphan`, `missing_frontmatter`, `dangling`) already surface violations.

### 2026-06-26 — Superpowers writes to canonical doc folders, not docs/superpowers/
- **Context:** Resolves the standing needs-owner-decision. Superpowers skills default to `docs/superpowers/<kind>/`, the non-canonical location the migration had to clean up.
- **Decision:** Superpowers output goes to canonical `docs/specs`, `docs/plans`, and `docs/<kind>` for any other doc kind it emits — never `docs/superpowers/`. The `superpowers-adapter` path override generalizes from a fixed specs/plans table to "strip the `superpowers/` segment for every kind."
- **Rationale:** Prevents regression of the misplacement the migration fixed, and one rule covers any future Superpowers doc kind.
- **Evidence:** `skills/superpowers-adapter/SKILL.md` Path override (generalized row `docs/superpowers/<kind>/<file>` → `docs/<kind>/<file>`).
- **Remaining work:** None.
