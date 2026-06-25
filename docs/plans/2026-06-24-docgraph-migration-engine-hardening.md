# Docgraph Migration Engine Hardening Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** C1
- **Owner:** docgraph
- **Last_Verified:** 2026-06-25
- **Search_Terms:** migration engine, dogfooding, structured issue output, repo-root resolution, dry-run planning, CLI MCP parity

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the docgraph engine defects exposed by the failed agentic-docs-maintainer migration attempt, dogfooding every change in the `docgraph-mcp` repo before using it on agentic-docs-maintainer.

**Architecture:** Keep the indexer/checker core small and deterministic. Add structured issue output and reusable issue summaries first, then make CLI and MCP share the same repo-root resolution, issue filtering, and report shape. Add migration ergonomics as read-only planning/dry-run surfaces before any writer is introduced.

**Tech Stack:** Python, Typer, FastMCP, Pydantic/dataclasses, pytest, uv, ruff, basedpyright.

---

## Attack Summary

The original punch list was directionally right, but incomplete and slightly misclassified in a few places:

| Finding | Verdict | Evidence | Fix direction |
|---|---|---|---|
| MCP repo root wrong | True | `docgraph.server.main()` hardcodes `build_server(Path("."))`; MCP tools have no `repo` parameter. | Add shared repo resolver, CLI `docgraph-mcp --repo`, env fallback, and optional per-tool `repo`. |
| CLI lacks structured check output | True | `cli.check()` prints only text lines. | Add `--json`, `--summary`, `--types`, stable issue IDs. |
| Advisory output confusing | True | `--advisory` exits 0 but still prints `ERROR ...`. | Add mode-aware presentation and structured `would_block_strict` fields. |
| Baseline support missing | True | Checker can only report current issues. | Add baseline read/write and “new/resolved/known” classification. |
| MCP and CLI not equivalent | True | CLI accepts `--repo`; MCP does not. | Route both through shared loading/report helpers. |
| Migration filtering weak | True | `list_issues()` accepts types, but CLI has no `--types`; MCP failed before filtering. | Expose filters in CLI/MCP and summaries. |
| Process docs missing | Misclassified | Docs exist in `docgraph-mcp/docs/process`, but plugin cache includes only skills. Target repos may not have process docs. | Package process references in plugin or make skill references resolvable/fallback-safe. |
| `legacy_unverified` mismatch | True | Code requires inferred + live + stale; process doc says any pre-migration doc without declared status. | Align rule with policy and expose it in tests. |
| Large output not resumable | True | No `--output`, `--limit`, or stable IDs. | Add output path and limit controls. |
| No first-class migration command | True | Workflow lives only in skills/runbooks. | Add read-only `migrate-docs plan` command first. |
| Spec retirement missing-section too noisy | True | `missing_section` applies to every inferred `kind=spec`, including archived/dead docs. | Make required sections lifecycle-aware and severity-aware. |
| Orphan rules too noisy | True | Hardcoded orphan exemption only `README.md`. | Add configurable orphan exemptions and sensible defaults. |
| Exclude globs do not work | Missing from original | `discover._excluded()` checks path parts, so `exclude = ["docs/_archive/**"]` does not match. | Implement glob include/exclude semantics from existing design spec. |
| `include` config unused | Missing from original | `Config.include` exists but `discover_docs()` ignores it. | Wire include patterns into discovery. |
| `get_doc` can read non-indexed markdown under roots | Missing from original | `Tools.get_doc()` reads `safe` when `include_body=True` even if node is null. | Return body only for indexed markdown nodes. |
| MCP `status()` imports semantic stack unnecessarily | Missing from original | `Tools.status()` imports `HybridBackend`, `_embed`, and `torch` probes. | Report backend via backend metadata without loading semantic dependencies. |
| Lexical CLI commands still load semantic model | Missing from original | `indexer.build_index(..., semantic=False)` imports `docgraph.embed`, and `embed.py` calls `_load()` at import time; dogfood `status`/`check` hit CUDA OOM before falling back. | Make semantic loading lazy and side-effect free unless hybrid indexing/search actually needs embeddings. |
| Metadata parsing is incomplete | Plan attack finding | `_parse_agent_index()` turns `Last verified` into key `last`, YAML metadata blocks are ignored, and `missing_frontmatter` only searches for literal `**Status:**` / `**Last verified:**`. | Normalize multi-word Agent Index keys, parse YAML metadata, and make touched-doc enforcement use parsed metadata instead of string search. |
| The first version of this plan had non-failing tests | Plan attack finding | Patching `docgraph.embed._load` after importing `docgraph.embed` cannot prove import-time loading is gone, because the import already triggered `_load()`. | Use fresh subprocess tests with a fake `sentence_transformers`/`torch` path or `-X importtime`-style module-presence assertions. |
| The first version of this plan had contradictory orphan config | Plan attack finding | It proposed `orphan_advisory_roots` while also expecting context/runbook docs not to emit orphan issues. Orphans are already advisory. | Use explicit `orphan_exclude` / `orphan_exempt` globs for suppression; do not add an advisory-root concept. |
| Dogfood could pass while workflow checks stay disabled | Plan attack finding | Current `docgraph.toml` has only `schema_version`, `roots`, `mode`, `convention`, and `freshness_days`; no `[workflow]`. | Task 9 must enable workflow checks and update docgraph's own active specs/process docs enough for strict dogfood to mean something. |

