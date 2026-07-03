---
Status: draft
Owner: docgraph
Created: 2026-07-03
Last verified: 2026-07-03
Kind: spec
Level: C1
Supersedes: N/A
---

# Markdown Worktree Preflight and Doctor

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-07-03
- **Audience:** reference
- **Read when:** improving agent ergonomics around Markdown authoring, `mode = "git"` discovery, misplaced `docs/superpowers/**` output, or `docgraph check` failures caused by Git/worktree state.
- **Search terms:** markdown preflight, doctor md, tracked missing, git index, staged deletion, docs superpowers plans, canonical plan path, docgraph check traceback, agent ergonomics
- **Relates to:** [intent map](../context/intent-map.md); [discovery and indexing architecture](../architecture/discovery-indexing.md); [current workflow rules](../../DOCGRAPH.md)
- **Evidence:** `src/docgraph/discover.py`, `src/docgraph/indexer.py`, `src/docgraph/cli.py`, `src/docgraph/index_health.py`, `docs/context/decisions.md`

## Problem

Docgraph's default `mode = "git"` discovery intentionally indexes Git-tracked
Markdown, not every Markdown file present in the worktree. That protects agents
from generated or scratch files, but it creates a sharp failure mode: a Markdown
file deleted from the worktree but not staged for deletion still appears in
`git ls-files --cached`. Public index-build entrypoints can then enter
`build_index`, try to read the missing file, and fail with a low-level traceback.

Agents experience this as a cache or SQLite problem because the visible symptom
often follows `.docgraph/index.db` deletion or a strict check. The actual problem
is Git index state. The tool should explain that directly and offer the narrow
next command.

A related agent ergonomics problem is canonical placement drift. Superpowers
skills may still tell agents to write plans under `docs/superpowers/plans/`, but
this repo's durable rule is `docs/plans/`. A doctor surface should flag that
mechanical path problem before a plan is linked, staged, or handed to another
agent from the wrong location.

## Goals

- Fail cleanly before indexing when Git-tracked Markdown is missing from the
  worktree.
- Add a read-only `docgraph doctor md` command that agents can run proactively
  to inspect Markdown/Git state.
- Surface non-canonical `docs/superpowers/**` Markdown locations with exact
  mechanical move targets.
- Use the same roots, include globs, excludes, hard excludes, and ignore-marker
  rules that normal docgraph discovery uses.
- Provide structured output with actionable, exact pathspecs for agents and
  concise text output for humans.
- Update shipped architecture and workflow documentation in the same
  implementation branch as the behavior change.
- Keep default behavior read-only; no automatic staging or deletion in this
  design.

## Non-goals

- No `--apply` repair mode in this spec. Staging or deleting files is a write
  action and needs a separate design.
- No change to the meaning of `mode = "git"` or to whether untracked Markdown is
  indexed by normal `check`/`reindex` commands.
- No retirement, retention, or lifecycle decision for any Markdown file.
- No replacement for existing doc authoring rules, templates, or `docgraph new`.
- No broad cache invalidation redesign; the failure is diagnosed before cache or
  parse-cache behavior matters.
- No aspirational architecture rewrite before implementation is verified. The
  spec and plan can describe intended behavior; architecture docs should describe
  shipped behavior.

## Design

Add a small Markdown worktree state layer used in two ways:

1. A defensive preflight that `check`, `reindex`, and `status` call before
   `build_index` reads Markdown files, including the corresponding MCP/server
   paths that expose those operations to agents.
2. A proactive `docgraph doctor md` command that reports the same state without
   running a full index build.

The feature is intentionally narrow. It turns a misleading traceback into a
clear docgraph error and gives agents a reliable place to ask, "What Markdown
state do I need to fix before this repo can be checked?"

### Markdown State Module

Create `src/docgraph/md_state.py` with a read-only inspection API:

```python
class MarkdownStateAction(TypedDict):
    label: str
    argv: list[str]
    mutates: Literal["git_index", "filesystem", "none"]
    requires_confirmation: bool

class MarkdownStateFinding(TypedDict):
    type: str
    path: str
    severity: Literal["error", "warning", "advisory"]
    detail: str
    actions: list[MarkdownStateAction]

def inspect_markdown_state(repo_root: Path, config: Config) -> MarkdownStateReport:
    """Return Markdown/Git state findings without mutating the repo."""
```

