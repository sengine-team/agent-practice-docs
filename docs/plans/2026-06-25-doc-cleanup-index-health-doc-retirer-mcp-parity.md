---
Status: active
Owner: CT
Created: 2026-06-25
Last verified: 2026-06-25
Supersedes: N/A
Promotes to: N/A
Disposition: Revised parallel implementation plan for DB-backed index health, safe cleanup, doc-retirer, canonical MCP APIs, and skills packaging.
---

# Doc Cleanup, Index Health, Doc-Retirer, and MCP Parity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the docgraph cleanup/retirement system quickly with canonical APIs, safe mutation, and parallel workers in isolated git worktrees.

**Architecture:** First land a foundation branch with shared APIs: `exclude=` discovery, read-only DB baseline loading, plan identity, path safety, transaction manifests, and reference scanning. Then run independent service workers for index health, cleanup, doc-retirer, and plugin docs. Finally run CLI and MCP adapter workers in parallel after service branches are merged.

**Tech Stack:** Python 3.12, Typer, FastMCP, SQLite FTS5, git worktrees, pytest, ruff, basedpyright, docgraph check.

---

## Compatibility Posture

No legacy compatibility is a release constraint for this feature.

- Canonical CLI and MCP behavior is the release contract.
- Non-canonical MCP names are removed or ignored; do not build aliases.
- Canonical `docgraph_reindex` is lexical by default.
- Canonical governance/read paths (`status`, `check`, `index-health`, `context-init` dry-run, `cleanup` dry-run, `doc-retirer plan`) must not import `torch`, `sentence_transformers`, spawn the semantic daemon, or touch CUDA.
- Search can remain semantic-capable by explicit policy, but the plan does not use search for health/cleanup/retirement decisions.

## `exclude=` API Decision

Fix the API. Add `exclude=` to `discover_docs`.

Current API:

```python
def discover_docs(
    repo_root: Path,
    roots: list[str],
    mode: str = "git",
    include: list[str] | None = None,
    include_untracked: bool = False,
) -> list[Path]:
```

Why `extra_excludes` exists: it distinguishes caller-supplied excludes from built-in `DEFAULT_EXCLUDES`. That is useful internally, but it is an awkward public surface and caused the wrong plan snippet.

New API:

```python
def discover_docs(
    repo_root: Path,
    roots: list[str],
    mode: str = "git",
    include: list[str] | None = None,
    include_untracked: bool = False,
    exclude: list[str] | None = None,
) -> list[Path]:
    caller_excludes = exclude
```

Implementation rule:

- New code uses `exclude=`.
- Existing internal callers are migrated in the foundation branch.
- `extra_excludes` is removed from the function signature.

## Orchestrator Setup

Current orchestrator:

- Path: `/workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/docgraph-migration-hardening`
- Branch: `docgraph-embedder-daemon`
- Current HEAD when this plan was written: `3eed28d5d479f1a50e8c4070759c0765961df1cc`

Before creating worker worktrees:

- [ ] Review and stage only intended orchestrator docs/scaffold changes.
- [ ] Commit the approved spec and plan in the orchestrator.
- [ ] Capture `BASE_SHA=$(git rev-parse HEAD)`.
- [ ] Create every worker from `BASE_SHA`, not from a dirty branch name.

Commands:

```bash
git status --short --branch
git add DOCGRAPH.md docs/specs/2026-06-25-doc-cleanup-index-health-mcp-parity.md docs/plans/2026-06-25-doc-cleanup-index-health-doc-retirer-mcp-parity.md
git commit -m "docs: plan doc cleanup and retirement workflow"
BASE_SHA=$(git rev-parse HEAD)
printf '%s\n' "$BASE_SHA"
```

If other uncommitted implementation changes are intended to be part of the base, stage them explicitly and list them in the commit. Do not use broad `git add .`.

## Worktree Layout

Create sibling worktrees under the repo-local convention:

```bash
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/dg-docops-foundation -b dg-docops-foundation "$BASE_SHA"
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/dg-index-health -b dg-index-health "$BASE_SHA"
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/dg-ref-cleanup -b dg-ref-cleanup "$BASE_SHA"
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/dg-doc-retirer -b dg-doc-retirer "$BASE_SHA"
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/dg-skills-packaging -b dg-skills-packaging "$BASE_SHA"
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/dg-cli-adapter -b dg-cli-adapter "$BASE_SHA"
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/dg-mcp-adapter -b dg-mcp-adapter "$BASE_SHA"
```