## Dogfood Scope

All implementation and validation happens in `/workspaces/agentic-docs-maintainer/docgraph-mcp`.

Before implementation, create or use an isolated worktree for `docgraph-mcp`.
Do not execute this plan from a dirty checkout. The plan document itself may be
committed first or carried into the worktree deliberately, but implementation
edits must not mix with unrelated local files.

Do not run the new migration workflow against `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer` until:

- `uv run pytest -q` passes in `docgraph-mcp`.
- `uv run ruff check .` passes in `docgraph-mcp`.
- `uv run basedpyright` passes in `docgraph-mcp`.
- `uv run docgraph check --strict --repo .` passes in `docgraph-mcp`.
- `uv run docgraph check --json --summary --repo .` returns parseable JSON in `docgraph-mcp`.
- The generated MCP manifest smoke test can call `status(repo=<docgraph-mcp>)` and `list_issues_tool(repo=<docgraph-mcp>)`.

## File Map

| File | Action | Responsibility |
|---|---|---|
| `src/docgraph/issues.py` | Create | Structured issue model, summary, JSON serialization, baseline diffing. |
| `src/docgraph/checks.py` | Modify | Produce structured issues with rule IDs, target paths, lifecycle-aware severities. |
| `src/docgraph/cli.py` | Modify | Add `check --json --summary --types --output --limit --baseline --update-baseline`; add `migrate-docs plan`. |
| `src/docgraph/server.py` | Modify | Add shared repo resolution, optional `repo` arguments, per-repo tool cache, structured issue output. |
| `src/docgraph/repo.py` | Create | Resolve repo roots from explicit path, env, cwd ancestors; produce clear errors. |
| `src/docgraph/discover.py` | Modify | Implement include/exclude glob semantics and markdown ignore marker. |
| `src/docgraph/embed.py` | Modify | Remove import-time model load; load lazily only when semantic mode is requested. |
| `src/docgraph/parse.py` | Modify | Parse YAML metadata and normalize multi-word Agent Index keys. |
| `src/docgraph/config.py` | Modify | Add check config, reference to include/exclude defaults, baseline path. |
| `src/docgraph/migrate.py` | Create | Read-only ledger parser and migration plan generator. |
| `scripts/build_plugin.py` | Modify | Include process docs or generated reference resources in plugin payload. |
| `scripts/validate_plugin_artifacts.py` | Modify | Validate process docs / resolvable skill references. |
| `docs/process/*.md` | Modify if needed | Keep policy aligned with checker behavior. |
| `docgraph.toml` | Modify | Dogfood repo-wide discovery and check defaults in docgraph itself. |
| `tests/test_cli.py` | Modify | CLI structured check, summary, baseline, output path tests. |
| `tests/test_server.py` | Modify | MCP repo param/root resolution/status/list issues tests. |
| `tests/test_discover.py` | Modify | Include/exclude globs and ignore marker tests. |
| `tests/test_parse.py` | Modify | YAML metadata and multi-word Agent Index key tests. |
| `tests/test_embed.py` | Modify | Lazy semantic loading tests. |
| `tests/test_workflow_checks.py` | Modify | Legacy-unverified and lifecycle-aware required-section tests. |
| `tests/test_migrate.py` | Create | Ledger parsing and dry-run migration plan tests. |
| `tests/test_plugin_packaging.py` | Modify | Plugin payload includes or resolves process docs. |

---

## Task 0: Lexical Mode Must Not Load Semantic Models

**Files:**
- Modify: `src/docgraph/embed.py`
- Modify: `src/docgraph/indexer.py`
- Modify: `tests/test_embed.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/test_server.py`

- [ ] **Step 1: Write failing tests for side-effect-free lexical checks**

Add a fresh-process test that proves lexical commands do not import semantic
dependencies. Do not patch `docgraph.embed._load` after importing
`docgraph.embed`; that is too late. Use a subprocess with a fake module path
containing `sentence_transformers.py` and `torch.py` files that raise at import,
then run:

```python
code = (
    "from typer.testing import CliRunner; "
    "from docgraph.cli import app; "
    "import sys; "
    "res = CliRunner().invoke(app, ['check', '--repo', sys.argv[1]]); "
    "print(res.exit_code); "
    "print('sentence_transformers' in sys.modules); "
    "print('torch' in sys.modules)"
)
```

Assert exit code `0`, `sentence_transformers` is `False`, and `torch` is
`False`. Add a server test that calls `build_tools(repo)` with semantic
disabled and then `tools.status()`, asserting semantic modules were not imported.

- [ ] **Step 2: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_cli.py::test_check_lexical_mode_does_not_load_embedder tests/test_server.py::test_status_does_not_load_embedder_for_lexical_backend -q
```

Expected: fails because `build_index(..., semantic=False)` still imports
`docgraph.embed`, and `docgraph.embed` triggers `_load()` at import time.

- [ ] **Step 3: Remove import-time `_load()`**

Delete the import-time call in `embed.py`. Add:

- `ensure_loaded() -> bool`
- `is_available(load: bool = False) -> bool`

`is_available(load=False)` must only report current availability without importing torch or loading a model. `ensure_loaded()` is the only path that may import torch/sentence-transformers and attempt model load.

- [ ] **Step 4: Update hybrid selection**

In `indexer.build_index()`:

- If `semantic` is false, do not import `docgraph.embed`.
- If `semantic` is true, call a small helper that imports `docgraph.embed` and runs `ensure_loaded()`.
- Fall back to `SqliteFtsBackend` when `ensure_loaded()` returns false.

- [ ] **Step 5: Update embedding callers**

In `embed_documents()` and `embed_query()`, call `ensure_loaded()` before checking `current_model()`.

- [ ] **Step 6: Verify GREEN**

Run:

```bash
uv run pytest tests/test_embed.py tests/test_cli.py::test_check_uses_lexical_backend_not_embedder tests/test_server.py -q
uv run python -c "import sys; import docgraph.cli; print('sentence_transformers' in sys.modules, 'torch' in sys.modules)"
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph check --strict --repo .
```

Expected: no Hugging Face weight-loading progress bar appears for lexical checks.

- [ ] **Step 7: Commit**

```bash
git add src/docgraph/embed.py src/docgraph/indexer.py tests/test_embed.py tests/test_cli.py tests/test_server.py
git commit -m "fix(embed): avoid semantic model load in lexical mode"
```

---

## Task 1: Structured Issues And JSON Check Output

**Files:**
- Create: `src/docgraph/issues.py`
- Modify: `src/docgraph/checks.py`
- Modify: `src/docgraph/cli.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/test_checks.py`

- [ ] **Step 1: Write failing tests for JSON check output**

Add tests that create a repo with a dangling link and assert:

```python
result = runner.invoke(app, ["check", "--json", "--repo", str(tmp_path)])
assert result.exit_code == 0
data = json.loads(result.output)
assert data["summary"]["by_type"]["dangling"] == 1
assert data["summary"]["would_block_strict"] is True
issue = data["issues"][0]
assert issue["type"] == "dangling"
assert issue["severity"] == "error"
assert issue["rule"] == "links.dangling"
assert issue["id"]
```

- [ ] **Step 2: Run the targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_cli.py::test_check_json_reports_structured_issues -q
```

Expected: fails because `--json` does not exist.

- [ ] **Step 3: Implement `src/docgraph/issues.py`**

Add an `Issue` model with:

- `type: str`
- `path: str`
- `detail: str`
- `line: int | None`
- `severity: Literal["error", "warning", "advisory"]`
- `target: str | None`
- `raw_target: str | None`
- `rule: str = "general"`

Add helpers:

- `make_issue_id(issue) -> str`, stable SHA-1 over `rule`, `type`, `path`,
  `line`, `target`, and `raw_target`. Do not include free-text `detail`; wording
  edits must not invalidate baselines.
- `issue_to_json(issue) -> dict[str, object]`.
- `summarize_issues(issues) -> dict[str, object]`.

`issue_to_json()` adds the computed `id`; the core `Issue` object does not store
an eagerly supplied `id`, so constructors stay simple and deterministic.

- [ ] **Step 4: Update `checks.py` to populate structured fields**

Keep existing public `list_issues()` behavior, but import the new `Issue` class and populate `rule`, `target`, and `raw_target` for dangling and convention-edge issues.

- [ ] **Step 5: Add `check --json`, `--summary`, `--types`, `--output`, `--limit`**

CLI behavior:

- Text mode remains default.
- JSON mode prints one JSON object.
- `--summary` includes summary in JSON and prints only counts in text mode.
- `--types dangling --types missing_section` filters issue types.
- `--output path` writes the full report to a file and prints the same report unless `--summary` is text mode.
- `--limit N` limits displayed issues but not summary counts.