The implementation should add and reuse an existence-safe discovery classifier
rather than calling `discover_docs()` directly. `discover_docs()` currently reads
each existing candidate to detect the top-of-file ignore marker; using it
directly for missing tracked paths would reproduce the crash this feature is
meant to prevent.

The classifier should live beside the existing discovery helpers and apply all
path-only rules without opening the file:

- Normalize and apply configured `roots`, `include`, and `exclude`.
- Respect hard excludes such as `docs/handoff/**`.
- Respect default dot-directory and noise filters.
- Check `<!-- docgraph: ignore -->` only after confirming the candidate exists.

`discover_docs()`, `md_state`, and `index_health` should share this classifier so
normal discovery, doctor output, and health reports cannot drift.

Use Git cached paths for the blocking tracked-file check in `mode = "git"`. Use
`git ls-files --others --exclude-standard` or subtract the cached set to identify
untracked Markdown; do not use a cached-plus-untracked list as though it were
untracked-only.

The first required finding type is `tracked_missing_from_worktree`. It applies
when a Git-cached Markdown path matches the docgraph-managed discovery surface
but `repo_root / path` does not exist. This is an `error` because normal indexing
cannot read the file.

The second required finding type is `untracked_markdown_not_indexed`. It applies
when an untracked Markdown file under included roots would be excluded from
normal `mode = "git"` indexing until staged. This is an `advisory` because it
does not break `check`; it explains why a new doc may not appear in search or may
make links dangle until staged.

The third required finding type is `misplaced_superpowers_doc`. It applies when
a Markdown file lives under `docs/superpowers/**`. Its proposed path is formed by
stripping the `superpowers/` segment, for example
`docs/superpowers/plans/2026-07-03-identity-furniture-draft-slice.md` maps to
`docs/plans/2026-07-03-identity-furniture-draft-slice.md`. This is an `error`
for `doctor md` because it violates canonical doc layout, but it should not make
normal `check` fail unless that misplaced path would also break indexing. The
action must be structured as a filesystem move recommendation, not an automatic
move.

Excluded, hard-excluded, or ignored Markdown may appear in `doctor md` as
non-actionable context only if that helps explain why docgraph will not index it.
It must not block normal commands.

### Defensive Command Preflight

Every public entrypoint that builds or refreshes the current index in effective
Git mode should call the preflight before file reads:

- CLI `docgraph check`
- CLI `docgraph status`
- CLI `docgraph reindex` when the effective build config is `mode = "git"`
- MCP/server equivalents such as `docgraph_check`, `docgraph_status`,
  `docgraph_reindex`, and any server autoreindex path that calls `build_index`

If the report contains blocking preflight findings, the command exits or returns
before calling `build_index`.

The preflight is based on the effective build config, not only the loaded
`docgraph.toml`. For example, `docgraph reindex --health` currently performs a
filesystem-mode build for its final current-disk view; a Git-cached missing file
must not block that filesystem-mode build merely because the repo config says
`mode = "git"`.

Text output should name the problem and include the smallest repair command:

```text
error: Markdown worktree state blocks docgraph indexing

docs/specs/example.md is tracked in Git but missing from the worktree.
Docgraph discovers tracked Markdown with `git ls-files --cached`, so it cannot
index this path until the deletion is staged.

Suggested next command:
  git add -u -- docs/specs/example.md

Then rerun:
  docgraph check --strict
```

Do not group staging suggestions by directory. Directory-wide commands such as
`git add -u docs/specs` can stage unrelated deletions or modifications. Emit one
exact per-file pathspec per tracked-missing Markdown finding.

Structured paths should use argv arrays, not shell strings:

```json
{
  "label": "Stage this deletion",
  "argv": ["git", "add", "-u", "--", "docs/specs/example.md"],
  "mutates": "git_index",
  "requires_confirmation": true
}
```

Text rendering may display the equivalent command, but it must use one shared
safe quoting helper and preserve `--` before pathspecs.

JSON-mode and structured callers need a stable blocked-preflight envelope:

```json
{
  "ok": false,
  "error": "markdown_state_blocked",
  "message": "Markdown worktree state blocks docgraph indexing",
  "markdown_state": {
    "mode": "git",
    "counts": {"tracked_missing_from_worktree": 1},
    "findings": []
  }
}
```