Do not run `git fetch --all`. This is local branch orchestration.

## Merge Waves

Wave 0, serial:

1. `dg-docops-foundation`

Wave 1, parallel after foundation merges:

1. `dg-index-health`
2. `dg-ref-cleanup`
3. `dg-doc-retirer`
4. `dg-skills-packaging`

Wave 2, parallel after Wave 1 merges:

1. `dg-cli-adapter`
2. `dg-mcp-adapter`

Final wave:

1. integration hardening in orchestrator

Rebase command before each merge:

```bash
git -C /path/to/worker rebase docgraph-embedder-daemon
```

Merge command from orchestrator:

```bash
git merge --no-ff <worker-branch> -m "merge: <worker-branch>"
```

Per-branch pre-merge gate:

```bash
uv run pytest -q <task-specific-tests>
make format-check
make typecheck
```

Use exact `git add` paths listed in each task. Abort if `git status --short` shows unrelated paths.

## Task 0: Foundation APIs

**Worker:** `dg-docops-foundation`

**Purpose:** Create the shared primitives so later branches do not duplicate safety or drift logic.

**Files:**

- Modify: `src/docgraph/discover.py`
- Modify: `src/docgraph/indexer.py`
- Create: `src/docgraph/db_baseline.py`
- Create: `src/docgraph/plan_identity.py`
- Create: `src/docgraph/path_safety.py`
- Create: `src/docgraph/refactor_refs.py`
- Create: `src/docgraph/operation_txn.py`
- Modify/Test: `tests/test_discover.py`
- Create/Test: `tests/test_db_baseline.py`
- Create/Test: `tests/test_plan_identity.py`
- Create/Test: `tests/test_path_safety.py`
- Create/Test: `tests/test_refactor_refs.py`
- Create/Test: `tests/test_operation_txn.py`

Required behavior:

- `discover_docs(..., exclude=...)` works and all internal callers use `exclude=`.
- Passing `extra_excludes=` raises Python's normal unexpected-keyword
  `TypeError`.
- `read_db_baseline(db_path)` opens SQLite in read-only URI mode and never instantiates an index backend.
- Missing DB, corrupt DB, missing `docs` table, and empty `docs` table report `available=False`.
- `plan_id` includes repo root, git HEAD, config fingerprint, DB baseline identity, candidate filters, operations, destinations, and write-set fingerprints.
- Path safety rejects absolute paths, `..`, symlinked source files, symlinked destination parents, and symlinked `.docgraph/operations`.
- Reference scanner returns occurrences with source path, byte span, raw target, resolved repo path, target kind, and replacement text relative to the source file.
- Transaction manifest captures inverse operations, preimage hashes, backup paths, phase, rollback result, and manual recovery note.

Required tests:

```bash
uv run pytest -q tests/test_discover.py tests/test_db_baseline.py tests/test_plan_identity.py tests/test_path_safety.py tests/test_refactor_refs.py tests/test_operation_txn.py
make format-check
make typecheck
```

Commit:

```bash
git add src/docgraph/discover.py src/docgraph/indexer.py src/docgraph/db_baseline.py src/docgraph/plan_identity.py src/docgraph/path_safety.py src/docgraph/refactor_refs.py src/docgraph/operation_txn.py tests/test_discover.py tests/test_db_baseline.py tests/test_plan_identity.py tests/test_path_safety.py tests/test_refactor_refs.py tests/test_operation_txn.py
git commit -m "feat: add doc operation foundation APIs"
```

## Task 1: Index Health Service

**Worker:** `dg-index-health`

**Base:** Rebase onto orchestrator after `dg-docops-foundation` merges.

**Files:**

- Create: `src/docgraph/index_health.py`
- Create/Test: `tests/test_index_health.py`

Required behavior:

- `build_index_health(repo, config, db_path)` compares DB baseline paths to current `discover_docs(..., exclude=config.exclude)`.
- It reports `missing_from_files`, `new_unindexed`, `misplaced_superpowers_doc`, lifecycle candidates, stale report-only findings, inbound-reference findings, and legacy-unverified findings.
- It never calls `build_index`.
- It treats absent/corrupt/missing-table/empty DB as unavailable for missing-doc detection.
- It includes DB baseline identity in the report.

Critical tests:

- Seed a real FTS `docs` table with `docs/missing.md`, delete the file, run health, assert `missing_from_files=1`.
- Empty DB returns `missing_detection="unavailable"`.
- Monkeypatch `docgraph.indexer.build_index` to raise and prove health still works.
- Subprocess fake `torch.py` and `sentence_transformers.py` fail on import; CLI/MCP health code paths must not import them.

Required tests:

```bash
uv run pytest -q tests/test_index_health.py
make format-check
make typecheck
```

Commit:

```bash
git add src/docgraph/index_health.py tests/test_index_health.py
git commit -m "feat: add DB-backed index health service"
```

## Task 2: Mechanical Cleanup Service

**Worker:** `dg-ref-cleanup`

**Base:** Rebase onto orchestrator after `dg-docops-foundation` merges.

**Files:**

- Create: `src/docgraph/cleanup.py`
- Create/Test: `tests/test_cleanup.py`

Required behavior:

- Cleanup only moves `docs/superpowers/plans/**` to `docs/plans/**` and `docs/superpowers/specs/**` to `docs/specs/**`.
- Cleanup never retires, tombstones, or deletes lifecycle content.
- Existing destinations block by default, including byte-identical destinations.
- If dedupe is ever wanted, it must be a separate explicit operation; do not implement it in this fast path.
- Planning detects lifecycle candidates and returns `queued_doc_retirements`.
- Apply requires reviewed plan input or persisted plan file, `plan_id`, and confirmation.
- Apply validates the full write set, writes an inverse manifest, rewrites via temp files and `os.replace`, moves files, runs lexical reindex and strict check, and rolls back on failure.
- Apply refuses changed HEAD/config/DB baseline/candidates/write-set files.

Critical tests:

- Dry-run for `docs/superpowers/plans/a.md` proposes `docs/plans/a.md`.
- Non-interactive apply without confirmation fails.
- Apply with stale plan ID fails after any source/ref file changes.
- Symlink source to inside repo, symlink source to outside repo, symlink destination parent, symlink manifest path all fail.
- Destination collision always fails.
- Relative references from sibling dirs are rewritten to correct relative paths.
- Forced strict-check failure rolls back both rewritten references and moves.

Required tests:

```bash
uv run pytest -q tests/test_cleanup.py tests/test_refactor_refs.py tests/test_operation_txn.py
make format-check
make typecheck
```

Commit:

```bash
git add src/docgraph/cleanup.py tests/test_cleanup.py
git commit -m "feat: add transactional mechanical doc cleanup"
```

## Task 3: Doc-Retirer Service

**Worker:** `dg-doc-retirer`

**Base:** Rebase onto orchestrator after `dg-docops-foundation` merges. Rebase again after `dg-index-health` and `dg-ref-cleanup` merge.

**Files:**

- Create: `src/docgraph/doc_retire.py`
- Create/Test: `tests/test_doc_retire.py`

Required behavior:

- `doc-retirer plan` is read-only and must capture index health before any rebuild.
- It includes missing DB-only docs from index health.
- It implements the full retention matrix:
  - `keep_current`
  - `move_only`
  - `retire_keep_file`
  - `retire_with_decision`
  - `delete_after_retirement`
  - `defer`
  - `requires_owner_decision`
- It answers "what do we keep?" with concrete retained knowledge fields.
- It detects inbound references via the shared reference scanner.
- It blocks deletion while unrewritable references remain.
- Spec policy implements the safety gates formerly covered by `spec-retirer`:
  metadata, `## Adversarial Review`, evidence promotion, residual intent
  handling, clean isolated worktree requirement, tombstone/decision manifest.
- Apply implements status/tombstone writes, `docs/context/decisions.md` append when required, reference updates, transaction rollback, lexical reindex, and strict check.
- Apply requires `apply`, `confirm`, and reviewed `plan_id` in MCP; CLI requires `--plan-id` plus prompt or `--yes`.

Critical tests:

- Implemented spec without `## Adversarial Review` is blocked.
- Implemented spec with review but no replacement evidence is `requires_owner_decision`.
- Superseded non-spec with replacement and no inbound references can become `delete_after_retirement`.
- Inbound reference from `docs/context/current-state.md` is listed and blocks deletion until rewrite target exists.
- Stale docs are report-only unless `include_stale=True`.
- Apply with changed HEAD/config/DB/write-set refuses.
- Forced strict-check failure rolls back tombstone/decision/reference writes.