- [ ] **Step 6: Verify GREEN**

Run:

```bash
uv run pytest tests/test_cli.py tests/test_checks.py -q
```

- [ ] **Step 7: Commit**

```bash
git add src/docgraph/issues.py src/docgraph/checks.py src/docgraph/cli.py tests/test_cli.py tests/test_checks.py
git commit -m "feat(check): add structured issue reports"
```

---

## Task 2: Baseline And Advisory-Mode Semantics

**Files:**
- Modify: `src/docgraph/issues.py`
- Modify: `src/docgraph/cli.py`
- Modify: `tests/test_cli.py`
- Modify: `README.md`

- [ ] **Step 1: Write failing tests for baseline diffing**

Test flow:

1. Create a repo with one dangling issue.
2. Run `check --json --update-baseline .docgraph/issues-baseline.json`.
3. Add a second dangling issue.
4. Run `check --json --baseline .docgraph/issues-baseline.json`.
5. Assert one known issue and one new issue.

Expected JSON shape:

```json
{
  "summary": {
    "baseline": {"known": 1, "new": 1, "resolved": 0}
  }
}
```

- [ ] **Step 2: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_cli.py::test_check_baseline_classifies_known_and_new_issues -q
```

Expected: fails because baseline flags do not exist.

- [ ] **Step 3: Implement baseline helpers**

In `issues.py`, add:

- `load_baseline(path) -> dict[str, BaselineIssue]`
- `write_baseline(path, issues) -> None`
- `classify_baseline(issues, baseline) -> BaselineDiff`

Baseline file format:

```json
{
  "schema_version": 1,
  "issues": [{"id": "...", "type": "...", "path": "...", "detail": "..."}]
}
```

Keep full baseline records so reports can list resolved issue details, not just
counts.

- [ ] **Step 4: Update advisory output**

Text mode:

- Strict mode prints `ERROR`, `WARNING`, `ADVISORY`.
- Advisory mode prints `ADVISORY(error)` for strict blockers, so humans can see that they would block strict mode but are not currently blocking this run.

JSON mode:

- Preserve real `severity`.
- Add `blocking_in_strict: true|false`.
- Add `blocking_in_this_run: true|false`.
- With `--baseline`, strict mode fails only on new blocking issues. Known
  baseline errors remain visible as `known` but do not fail the run.

- [ ] **Step 5: Verify GREEN**

Run:

```bash
uv run pytest tests/test_cli.py -q
```

- [ ] **Step 6: Commit**

```bash
git add src/docgraph/issues.py src/docgraph/cli.py tests/test_cli.py README.md
git commit -m "feat(check): support issue baselines"
```

---

## Task 3: MCP Repo Resolution And CLI/MCP Parity

**Files:**
- Create: `src/docgraph/repo.py`
- Modify: `src/docgraph/server.py`
- Modify: `tests/test_server.py`
- Modify: `scripts/mcp_startup_smoke.py`
- Modify: `README.md`

- [ ] **Step 1: Write failing tests for explicit MCP repo parameter**

Create a test around the shared repo-cache layer, not FastMCP internals:

- Make `cwd` a non-git temp directory.
- Make `repo` a real git repo fixture.
- Call the same callable used by the MCP wrappers with `repo=str(repo)`.
- Assert `status(repo=...)` and `list_issues_tool(repo=...)` work.

Add one integration smoke through `scripts/mcp_startup_smoke.py --repo <repo>` so
the generated manifest path is also exercised.

- [ ] **Step 2: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_server.py::test_mcp_tools_accept_explicit_repo_when_server_cwd_is_not_git -q
```

Expected: fails because MCP tools do not accept `repo`.

- [ ] **Step 3: Implement `repo.py`**

Add:

- `resolve_repo(explicit: str | Path | None = None, cwd: Path | None = None, default: Path | None = None) -> Path`
- Resolution order: explicit path, `DOCGRAPH_REPO`, server default repo, first git ancestor of cwd.
- Raise `RepoResolutionError` with a short message when no git repo is found.

- [ ] **Step 4: Add per-repo MCP tool cache**

Replace single `LazyTools(repo)` with a cache keyed by resolved repo path. Every
MCP tool accepts optional `repo: str | None = None` as its final parameter and
calls `resolve_repo(repo, default=server_default_repo)`.

- [ ] **Step 5: Add CLI entrypoint args for `docgraph-mcp`**

Change `main()` to parse `--repo PATH` and pass it to the cache as default.
Keep no-arg behavior working when cwd is a git repo. Do not bake a workspace
path into generated plugin manifests; the manifest cannot know which repo a host
will open. Agent-facing skills and docs must tell callers to pass `repo` when
the MCP CWD is not a git repo.