CLI commands that normally write JSON to stdout should emit this envelope to
stdout and exit `1`. Human-readable failures should go to stderr and exit `1`.
For `docgraph check --json --output <path>`, write the same JSON envelope to the
requested output file as well as preserving the command's normal JSON stdout
contract.

### `docgraph doctor md`

Add a `doctor` Typer group with an `md` subcommand:

```text
docgraph doctor md --repo . [--json]
```

Default text output is optimized for agents and humans:

- `ok` when no blocking findings exist.
- blocking findings first, with suggested commands.
- advisory findings second, such as untracked Markdown that is not indexed.

JSON output returns:

```json
{
  "ok": false,
  "repo": "/repo",
  "mode": "git",
  "counts": {
    "tracked_missing_from_worktree": 1,
    "untracked_markdown_not_indexed": 2
  },
  "findings": []
}
```

`doctor md` is always read-only in this design. It may recommend staging commands,
but it must not run them.

Exit codes are:

- `0` when there are no blocking findings. Advisory-only reports, including
  untracked Markdown advisories, exit `0`.
- `1` when blocking Markdown state is found.
- `2` for usage, config, or Git inspection failures that prevent a trustworthy
  report.

For untracked Markdown, the text action should not present `git add` as the only
answer. It should say: if this is authored documentation, stage it; if it is
generated or scratch Markdown, add `<!-- docgraph: ignore -->` near the top or
exclude it in `docgraph.toml`.

### Architecture and Workflow Docs

The implementation plan must include documentation tasks in the same branch as
the code:

- Update [discovery-indexing](../architecture/discovery-indexing.md) after the
  existence-safe classifier, Markdown state inspection, and `doctor md` behavior
  are implemented and tested.
- Update [mcp-cli-parity](../architecture/mcp-cli-parity.md) if MCP/server
  surfaces expose `doctor md` or return structured Markdown-state errors.
- Update [completion-gate](../architecture/completion-gate.md) only if the
  implementation changes SessionStart/Stop hook behavior or completion-gate
  blocking rules.
- Update `DOCGRAPH.md` or `skills/using-docgraph/SKILL.md` only for durable
  operator guidance, not for implementation-internal details.

Architecture docs are updated late in the implementation sequence, after tests
prove the behavior and before merge. The final verification gate is code + tests
+ architecture/workflow docs + `docgraph check --strict`.

### Data Flow

For normal commands:

1. Resolve repo root and load `docgraph.toml`.
2. Determine the effective config for the index build about to run.
3. If the effective mode is not `git`, skip blocking Git-index preflight.
   Filesystem-mode builds should not execute Git inspection just to
   produce Git-specific findings.
4. Inspect Markdown state.
5. If blocking findings exist, render the command error and exit with code `1`
   or return the equivalent structured MCP/server error.
6. Otherwise continue to `build_index` exactly as today.

For `doctor md`:

1. Resolve repo root and load `docgraph.toml`.
2. Inspect Markdown state according to the configured mode. In `mode = "git"`,
   include tracked-missing and untracked findings. In non-Git modes, skip
   Git-specific findings and report only path/config placement findings such as
   `misplaced_superpowers_doc`.
3. Render text or JSON report.
4. Exit `1` for blocking findings, `2` for usage/config/Git-inspection failures,
   and `0` otherwise.

## Error handling

Git command failures should become clear command errors, not tracebacks. If the
repository is not a Git worktree but config says `mode = "git"`, report that
docgraph cannot inspect Git-tracked Markdown and suggest checking the repo path or
switching config mode.

Unreadable existing Markdown should remain the indexer's responsibility unless
the state inspector has enough context to report it safely. The key guarantee is
that missing tracked Markdown is caught before any file read traceback.

Path handling must stay repo-relative in outputs. Absolute paths may appear in
JSON only for the `repo` field. Suggested commands must not include shell
metacharacters derived from filenames; command rendering should quote paths with
the project's existing CLI-safe formatting conventions or avoid shell-composed
multi-path commands when quoting is ambiguous.

MCP/server callers should receive structured error objects with the same
`error`, `message`, and `markdown_state` fields rather than raw tracebacks.

## Testing

- Unit test `md_state` with a tracked Markdown file deleted from disk but not
  staged; expect one `tracked_missing_from_worktree` error and a structured
  `["git", "add", "-u", "--", path]` action.
