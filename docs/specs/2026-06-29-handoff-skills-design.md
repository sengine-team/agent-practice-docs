---
kind: spec
status: draft
level: I1
owner: CT
created: 2026-06-29
last_verified: 2026-06-29
---

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Read when:** building or changing the handoff skills (`create-handoff` / `pickup-handoff`) or the `docs/handoff/` session-continuity convention; deciding how a fresh session resumes prior work in a docgraph repo.
- **Do not read when:** you just need to author one handoff by hand (follow `## 2` template) or you want general docgraph retrieval (use `using-docgraph`).
- **Search terms:** handoff, session continuity, pickup, resume, create-handoff, pickup-handoff, next-session prompt, context engineering, drift check, base_commit.
- **Relates to:** `skills/create-handoff/SKILL.md`, `skills/pickup-handoff/SKILL.md`, `skills/doc-retirer/SKILL.md` (archival shape), `skills/using-docgraph/SKILL.md`, the consuming repo's `docgraph.toml` `exclude`.

---

# Handoff Skills — session continuity for docgraph repos

## 1. Motivation

A new agent session starts with an empty context window. Re-deriving "what was I
doing, what's done, what failed, how do I continue" is slow and lossy. The
established fix (across Claude Code / Codex / Copilot tooling) is a **plain-markdown
handoff document** the next session reads to resume — portable because it is just a
file, not a vendor feature. Field-tested principles we adopt:

- **Failed approaches are the highest-value content** ("tried X, didn't work because
  Y" prevents repeating hours of work).
- **Pointers, not duplication** — handoffs bloat fast if they restate what already
  lives in other docs/issues/code. Reference by path; do not copy.
- **Redact secrets** — no API keys / tokens / PII in a handoff.
- **Drift-aware resume** — the resuming session checks what changed in the repo since
  the handoff was written before trusting it.

This spec defines (a) the handoff document convention, (b) its docgraph lifecycle, and
(c) two skills — `create-handoff` (write) and `pickup-handoff` (resume) — that live in
the docgraph-mcp plugin and work in any docgraph repo.

## 2. The handoff document

### 2.1 Location & filename
- Path: `docs/handoff/<YYYY-MM-DD-HHMMSS>-<slug>.md` (repo-root `docs/handoff/`).
- The `YYYY-MM-DD-HHMMSS` prefix is **UTC** (`date -u +%Y-%m-%d-%H%M%S`) and is the
  **single sort key** — lexical sort = chronological, with second precision so
  same-minute handoffs don't tie. `slug` is a short kebab-case topic and is NOT used for
  ordering. The skill must run `date` — never hardcode/guess a timestamp.

### 2.2 Frontmatter (quote string values)
```
---
kind: handoff               # descriptive; valid ONLY because docs/handoff/ is docgraph-excluded (see 4.1)
status: active              # active -> retired (superseded) | abandoned (dropped)
created: "<YYYY-MM-DD>"
created_at: "<YYYY-MM-DDTHH:MM:SSZ>"   # UTC, seconds
owner: "<id>"
branch: "<git branch at write>"
base_commit: "<git HEAD sha at write>"   # anchor for the resume drift-check
supersedes: "<prior handoff filename or empty>"
---
```

### 2.3 Section template (H2s; omit a section only if truly empty)
- `# Handoff — <title>`
- `## Goal` — what the NEXT session should accomplish (the prompt).
- `## Done` — what THIS session completed (terse).
- `## Not yet done` — remaining work, ordered.
- `## Failed approaches` — what was tried + why it failed (most valuable).
- `## Key decisions` — table: `| Decision | Rationale |`.
- `## Current state` — what works / what's broken, with exact errors.
- `## Pointers` — backtick paths to relevant docs/code/commits (see 2.4).
- `## Resume steps` — numbered, with expected outcome per step.
- `## Setup & warnings` — prereqs, env (names only, values redacted), gotchas.

### 2.4 Authoring rules
- **Pointers are backtick code-spans, not markdown links** — e.g. `` `series_engine/x.py` ``,
  not `[x](../x.py)`. Two reasons: backtick mentions are not graph edges (so a handoff never
  emits a `dangling` link, which matters because a stray markdown link would be a
  `blocking_in_strict` CI error), and they read cleanly in any agent.
  **Tradeoff (named explicitly):** backticks opt OUT of docgraph link validation — a moved
  or typo'd pointer rots with no signal. The mitigation is NOT docgraph; it is
  `pickup-handoff`'s existence-check of every `## Pointers` path at resume (§6.4).
- **No duplication** — reference commits/docs/issues; never paste their bodies.
- **Redact secrets** — env var *names* only; never values. This is enforced by a scanner
  gate in `create-handoff` (§5), not by trusting the author.

## 3. Lifecycle

`active` → `retired` (superseded) **or** `abandoned` (dropped). Both terminal states live
in the archive.

- A handoff is born `active` in `docs/handoff/` (normally exactly one active at a time).
- When a successor is written, the predecessor named in the successor's `supersedes:`
  flips `active` → `retired` and is archived (its work has been carried forward). Only the
  **named predecessor** flips — never "all other open" — so a parallel session's active
  handoff is not clobbered (M2).
- A handoff whose work is deliberately dropped without a successor is set `abandoned`
  (explicit, rare) and archived.
- Flipping happens at successor **write time** (`create-handoff`), not at pickup — a
  picked-up handoff stays `active` until its state is actually captured by a successor, so
  an interrupted session keeps its anchor.

## 4. docgraph integration

### 4.1 Live handoffs are EXCLUDED (this dissolves B1)
The consuming repo adds `docs/handoff/**` to `docgraph.toml` `exclude`. Because the live
dir is not indexed, docgraph never parses its frontmatter — so the descriptive
`kind: handoff` / `status: active` (neither a valid docgraph enum) is harmless there, and
none of the indexing costs apply: no `orphan` advisory per handoff, and a stray markdown
link cannot break `--strict` CI. `pickup-handoff` reads the live dir by **filesystem**
glob, not the index, so exclusion costs nothing operationally (there is normally one
active handoff; you never need to `docgraph search` it).

### 4.2 Archived handoffs ARE indexed (searchable history)
On retirement/abandonment a handoff is moved to `docs/_archive/handoff/` and rewritten
with **valid** enums: `kind: archive`, `status: retired` (or a tombstone noting
`abandoned`), plus a `> Retired — superseded by <successor>` line. `docs/_archive/` is
indexed in the consuming repo (agentic-docs-maintainer has no `exclude` over it), so archived
handoffs are real, searchable nodes — the "history is useful" goal — without the live-dir
noise. (Caveat m4: the existing `[infer] "archive/**"` rule does NOT match `_archive/`;
archived handoffs get their kind from the explicit tombstone frontmatter, which is correct.)

### 4.3 Pruning (bounds m3)
Archived handoffs accumulate one node per session. To bound it, `create-handoff` prunes
`docs/_archive/handoff/` on write — keep the most recent N (default 20) and delete older
ones (git history retains them permanently). Deletion, not just archive, is intentional
here: a 3-months-stale handoff has no value the git log doesn't already hold.

## 5. Skill: `create-handoff`

**Purpose:** write a new `active` handoff capturing the current session, roll the
lifecycle forward safely, and land it where the next session will see it.

**Algorithm:**
1. Resolve repo root; ensure `docs/handoff/` and `docs/_archive/handoff/` exist.
2. **Guard:** count `status: active` files in `docs/handoff/`. If > 1, refuse without
   `--force` (parallel-session protection) and list them.
3. Anchors: `ts=$(date -u +%Y-%m-%d-%H%M%S)`, `created=$(date -u +%Y-%m-%d)`,
   `created_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)`, `branch=$(git branch --show-current)`,
   `base=$(git rev-parse HEAD)`.
4. Author the §2.3 template from the session (apply §2.4 rules). Identify the prior
   `active` handoff → set `supersedes:`.
5. Write `docs/handoff/<ts>-<slug>.md` (`status: active`), values quoted.
6. **Secret scan (M5):** run a scanner (gitleaks if present, else a regex pass for common
   key/token/PEM/connection-string patterns) over the new file. On any hit, REFUSE: do not
   stage/commit; report the line to the author to redact.
7. **Retire the named predecessor only (M2):** for the `supersedes:` file (if any),
   `git mv` it to `docs/_archive/handoff/`, set `status: retired`, prepend
   `> Retired — superseded by docs/handoff/<ts>-<slug>.md`, and set `kind: archive`.
   Idempotent: if already archived, skip.
8. **Prune (4.3):** keep newest N=20 in `docs/_archive/handoff/`, `git rm` older.
9. **Land it (M1):** the handoff must exist in the tree the NEXT session will open. Stage the
   handoff DIRS as pathspecs — `git add docs/handoff/ docs/_archive/handoff/` (never
   `git add -A`) — so the commit captures BOTH the new file AND the retired predecessor's
   deletion (step 7 `unlink`s it; staging only the new file would leave the old `active`
   handoff in HEAD → the next session sees two active). Commit on the branch that session
   checks out, and push if it pulls. Pickup is filesystem-based, so it sees an uncommitted
   handoff in the SAME tree, but never one stranded on an unmerged worktree branch — hence the commit.

**Constraints:** committing a single additive doc + the archival move is safe even in a
contested primary tree (scoped paths, not `git add -A`).

## 6. Skill: `pickup-handoff`

**Purpose:** resume the most recent active handoff, drift-aware.

**Algorithm:**
1. Resolve repo root; glob `docs/handoff/*.md`. None → "no handoffs found"; offer the
   newest in `docs/_archive/handoff/` as history.
2. Select: newest by filename (§2.1) with `status: active`. Malformed/unparseable
   frontmatter → **loud warning**, do not silently skip (m2). Multiple active → pick
   newest, warn about the others (parallel sessions).
3. Read the chosen handoff in full.
4. **Drift check (M3 — the real one):**
   - `git rev-parse HEAD` vs `base_commit`. Differ → `git log --oneline <base>..HEAD` and
     `git diff --stat <base>..HEAD`. `base_commit` unreachable (rebase/squash/shallow) →
     warn the anchor is gone, skip the diff.
   - **Existence-check every `## Pointers` path** (`git cat-file -e HEAD:<path>` or
     `test -e`). Report any missing/moved — this is the validation backticks opt out of.
5. Summarize Goal / Current state / Resume steps + the drift delta + any rotted pointers.
6. Continue the work (invoke the skills the Resume steps name).
7. Do NOT flip status (see §3) — the handoff stays `active` until a successor is written.

## 7. Testing / verification
- `create-handoff`: file matches §2.1–2.3; `>1 active` refused without `--force`; secret in
  the draft → refused; named predecessor → `_archive/handoff/` as `kind: archive` /
  `status: retired`; prune keeps ≤N; `docgraph check` shows the live handoff is **not a
  node** (excluded) and the archived one is a `kind: archive` node with zero `dangling` /
  `missing_section`.
- `pickup-handoff`: selects newest active; non-empty drift delta when HEAD≠base; reports a
  deleted `## Pointers` target; loud warning on malformed frontmatter; graceful on
  unreachable `base_commit`.
- Round-trip: create → advance HEAD / delete a pointer → pickup surfaces both.

## 8. Rollout
- **docgraph-mcp:** add `skills/create-handoff/` + `skills/pickup-handoff/` (built into the
  plugin dist; `skills/**` is already docgraph-excluded so the SKILL.md files aren't nodes).
- **Consuming repo (agentic-docs-maintainer):** add `docs/handoff/**` to `docgraph.toml` `exclude`
  (the file currently has no `exclude` key — add one); do NOT exclude `docs/_archive/`
  (archived handoffs stay searchable). Create `docs/handoff/`. Write the first handoff (a
  cleanup next-session prompt).
- Paths (`docs/handoff/`, `docs/_archive/handoff/`) are the documented layout the skills
  assume; a repo with different roots must mirror it (m5).

## Adversarial Review

Red-teamed against docgraph 0.5.4 (the shipping wheel) and both repos' `docgraph.toml`,
verified empirically (`show`/`search`/`check`/`reindex` on scratch repos), 2026-06-29.
The original draft's "index handoffs as `kind: handoff` with an open→done lifecycle"
premise was a **verified blocker**; the spec was revised to the excluded-live /
archived-as-`archive` model below, which dissolves it. Findings and their resolution:

### BLOCKER (resolved)

- **B1 — `kind: handoff` / `status: open|done` are not valid docgraph enums.**
  `docgraph/model.py` defines CLOSED enums: `Kind = {architecture, spec, plan, process,
  research, runbook, archive}` and `Status = {active, draft, partial, built, implemented,
  stale, retired, superseded, abandoned}`. A `kind: handoff` / `status: open` doc coerces
  to `kind=None, status=None` (proven via `docgraph show`; `parse_warnings` are non-blocking
  and surface only in `show`, not `check`). The `[infer]` rule loaded but was a no-op.
  **Resolution:** live handoffs are now **docgraph-excluded** (§4.1), so their descriptive
  `kind: handoff` is never parsed — B1 cannot bite. Archived handoffs use the **valid**
  `kind: archive` / `status: retired` (§4.2). The live status lifecycle uses valid enums
  too (`active` → `retired`/`abandoned`) for skill-side filtering and future-proofing.

### MAJOR (all addressed in the revision)

- **M1 — `mode=git` + isolated-worktree write defeats next-session pickup.** A handoff on an
  unmerged worktree branch isn't in the tree the next `main` session reads. **Resolved:**
  §5.9 — `create-handoff` commits the handoff (scoped paths, not `git add -A`) on the branch
  the next session checks out; pickup is filesystem-based (same-tree, sees uncommitted, never
  cross-worktree).
- **M2 — create-handoff destructive + racy.** **Resolved:** §3/§5 — flip only the *named*
  `supersedes:` predecessor (not "all other open"); refuse on `>1 active` without `--force`;
  archival is idempotent (`git mv`, skip if already archived).
- **M3 — backtick pointers trade loud dangling for silent rot.** **Resolved:** §2.4 names the
  tradeoff; §6.4 makes `pickup-handoff` existence-check every `## Pointers` path — the real
  validation, since docgraph won't do it for backticks.
- **M4 — a stray markdown link breaks `--strict` CI.** **Resolved by exclusion** (§4.1): the
  live dir isn't indexed, so a handoff link can't be a `blocking_in_strict` dangling error.
  (Defense in depth: §2.4 still mandates backtick pointers.)
- **M5 — secret redaction unenforceable + permanent.** **Resolved:** §5.6 — scanner gate
  refuses to stage/commit a handoff containing a detected secret; not reliant on self-redaction.

### MINOR (addressed)
- **m1 — disagreeing clocks.** Resolved: §2.1 — UTC, second precision, filename is the single
  sort key.
- **m2 — malformed frontmatter silently skipped.** Resolved: §2.2 quotes values; §6.2 makes
  unparseable frontmatter a loud warning.
- **m3 — unbounded `_archive/handoff/` growth.** Resolved: §4.3 prune (keep N, delete older;
  git retains history).
- **m4 — `archive/**` infer doesn't match `_archive/`.** Resolved: §4.2 notes archived
  handoffs rely on explicit tombstone frontmatter, not the infer rule.
- **m5 — non-uniform cross-repo assumptions.** Resolved/named: §8 documents the required
  `docs/handoff/` + `docs/_archive/handoff/` layout as a precondition.

### Residual risk
- Pruned archived handoffs are recoverable only via git history (acceptable — they are
  point-in-time ops notes).
- The secret scanner is best-effort (regex/gitleaks); a novel secret format can slip — the
  human must still review before pushing.
- `create-handoff` committing in a contested primary tree relies on scoped `git add <paths>`
  discipline; the skill must never fall back to `git add -A`.