- [ ] **Step 6: Avoid semantic imports in `status()`**

Stop importing `HybridBackend` and `torch` in `Tools.status()`. Add a lightweight backend property or helper so status can report `lexical`/`hybrid` from the backend instance without importing optional semantic packages.

- [ ] **Step 7: Verify GREEN**

Run:

```bash
uv run pytest tests/test_server.py tests/test_mcp_startup_smoke.py -q
```

- [ ] **Step 8: Commit**

```bash
git add src/docgraph/repo.py src/docgraph/server.py tests/test_server.py scripts/mcp_startup_smoke.py README.md
git commit -m "fix(mcp): resolve repo roots explicitly"
```

---

## Task 4: Discovery Globs, Include Semantics, And Safe `get_doc`

**Files:**
- Modify: `src/docgraph/discover.py`
- Modify: `src/docgraph/config.py`
- Modify: `src/docgraph/indexer.py`
- Modify: `src/docgraph/server.py`
- Modify: `src/docgraph/scaffold.py`
- Modify: `tests/test_discover.py`
- Modify: `tests/test_server.py`
- Modify: `tests/test_scaffold.py`

- [ ] **Step 1: Write failing tests for glob includes/excludes**

Add tests for:

- `roots=["."]`, `include=["*.md", "docs/**/*.md"]` indexes root `README.md` and docs files.
- `exclude=["docs/_archive/**"]` excludes archived docs.
- `exclude=["skills/**"]` excludes top-level skill product files.
- `docs/skills/**` remains indexed unless explicitly excluded.
- `<!-- docgraph: ignore -->` before first heading excludes a markdown file.
- `current_mtimes(repo, cfg)` sees the same path set as `build_index()` so MCP
  freshness does not rebuild forever after include/exclude changes.

- [ ] **Step 2: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_discover.py -q
```

Expected: include is ignored and glob excludes do not match.

- [ ] **Step 3: Implement POSIX glob matching**

Use `PurePosixPath(rel.as_posix()).match(pattern)` or `fnmatch.fnmatchcase()` consistently against repo-relative POSIX strings.

Discovery rules:

1. Candidate must be under at least one `root`.
2. Candidate must match at least one `include`.
3. Candidate must not match default hard excludes.
4. Candidate must not match configured `exclude`.
5. Candidate must not contain the ignore marker in the first ten non-blank lines before the first heading.

Update `build_index()` and `current_mtimes()` to pass `config.include` and
`config.exclude` through the same discovery API.

- [ ] **Step 4: Make `get_doc` body reads indexed-node-only**

In `Tools.get_doc()`, resolve path safely but only attach `body` when `path in self.index.graph.nodes`. If the path is safe but not indexed, return `{"node": null, "reindexed_at": ...}` without reading the file body.

- [ ] **Step 5: Update scaffold defaults**

Use repo-wide discovery defaults from the existing design:

```toml
roots = ["."]
include = ["*.md", "docs/**/*.md"]
exclude = ["docs/_archive/**", "agent/**", "agents/**", "skills/**", "prompts/**", ".claude/**", ".codex/**", ".cursor/**", ".docgraph/**"]
```

Update `tests/test_scaffold.py` expectations from `roots == ["docs"]` to
`roots == ["."]`, and assert the generated `include` list round-trips.

- [ ] **Step 6: Verify GREEN**

Run:

```bash
uv run pytest tests/test_discover.py tests/test_server.py tests/test_scaffold.py -q
```

- [ ] **Step 7: Commit**

```bash
git add src/docgraph/discover.py src/docgraph/config.py src/docgraph/indexer.py src/docgraph/server.py src/docgraph/scaffold.py tests/test_discover.py tests/test_server.py tests/test_scaffold.py
git commit -m "fix(discovery): honor include and exclude globs"
```

---

## Task 4A: Metadata Parsing And Frontmatter Enforcement

**Files:**
- Modify: `src/docgraph/parse.py`
- Modify: `src/docgraph/indexer.py`
- Modify: `src/docgraph/checks.py`
- Modify: `tests/test_parse.py`
- Modify: `tests/test_workflow_checks.py`

- [ ] **Step 1: Write failing tests for metadata formats**

Add parser tests for:

- YAML block:

```markdown
---
Status: active
Owner: CT
Created: 2026-06-24
Last verified: 2026-06-24
Kind: process
Level: I1
---
```

- Agent Index multi-word keys:

```markdown
## Agent Index