Required tests:

```bash
uv run pytest -q tests/test_doc_retire.py tests/test_index_health.py tests/test_refactor_refs.py tests/test_operation_txn.py
make format-check
make typecheck
```

Commit:

```bash
git add src/docgraph/doc_retire.py tests/test_doc_retire.py
git commit -m "feat: add doc-retirer service"
```

## Task 4: Skills and Governance Docs

**Worker:** `dg-skills-packaging`

**Base:** Rebase onto orchestrator after `dg-docops-foundation` merges. Rebase again after service interfaces settle if tool names change.

**Files:**

- Create: `skills/doc-cleanup/SKILL.md`
- Create: `skills/doc-retirer/SKILL.md`
- Modify: `skills/using-docgraph/SKILL.md`
- Delete: `skills/spec-retirer/SKILL.md`
- Modify: `skills/doc-migrator/SKILL.md`
- Modify: `skills/superpowers-adapter/SKILL.md`
- Modify: `docs/process/spec-lifecycle.md`
- Modify: `src/docgraph/scaffold.py`
- Modify: `scripts/validate_plugin_artifacts.py`
- Modify/Test: `tests/test_skills_present.py`
- Modify/Test: `tests/test_plugin_packaging.py`
- Modify/Test: `tests/test_install_packaging.py`

Required behavior:

- `doc-cleanup` routes only mechanical cleanup.
- `doc-retirer` routes retirement/deletion/tombstone/"what do we keep" work.
- `spec-retirer` is removed from the public skill set; `doc-retirer` owns the
  `kind=spec` policy profile.
- Generated `DOCGRAPH.md` names canonical `doc-retirer` and `doc-cleanup`.
- Plugin validation requires `doc-cleanup`, `doc-retirer`, and `using-docgraph`.

Required tests:

```bash
uv run pytest -q tests/test_skills_present.py tests/test_plugin_packaging.py tests/test_install_packaging.py tests/test_scaffold.py
uv run python scripts/validate_plugin_artifacts.py
make format-check
make typecheck
```

Commit:

```bash
git add skills/doc-cleanup/SKILL.md skills/doc-retirer/SKILL.md skills/spec-retirer/SKILL.md skills/using-docgraph/SKILL.md skills/doc-migrator/SKILL.md skills/superpowers-adapter/SKILL.md docs/process/spec-lifecycle.md src/docgraph/scaffold.py scripts/validate_plugin_artifacts.py tests/test_skills_present.py tests/test_plugin_packaging.py tests/test_install_packaging.py tests/test_scaffold.py
git commit -m "feat: add doc cleanup and doc-retirer skills"
```

## Task 5: CLI Adapter

**Worker:** `dg-cli-adapter`

**Base:** Rebase onto orchestrator after Tasks 1, 2, and 3 merge.

**Files:**

- Modify: `src/docgraph/cli.py`
- Modify/Test: `tests/test_cli.py`

Required canonical CLI:

- `docgraph index-health --repo PATH --json --types TYPE --include-clean`
- `docgraph cleanup --repo PATH --json --types TYPE --only PATH --dry-run --apply --plan-id PLAN_ID --yes`
- `docgraph doc-retirer plan --repo PATH --json --types TYPE --only PATH --include-stale`
- `docgraph doc-retirer apply --repo PATH --json --plan-id PLAN_ID --yes`
- `docgraph reindex --health`

Required behavior:

- `reindex --health` captures DB baseline before rebuild.
- `index-health`, `cleanup` dry-run, and `doc-retirer plan` do not import semantic deps.
- Interactive prompt is allowed for TTY, but non-interactive apply without `--yes` fails.
- CLI resolves repo through the shared resolver before plan ID computation.

Critical tests:

- Production `reindex --health` order test: build index, delete file, run command, health reports missing before DB rebuild.
- Fake `torch.py` / `sentence_transformers.py` subprocess trap for governance read paths.
- Apply without `--yes` in non-interactive runner fails.
- `--only ../x` and absolute `--only` fail.

Required tests:

```bash
uv run pytest -q tests/test_cli.py tests/test_index_health.py tests/test_cleanup.py tests/test_doc_retire.py
make format-check
make typecheck
```

Commit:

```bash
git add src/docgraph/cli.py tests/test_cli.py
git commit -m "feat: add doc operation CLI commands"
```