- Unit test the existence-safe discovery classifier: an included missing tracked
  path must classify without file reads, while an excluded missing path must not
  block.
- Unit test mixed state with one tracked-missing file and one untracked included
  file; both findings should appear without a traceback.
- CLI test `docgraph check --strict` in that state; expect a clean error message,
  non-zero exit, and no Python traceback.
- CLI test `docgraph check --json` returns the blocked-preflight JSON envelope.
- CLI test `docgraph reindex` and `docgraph status` use the same preflight when
  their effective build mode is Git.
- CLI test `docgraph reindex --health` does not false-positive on a Git-cached
  missing file if the effective final build mode is filesystem.
- CLI test `docgraph doctor md --json` returns stable counts and per-path
  findings.
- CLI test `docgraph doctor md` reports untracked included Markdown as advisory
  without making normal `check` fail.
- CLI test `docgraph doctor md` reports `docs/superpowers/plans/foo.md` as
  `misplaced_superpowers_doc` with proposed path `docs/plans/foo.md`.
- MCP/server tests for `docgraph_check`, `docgraph_status`, `docgraph_reindex`,
  and server autoreindex paths returning structured Markdown-state errors rather
  than tracebacks.
- Filesystem-mode/non-Git test showing Git-specific findings are skipped.
- Regression test that configured excludes, `docs/handoff/**`, and
  `<!-- docgraph: ignore -->` files do not produce blocking findings.
- Documentation verification that the implementation updates the relevant
  architecture/workflow docs listed above and keeps them docgraph-clean.
- Existing full suite remains green; repository `docgraph check --strict` remains
  clean after implementation.

## Adversarial Review

The largest risk is drift between `doctor md` and normal discovery. If the doctor
uses ad hoc glob logic, agents will get false confidence. The design therefore
requires one shared existence-safe discovery classifier for roots, includes,
excludes, hard excludes, dot-noise filtering, and ignore markers.

Another risk is overreach. Automatically staging deleted files would make the
tool convenient but unsafe: agents may stage user deletions before understanding
whether a document should be retired, moved, or restored. This design keeps
repair read-only and leaves any future `--apply` to a separate reviewed spec.

There is a compatibility risk if existing automation expects a traceback-shaped
failure. That behavior is not a supported contract. A clean non-zero command
error with structured JSON is a better contract.

Another compatibility risk is incomplete entrypoint coverage. Agents often call
docgraph through MCP, not the CLI. A CLI-only fix would leave the most important
agent-facing surface broken, so the preflight must sit on the shared public
index-build paths or be called consistently by both CLI and server wrappers.

Suggested actions can also become unsafe if they are too broad. Directory-level
`git add -u` suggestions are explicitly forbidden because they can stage
unrelated work. Every mutating action must be exact, per-path, structured, and
marked as requiring confirmation.

Performance should be bounded by Git path listing and lightweight file existence
checks. `doctor md` should not parse every Markdown body unless needed to detect
the existing top-of-file ignore marker. Normal commands already pay discovery
cost; this preflight should stay small compared with indexing.

The untracked advisory can be noisy in repos with many scratch Markdown files.
It should honor docgraph excludes and default dot-directory noise filters, and
normal commands should not fail on it. Its message must preserve both valid
paths: stage authored docs, or ignore/exclude generated Markdown. If noise
remains a problem, callers can use `--json` and filter advisory findings.

The canonical-location finding could overlap with existing cleanup/index-health
logic. That is acceptable if the same classifier and move-target rule are reused;
it is not acceptable for `doctor md` to invent a different `docs/superpowers/**`
policy.

Architecture documentation can also drift if it is updated too early. The
implementation plan should keep architecture edits near the end: once tests prove
the CLI/MCP behavior, promote only the shipped behavior into architecture and
leave unbuilt follow-ons in the spec, plan, or intent map.

## Resolution

_Draft._ Red-team review completed; owner requested architecture-doc updates as
part of the implementation definition of done. Implementation plan:
[Markdown Worktree Preflight And Doctor Implementation Plan](../plans/2026-07-03-md-worktree-preflight-and-doctor.md).
If accepted, set frontmatter and Agent Index `Status: accepted`, record the
approval here, and execute the implementation plan. When implemented and
promoted to architecture, retire through the docgraph lifecycle.