- **Kind:** spec
- **Status:** active
- **Last verified:** 2026-06-24
- **Search terms:** migration, docgraph
```

Assert parsed keys include `status`, `kind`, `last_verified`, and
`search_terms`; not `last` or `search`.

- [ ] **Step 2: Write failing tests for touched-doc enforcement**

Create a touched doc with YAML metadata and no literal `**Status:**` line.
Assert `missing_frontmatter` does not fire. Create another touched doc with only
plain prose and assert `missing_frontmatter` fires.

- [ ] **Step 3: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_parse.py::test_yaml_metadata_block_parsed tests/test_parse.py::test_agent_index_multiword_keys_are_normalized tests/test_workflow_checks.py::test_missing_frontmatter_accepts_yaml_metadata -q
```

- [ ] **Step 4: Implement metadata parsing**

Extend `ParsedDoc` with `metadata: AgentAttrs`. Parse an initial YAML metadata
block with simple `Key: value` lines. Normalize metadata keys by lowercasing and
replacing non-alphanumeric runs with `_`, so `Last verified` becomes
`last_verified`.

Merge precedence for node attributes:

1. Agent Index explicit keys.
2. YAML metadata block.
3. Path inference.

Do not require PyYAML; the current metadata is flat scalar data and can be
parsed safely with a small line parser.

- [ ] **Step 5: Update `missing_frontmatter`**

Replace literal string checks with parsed metadata checks. A touched doc passes
when parsed metadata or Agent Index provides both `status` and `last_verified`.

- [ ] **Step 6: Verify GREEN**

Run:

```bash
uv run pytest tests/test_parse.py tests/test_workflow_checks.py -q
```

- [ ] **Step 7: Commit**

```bash
git add src/docgraph/parse.py src/docgraph/indexer.py src/docgraph/checks.py tests/test_parse.py tests/test_workflow_checks.py
git commit -m "fix(metadata): parse YAML and multi-word agent keys"
```

---

## Task 5: Workflow Rules That Match Migration Policy

**Files:**
- Modify: `src/docgraph/config.py`
- Modify: `src/docgraph/checks.py`
- Modify: `tests/test_workflow_checks.py`
- Modify: `docs/process/spec-lifecycle.md`
- Modify: `docs/process/context-curation.md`

- [ ] **Step 1: Write failing tests for legacy-unverified policy**

Test that a pre-migration inferred doc without declared status is flagged even when it is not stale yet, if workflow `legacy_unverified = true`.

- [ ] **Step 2: Write failing tests for lifecycle-aware required sections**

Test cases:

- Active spec missing `Adversarial Review` is an error.
- Retired/superseded/abandoned spec missing `Adversarial Review` is advisory or exempt, depending on config.
- Docs under configured archive paths do not produce hard `missing_section` blockers.

- [ ] **Step 3: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_workflow_checks.py -q
```

- [ ] **Step 4: Add workflow/check config**

Add config fields:

```python
class CheckConfig(BaseModel):
    required_section_exclude: list[str] = Field(default_factory=lambda: ["docs/_archive/**"])
    required_section_dead_status_severity: str = "advisory"
```

Expose as `[checks]` in `docgraph.toml`.

- [ ] **Step 5: Align `legacy_unverified`**

Flag docs when:

- Workflow is enabled.
- `legacy_unverified = true`.
- Node provenance is inferred.
- Node status is live.

Staleness is no longer required. Detail should explain: `inferred-live status: verify and declare status`.

- [ ] **Step 6: Make missing sections lifecycle-aware**

Required sections remain hard errors only for live specs. Dead-status specs
become `required_section_dead_status_severity`. Configured archive/exclude paths
do not emit `missing_section`.

- [ ] **Step 7: Verify GREEN**

Run:

```bash
uv run pytest tests/test_workflow_checks.py tests/test_checks.py -q
```

- [ ] **Step 8: Commit**

```bash
git add src/docgraph/config.py src/docgraph/checks.py tests/test_workflow_checks.py docs/process/spec-lifecycle.md docs/process/context-curation.md
git commit -m "fix(workflow): align lifecycle checks with migration policy"
```

---

## Task 6: Orphan Noise Controls

**Files:**
- Modify: `src/docgraph/checks.py`
- Modify: `src/docgraph/config.py`
- Modify: `tests/test_checks.py`
- Modify: `README.md`

- [ ] **Step 1: Write failing tests for orphan exemptions**

Create docs:

- `docs/context/current-state.md`
- `docs/runbooks/a.md`
- `docs/specs/a.md`

With no inbound links, assert context/runbook docs are not emitted as orphan issues by default, while specs still are.

- [ ] **Step 2: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_checks.py::test_orphan_exemptions_suppress_context_noise -q
```

- [ ] **Step 3: Implement config-driven orphan suppression**

Add config fields:

```python
class CheckConfig(BaseModel):
    orphan_exclude: list[str] = Field(default_factory=lambda: ["README.md", "docs/context/**", "docs/runbooks/**", "docs/process/**"])
```

