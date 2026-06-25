---
Status: draft
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: spec
Level: I2
---

# Docgraph Dogfood Hardening Design

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** I2
- **Owner:** docgraph
- **Last verified:** 2026-06-25
- **Read when:** changing the markdown field parser, edge resolution in
  `indexer.py`, or `doc-retirer` reference-rewriting; or triaging dangling/edge
  surprises in authored context docs.
- **Do not read when:** authoring ordinary docs with no engine impact.
- **Search terms:** field parsing scope, agent index block, evidence edge,
  dangling, relative path resolution, doc-retirer reference rewrite, append-only
  decisions, self-link.

## Problem

The 2026-06-25 dogfood migration (organize docgraph-mcp's own docs) exposed three
engine defects in how docgraph parses metadata fields, resolves field-edge
targets, and rewrites references during retirement. Each one produced a
strict-blocking error or silent content corruption that the author had to work
around by hand. The durable record of the migration and these findings is in
`docs/context/decisions.md`; this spec turns the findings into a fix design.

## Goals

- Field parsing and field-edge resolution behave predictably for authored
  context docs (`docs/context/*.md`) that legitimately contain `- **Key:** value`
  bullets in their body.
- Retirement never corrupts append-only logs and never self-links the
  replacement doc.
- No regression to existing Agent Index / frontmatter parsing or to markdown-link
  edges.

## Non-Goals

- Redesigning the lifecycle model or the retirement workflow contract.
- Changing the `docs/context/*` content contracts themselves (only the engine
  behavior around them).

## Finding 1 — Field parsing is not scoped to the Agent Index block

**Observed:** A `- **Evidence:** ...` bullet inside a `decisions.md` entry was
parsed as a node metadata field. `_parse_agent_index` / `_parse_metadata` in
`src/docgraph/parse.py` match `- **Key:** value` rows anywhere in the document,
and the last matching `Evidence` row in file order wins (`out[key] = val`
overwrite). So an append-only log full of `- **Context:**` / `- **Decision:**` /
`- **Evidence:**` bullets silently feeds the node's metadata.

**Impact:** Surprising/unstable node attributes; spurious field edges (see
Finding 2). Authors cannot use the documented decisions-entry format without
side effects.

**Proposed fix:** Scope `- **Key:** value` field extraction to the `## Agent
Index` section (and YAML frontmatter), not the whole body. Body bullets that
happen to match the pattern must not populate node metadata. Add a regression
test: a `decisions.md`-shaped doc with body `- **Evidence:**` bullets yields no
field edges and no metadata beyond its Agent Index.

## Finding 2 — Field-edge targets resolve repo-root-relative, not source-relative

**Observed:** In `src/docgraph/indexer.py` (~lines 228-265), the `evidence`
field-edge branch sets `dst = path_part` and `resolved = (repo_root /
path_part).exists()`. A `../`-relative path (correct from a doc in
`docs/context/`) therefore resolves against the repo root, escapes the repo, and
is reported `dangling` (strict error). Markdown-link edges in the same file use
`_norm_join(rel, target)` (source-relative) and resolve correctly — so the two
edge paths disagree on how to interpret the same relative path.

**Impact:** A correct relative path in a field value is a strict-blocking
`dangling` error; the author must rewrite to repo-root-relative code spans.

**Proposed fix:** Resolve field-edge targets source-relative via the same
`_norm_join(rel, path_part)` used by markdown-link edges (after Finding 1 limits
where fields are read). Keep `evidence` edges `external`-flagged if intended, but
make resolution consistent. Regression test: an Agent Index `evidence` field with
a `../`-relative path to an existing doc resolves (not dangling).

## Finding 3 — Retirement reference-rewriting corrupts append-only logs and self-links

**Observed:** `doc-retirer` `_apply_reference_updates`
(`src/docgraph/doc_retire.py`) rewrites every inbound reference's byte span to
the replacement path. During retirement this would have (a) rewritten historical
citations inside the append-only `docs/context/decisions.md` — making, e.g., a
2026-06-25 "move misplaced superpowers" entry cite the architecture doc instead
of the spec it actually referenced — and (b) rewritten the replacement doc's own
"Historical sources" links into self-links. The author avoided this only by
pre-neutralizing every inbound reference before applying.

**Impact:** Silent corruption of the append-only decisions log; nonsensical
self-links in the promotion/replacement doc.

**Proposed fix:**

- Exclude append-only/authored context docs (`docs/context/decisions.md`, and the
  configured context set) from automatic reference rewriting; surface them as
  report-only "manual review" references instead.
- Never rewrite a reference whose source doc is the retirement's own
  `replacement` (no self-links).
- Make rewriting opt-out per run, and list every rewritten span in the apply
  manifest so the author can audit it.

## Finding 4 — Semantic daemon availability check fails; silent lexical fallback; misleading status

**Observed:** With the `[semantic]` extra installed (torch 2.12.1+cu130,
sentence-transformers, sqlite-vec; bge-m3 cached; CUDA available) and in `inproc`
mode, `build_index(semantic=True)` returns a `HybridBackend` with
`is_available()` true (model loads in ~10s). In the MCP default `daemon` mode,
the embed daemon spawns, loads the model (holding ~2 GB GPU), and is
`connectable`, yet `_ensure_daemon_available()` raises `SemanticDaemonError:
semantic daemon request returned no result during availability check`, so docgraph
falls back to lexical. The GPU was not out of memory (4 GB free, one daemon).

Two compounding problems:

- The daemon's availability handshake returns an empty result that the client
  treats as failure — consistent with the "empty connections are no-ops"
  readiness-probe behavior on the daemon side not matching what the client's
  availability check expects.
- `status` reports `embeddings_available=false` / `backend=lexical` from a
  read-only process whose lazy `EMBED_AVAILABLE` flag has never been flipped, so
  the operator cannot tell "semantic genuinely failed" from "this process just
  hasn't loaded the model." The actual daemon error is swallowed.
- Multi-worktree/multi-install layouts register many daemon sockets keyed by
  source path/revision (8+ observed here), so the "single shared model" guarantee
  does not hold across worktrees.

**Impact:** Semantic retrieval silently degrades to lexical with no actionable
signal; operators conclude "semantic is off / not installed" when it is installed
and working in-process.

**Proposed fix:**

- Make the daemon availability handshake return an explicit ready/not-ready
  result; never let an empty no-op read masquerade as failure (or success).
- Surface the underlying `SemanticDaemonError` in `status`/`reindex` output
  (e.g. `semantic_error: "..."`) instead of only a bare `embeddings_available`
  boolean; distinguish "unavailable: not installed" from "unavailable: daemon
  handshake failed" from "lexical by design (read-only path)".
- Document/support `DOCGRAPH_SEMANTIC_MODE=inproc` as the supported fallback when
  the daemon misbehaves (verified working here), and consider auto-falling back to
  inproc on repeated daemon-handshake failure.
- Prune stale per-worktree daemon registrations: the metadata file accrued 8+
  entries from different installs/worktrees. `docgraph_semantic_daemon_kill
  --force` should garbage-collect dead/foreign entries, and the socket key should
  let co-located worktrees of the same version share one broker instead of each
  spawning its own.

## Minor observations (non-blocking)

- `reindex` node count includes top-level markdown (e.g. `README.md`), which can
  look like an off-by-one versus a `docs/`-only mental model. Consider noting the
  top-level inclusion in the reindex/status output.
- The retirement engine correctly refuses on `worktree_not_clean` and self-runs a
  strict check with rollback — these behaved well and should be preserved by any
  fix.

## Adversarial Review

- **Scoping field parsing to the Agent Index block could drop legitimate
  frontmatter fields.** Mitigation: keep YAML frontmatter parsing unchanged;
  only stop scanning arbitrary body bullets. Existing docs declare metadata in
  frontmatter or the Agent Index, so coverage is preserved; add tests over the
  current corpus to prove no node loses attributes.
- **Switching evidence-edge resolution to source-relative could break consumers
  that expect repo-root-relative evidence targets.** Mitigation: audit existing
  `evidence`/`supersedes`/`promotes` field usages in the repo (currently few);
  migrate any repo-root-relative values; gate behind tests that assert both a
  `../`-relative and a repo-root-relative form resolve to the same node.
- **Excluding context docs from rewriting can leave stale links after a
  legitimate move.** Mitigation: report-only surfacing means the author is told
  exactly which spans to update; the strict check still catches genuinely
  dangling links, so nothing silently rots.
- **Opt-out rewriting adds a flag surface.** Mitigation: default stays "rewrite
  with full manifest audit"; the exclusion list and self-link guard are always
  on, so the safe behavior needs no flag.

## Testing

- Parser: `decisions.md`-shaped body bullets produce no metadata/field edges.
- Indexer: a `../`-relative `evidence` field in an Agent Index resolves like the
  equivalent markdown link (not dangling).
- Doc-retirer: retiring a spec referenced by `docs/context/decisions.md` and by
  its own replacement leaves the decisions log byte-identical and creates no
  self-link; the apply manifest lists report-only references.
