---
Status: active
Owner: agent-practice-docs
Created: 2026-11-30
Last verified: 2026-11-30
Kind: runbook
Level: I1
---

# Migrate an existing local repository to Agentic Docs

## Agent Index

- **Kind:** runbook
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-30
- **Audience:** how-to
- **Read when:** moving a Docgraph checkout to Agentic Docs or adopting Agentic Docs in a repository with existing documentation.
- **Search terms:** local repository migration, Docgraph rename, context-init, index rebuild, strict check, rollback
- **Relates to:** [Agent Practice Docs user manual](../user-manual.md)

## Trigger

This runbook records the earlier Docgraph to Agentic Docs migration. For the current cutover, use the [Agent Practice Docs upgrade steps](../user-manual.md#upgrade-an-existing-repository).

Install or select the CLI before starting. See the [installation guide](../user-manual.md#install).

Follow this runbook for repository files and state. For host configuration, shared services or private memory, see the [upgrade notes](../user-manual.md#upgrade-an-existing-repository).

## Preconditions

- Work on a clean migration branch or in a dedicated worktree. Record the starting commit and keep the earlier CLI available for rollback if the repository uses Docgraph.
- Finish open writing sessions and settle pending cleanup or retirement work with the version that created them. Pause other clients that write to this checkout's documentation or index.
- Use a CLI that exposes `agent-practice-docs context-init` and `agent-practice-docs doctor md`. Run the commands below from the target repository root.

## Steps

1. **Inventory the checkout.** Inspect the Git state, configuration, and references to the old name. `git grep` exits 1 when it finds no matches.

   ```bash
   git status --short --untracked-files=all
   git rev-parse HEAD
   git ls-files -- docgraph.toml DOCGRAPH.md .docgraph agentic-docs.toml AGENTIC-DOCS.md .agentic-docs
   git grep -ni -e docgraph -- .
   ```

   Check for ignored or untracked settings and state at those paths as well. If both generations already have settings or state, compare them before proceeding. If either state directory contains tracked files, identify what the project needs to keep before changing its ignore rules.

   For a Docgraph checkout, save a copy of the configuration, instructions, and any `.docgraph/` state outside the checkout. Save the old check findings and the index's node and edge counts. Pick a known document to find again after the switch.

   ```bash
   docgraph check --json --repo .
   docgraph status --repo .
   ```

2. **Set up the repository files.** For an existing Docgraph setup, move tracked configuration and rules that exist. Keep the configuration values and the repository's own rules. Run each move only when its source exists and its destination is free. Use `mv` and stage the result if the source is untracked.

   ```bash
   git mv -- docgraph.toml agentic-docs.toml
   git mv -- DOCGRAPH.md AGENTIC-DOCS.md
   ```

   Update repository instructions, links, CI recipes, and hooks that use the old paths, `docgraph` command, or `DOCGRAPH_` variables. Change `<!-- docgraph: ignore -->` markers to `<!-- agentic-docs: ignore -->`. Keep a `CLAUDE.md` symlink to `AGENTS.md` if it already points there.

   For a first-time setup, or to fill missing files after those moves, bootstrap the checkout. It skips existing files and symlinks. Merge its rule pointer into an existing `AGENTS.md` yourself.

   ```bash
   agentic-docs context-init --repo .
   ```

   Review `roots`, `include`, `exclude`, and `[workflow]` in `agentic-docs.toml`. If `frontmatter_base` names a branch the checkout lacks, set it to the comparison ref your project uses. With the scaffold's frontmatter check enabled, add YAML frontmatter to newly indexed bootstrap pages, including `AGENTS.md` and `AGENTIC-DOCS.md`. Keep any Agent Index fields consistent with it. Tailor the generated rule pointers to the context pages your project actually maintains.

3. **Preserve old state and build a fresh index.** Add `/.agentic-docs/` to `.gitignore`. Keep `.docgraph/` ignored while retaining it for rollback. The new CLI can rebuild the index from Markdown. Keep the old state and its backup for operation receipts, recovery files, and any baseline your project still uses.

   Stage only the migration files. Run the Git and Markdown preflight checks before rebuilding. If the doctor reports missing tracked Markdown, restore the file or stage its intended move or deletion. Rerun the doctor before continuing.

   ```bash
   git diff --cached --check
   agentic-docs doctor md --repo .
   agentic-docs reindex --repo .
   agentic-docs check --json --repo .
   git check-ignore .agentic-docs/index.db
   ```

4. **Review existing findings before enabling CI.** Fix new errors and repair references to moved files. If the project accepts existing blockers, use a reviewed baseline with the strict check. Create a fresh baseline only after reviewing the findings, and use a new filename if one is already in use.

   ```bash
   agentic-docs check --json --update-baseline agentic-docs-issues-baseline.json --repo .
   agentic-docs check --strict --json --baseline agentic-docs-issues-baseline.json --repo .
   ```

   Commit the baseline if CI will use it. Check that the baseline report shows no new blockers. `migrate-docs plan` is for reviewing document lifecycle decisions from a ledger. See the [migration planner](../user-manual.md#export-the-graph-or-preview-a-migration).

## Verification

Require a successful strict check. If CI uses a reviewed baseline, repeat the strict command from step 4 instead. Confirm that `doctor md` reported the target repository and that `status` shows a populated index. Search for a known document and open it with `show`. Substitute a term and file path from your checkout.

```bash
agentic-docs check --strict --summary --repo .
agentic-docs status --repo .
agentic-docs search 'known guide title' --repo . --limit 5
agentic-docs show docs/guide.md --repo .
git diff --cached --name-status
```

For a Docgraph migration, compare the new node and edge counts with the old ones. Account for any difference by checking the affected documents and links before committing.

For an MCP consumer, open a fresh connection using `agent-practice-docs mcp --repo /absolute/path/to/repo`. Confirm that `agent_practice_docs_search` returns the same known document for that repository. Run the existing CI recipe or hook if you changed its command. Commit only the reviewed migration files.

## Rollback

Before committing, undo only the migration edits in the dedicated checkout. After committing, revert the migration commit on the same branch. Restore any local-only configuration and ignore rules from the backup as needed. Leave any later work in place and resolve revert conflicts with its author.

Move the new `.agent-practice-docs/` state to the backup location for diagnosis. If the checkout previously used Docgraph, restart its earlier CLI or client against the preserved `.docgraph/` state. Run `docgraph check --strict --repo .` to confirm recovery.