Use `[checks].orphan_exclude` to suppress expected standalone docs. Keep the
field name explicit: these paths are exempt, not merely advisory.

- [ ] **Step 4: Verify GREEN**

Run:

```bash
uv run pytest tests/test_checks.py -q
```

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/checks.py src/docgraph/config.py tests/test_checks.py README.md
git commit -m "fix(check): reduce expected orphan noise"
```

---

## Task 7: Plugin Skill Reference Packaging

**Files:**
- Modify: `scripts/build_plugin.py`
- Modify: `scripts/validate_plugin_artifacts.py`
- Modify: `tests/test_plugin_packaging.py`
- Modify: `skills/context-curator/SKILL.md`
- Modify: `skills/spec-retirer/SKILL.md`
- Modify: `skills/superpowers-adapter/SKILL.md`

- [ ] **Step 1: Write failing packaging tests**

Assert that built Codex and Claude plugin payloads contain resolvable process docs or that skill references point to paths included in the plugin payload.

- [ ] **Step 2: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_plugin_packaging.py::test_plugin_includes_process_docs_referenced_by_skills -q
```

- [ ] **Step 3: Stage process docs into plugin payloads**

Copy `docs/process/context-curation.md` and `docs/process/spec-lifecycle.md`
into plugin artifacts under `docs/process/`, and keep skill references pointing
there. Also update the workflow skills to say: if the target repo does not have
these process docs, use the packaged plugin copies.

- [ ] **Step 4: Validate generated artifacts**

Run:

```bash
uv run python scripts/build_plugin.py --host codex --mode local --target dist/codex-local
uv run python scripts/build_plugin.py --host claude --mode local --target dist/claude-local
uv run python scripts/validate_plugin_artifacts.py
```

- [ ] **Step 5: Verify GREEN**

Run:

```bash
uv run pytest tests/test_plugin_packaging.py tests/test_install_packaging.py -q
```

- [ ] **Step 6: Commit**

```bash
git add scripts/build_plugin.py scripts/validate_plugin_artifacts.py tests/test_plugin_packaging.py skills/context-curator/SKILL.md skills/spec-retirer/SKILL.md skills/superpowers-adapter/SKILL.md
git commit -m "fix(plugin): package process references for workflow skills"
```

---

## Task 8: Read-Only Migration Planning Command

**Files:**
- Create: `src/docgraph/migrate.py`
- Modify: `src/docgraph/cli.py`
- Create: `tests/test_migrate.py`
- Modify: `README.md`

- [ ] **Step 1: Write failing ledger parser tests**

Use a small markdown ledger table with columns:

```text
| subsystem | status | kind | date | doc | conf | open | superseded_by |
| A | superseded | spec | 2026-06-23 | `specs/old.md` | high | 0 | docs/specs/new.md |
```

Assert parser returns a record with normalized path `docs/specs/old.md`, status
`superseded`, and superseder `docs/specs/new.md`. Add cases for:

- Backtick-wrapped bare paths (`superpowers/plans/x.md`) normalized under `docs/`.
- Already-prefixed paths (`docs/specs/x.md`) left unchanged.
- Multiple superseders separated by semicolon.
- Empty `superseded_by`.
- The ledger statuses used by agentic-docs-maintainer:
  `implemented`, `partially-implemented`, `not-yet-done`, `superseded`,
  `obsolete-or-exploratory`, and `descriptive`.

- [ ] **Step 2: Write failing dry-run plan tests**

Run the planner against a fixture repo and assert output has:

- `statuses_to_declare`
- `retirement_candidates`
- `owner_decisions`
- `newer_than_ledger`
- `checker_summary`

- [ ] **Step 3: Run targeted tests and confirm RED**

Run:

```bash
uv run pytest tests/test_migrate.py -q
```

- [ ] **Step 4: Implement `migrate.py`**

Keep this command read-only. It may parse ledgers and generate plans, but it must not edit docs.

Core API:

- `parse_ledger(text: str) -> list[LedgerRecord]`
- `build_migration_plan(repo: Path, ledger: Path, issue_types: list[str] | None) -> MigrationPlan`
- `MigrationPlan.model_dump(mode="json")`

`build_migration_plan()` must include unknown ledger paths and indexed docs
absent from the ledger in separate lists. It must not infer destructive
retirements from status alone; retirement candidates require a non-empty
superseder or explicit implemented-spec evidence.

- [ ] **Step 5: Add CLI command**

Command:

```bash
docgraph migrate-docs plan --ledger docs/specs/audit-ledger.md --repo . --json
```

Text mode prints a concise report. JSON mode prints full structured plan.

- [ ] **Step 6: Verify GREEN**

Run:

```bash
uv run pytest tests/test_migrate.py tests/test_cli.py -q
```

- [ ] **Step 7: Commit**