## Task 6: MCP Adapter

**Worker:** `dg-mcp-adapter`

**Base:** Rebase onto orchestrator after Tasks 1, 2, and 3 merge.

**Files:**

- Modify: `src/docgraph/server.py`
- Modify/Test: `tests/test_server.py`

Canonical MCP tools:

- `docgraph_search`
- `docgraph_neighbors`
- `docgraph_show`
- `docgraph_graph`
- `docgraph_status`
- `docgraph_context_init`
- `docgraph_reindex`
- `docgraph_check`
- `docgraph_migrate_plan`
- `docgraph_index_health`
- `docgraph_cleanup`
- `docgraph_doc_retirer_plan`
- `docgraph_doc_retirer_apply`
- `docgraph_semantic_daemon_status`
- `docgraph_semantic_daemon_stop`
- `docgraph_semantic_daemon_kill`

No legacy preservation requirement:

- Tests assert the canonical set and canonical schemas.
- If old exact-set tests fail, update them to canonical expectations and remove
  non-canonical tool registrations.

Critical design rule:

- `docgraph_index_health` and `docgraph_reindex(health=True)` must capture health before `LazyTools.get()` can call `build_index`.

Required `docgraph_check` behavior:

- Supports `strict`, `advisory`, `summary`, `types`, `limit`, `baseline`.
- Baseline updates require `apply=True`, `confirm=True`, and repo-relative path under `.docgraph/`.
- Arbitrary `output` paths are not supported through MCP.

Critical tests:

- `mcp.list_tools()` includes every canonical tool above.
- `mcp.call_tool("docgraph_index_health", {"repo": repo})` in a cold server reports missing DB rows and fails if `build_index` is called first.
- Explicit repo, env repo, and no repo resolution tests exist for canonical tools.
- Canonical status remains lexical after semantic-capable search or reindex calls.
- Mutating MCP tools require `apply=True`, `confirm=True`, and `plan_id`.
- `docgraph_graph(format="json")` returns structured JSON content, not a JSON string.

Required tests:

```bash
uv run pytest -q tests/test_server.py tests/test_index_health.py tests/test_cleanup.py tests/test_doc_retire.py
make format-check
make typecheck
```

Commit:

```bash
git add src/docgraph/server.py tests/test_server.py
git commit -m "feat: add canonical docgraph MCP tools"
```

## Final Integration

Run after all worker branches merge into orchestrator:

```bash
git status --short --branch
uv run pytest -q tests/test_discover.py tests/test_db_baseline.py tests/test_plan_identity.py tests/test_path_safety.py tests/test_refactor_refs.py tests/test_operation_txn.py
uv run pytest -q tests/test_index_health.py tests/test_cleanup.py tests/test_doc_retire.py
uv run pytest -q tests/test_cli.py tests/test_server.py
uv run pytest -q
make pre-commit-check
make plugin-check
make release-check
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph check --strict --repo .
```

GPU/process inspection for any semantic live smoke:

```bash
if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi; else echo "nvidia-smi unavailable"; fi
ps -ef | rg 'docgraph|embed_daemon' || true
```

Expected final report:

- exact worker branches and merge order,
- exact commands and results,
- Critical/High/Important findings first,
- advisory-only docgraph findings separately,
- release-ready yes/no,
- final commit SHA,
- confirmation that nothing was pushed.

## Subagent Prompt Template

Each worker receives this shape:

```text
Worktree: <absolute path>
Branch: <branch>
Base: <base SHA or current orchestrator branch after rebase>

You are not alone in this repo. Do not revert unrelated edits. Own only the files listed in your task.

Use TDD:
1. Write failing tests for the task requirements.
2. Run the exact targeted test command and confirm failure.
3. Implement only the assigned files.
4. Run targeted tests, make format-check, and make typecheck.
5. Commit only the listed files with the specified commit message.

Return:
STATUS: DONE | DONE_WITH_CONCERNS | BLOCKED
SUMMARY:
TESTS:
COMMIT:
CHANGED_FILES:
```

## Remaining Risks To Attack After Revision

- The transaction engine is the security-critical component; it needs a fresh adversarial review before adapters merge.
- `doc-retirer apply` should start conservative: allow `retire_keep_file` and `retire_with_decision` first, and enable physical deletion only after rollback/reference tests are strong.
- Canonical search semantic policy should be stated in `DOCGRAPH.md` before release.