```bash
git add src/docgraph/migrate.py src/docgraph/cli.py tests/test_migrate.py README.md
git commit -m "feat(migrate): add read-only ledger migration planner"
```

---

## Task 9: Dogfood In `docgraph-mcp`

**Files:**
- Modify: `docgraph.toml`
- Modify: `README.md` if needed
- Modify: `docs/specs/0001-self.md`
- Modify: `docs/superpowers/specs/2026-06-24-repo-wide-doc-discovery-design.md`
- Create: `.docgraph/issues-baseline.json` only if strict dogfood reveals intentionally accepted historical issues.

- [ ] **Step 1: Update `docgraph.toml` to dogfood repo-wide discovery**

Use:

```toml
roots = ["."]
include = ["*.md", "docs/**/*.md"]
exclude = [
  "docs/_archive/**",
  "agent/**",
  "agents/**",
  "skills/**",
  "prompts/**",
  ".claude/**",
  ".codex/**",
  ".cursor/**",
  ".docgraph/**",
]

[workflow]
enabled = true
enforce_frontmatter_on_touched = true
frontmatter_base = "HEAD"
legacy_unverified = true

[workflow.required_sections]
spec = ["Adversarial Review"]
```

Do not include `agentic-docs-maintainer` paths.

Before running strict dogfood, add a minimal `## Adversarial Review` section and
parsed metadata (`status` + `last_verified`, via YAML or Agent Index) to
docgraph's active spec docs that are indexed by this config. This is dogfood,
not a downstream migration.

- [ ] **Step 2: Run docgraph checks against docgraph itself**

Run:

```bash
uv run docgraph reindex --repo .
uv run docgraph status --repo .
uv run docgraph check --json --summary --repo .
uv run docgraph check --strict --repo .
```

Expected: strict passes. If strict fails on a legitimate historical issue, create
`.docgraph/issues-baseline.json` with `--update-baseline` and rerun strict with
`--baseline`; do not baseline issues caused by this plan's changed files.

- [ ] **Step 3: Run MCP dogfood**

Run:

```bash
make build-codex-plugin-local
uv run python scripts/mcp_startup_smoke.py --manifest dist/codex-local/plugins/docgraph/.codex-plugin/plugin.json --call-status --expect-backend lexical --repo .
```

Expected: startup succeeds and `status` reports docgraph repo counts.

- [ ] **Step 4: Run full verification**

Run:

```bash
uv run pytest -q
uv run ruff check .
uv run basedpyright
make plugin-check
```

- [ ] **Step 5: Commit**

```bash
git add docgraph.toml README.md docs/specs/0001-self.md docs/superpowers/specs/2026-06-24-repo-wide-doc-discovery-design.md
test ! -f .docgraph/issues-baseline.json || git add .docgraph/issues-baseline.json
git commit -m "test(dogfood): run hardened checks on docgraph repo"
```

---

## Task 10: Release Notes And Downstream Gate

**Files:**
- Modify: `README.md`
- Modify: `docs/process/context-curation.md`
- Modify: `docs/process/spec-lifecycle.md`

- [ ] **Step 1: Document the downstream rule**

Add a short section:

- Dogfood on `docgraph-mcp` first.
- Do not run migrations on downstream repos until CLI JSON, MCP repo selection, and strict dogfood pass.
- Downstream noisy repos should start with `check --json --summary` and optional baseline, not destructive retirements.

- [ ] **Step 2: Verify docs are indexed**

Run:

```bash
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph search --repo . "migration engine hardening"
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph neighbors --repo . docs/superpowers/plans/2026-06-24-docgraph-migration-engine-hardening.md
```

- [ ] **Step 3: Commit**

```bash
git add README.md docs/process/context-curation.md docs/process/spec-lifecycle.md
git commit -m "docs: record docgraph migration dogfood gate"
```

---

## Final Verification

Run in `/workspaces/agentic-docs-maintainer/docgraph-mcp`:

```bash
uv run pytest -q
uv run ruff check .
uv run basedpyright
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph status --repo .
uv run docgraph check --json --summary --repo .
uv run docgraph check --strict --repo .
make plugin-check
```

Expected:

- All tests pass.
- Ruff passes.
- Basedpyright passes.
- `docgraph check --json --summary --repo .` emits parseable JSON.
- `docgraph check --strict --repo .` passes or passes with an explicit committed baseline and no new issues.
- Plugin artifacts include resolvable skill process references.

## Explicit Non-Goals For This Plan

- Do not migrate `/workspaces/agentic-docs-maintainer/agentic-docs-maintainer`.
- Do not retire any agentic-docs-maintainer docs.
- Do not add write-mode migration automation yet.
- Do not change semantic search ranking unless a test in this plan exposes a direct regression.
