---
Status: active
Owner: agent-practice-docs
Created: 2026-11-07
Last verified: 2026-12-15
Kind: research
Level: I1
---

# Context-init generated redundant agent files

Current bootstrap writes the shared instructions and a Claude pointer. It keeps legacy Codex stub text for migration diagnostics. The seven candidates below are a dated inventory. See the [current bootstrap procedure](../user-manual.md#start-a-documentation-set).

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Read when:** investigating CODEX.md bootstrap stubs or agent-structure checks.
- **Search terms:** context-init, CODEX.md, AGENTS.md, CLAUDE.md, agent_structure
- **Relates to:** [current state](../context/current-state.md)

## Goal

Explain the source-data CODEX.md stub and prevent new bootstraps from repeating it. Diagnose existing structures without deleting custom guidance or imposing an unapproved convention.

## Method

Read scaffold history, CLI and MCP entry points, tests, and the installed repo-setup skill. Compare the source-data foundation commit with the generator template. Inspect only root agent files in configured repositories found by these shallow patterns:

```text
/mnt/work/projects/*/agentic-docs.toml
/mnt/work/projects/pdomain/*/agentic-docs.toml
```

The [63-root snapshot](data/2026-11-07-agent-structure-audit.json) records file kinds, symlink targets, and exact CODEX template matches. It does not classify differing content as redundant.

## Evidence

### The generator deliberately added CODEX.md

Commit `613b16d` introduced context-init on June 24, 2026, with separate AGENTS.md and CLAUDE.md files. It did not generate CODEX.md.

Commit `a12a497` added AGENTIC-DOCS.md and CODEX.md on June 25, 2026. It replaced the agent-file bodies with the same AGENTIC-DOCS.md delegation sentence. The package version at that commit was 0.2.3. Tag v0.2.3 predates this change; v0.3.0 is the first release tag containing it. The behavior persists through v0.11.1 and investigation HEAD `9472d9a`.

Reproduce the distinction with:

```sh
git show a12a497 -- src/agentic_docs/scaffold.py
git show v0.2.3:src/agentic_docs/scaffold.py
git show v0.3.0:src/agentic_docs/scaffold.py
```

Both CLI and MCP context-init consume the scaffold mapping. Existing tests explicitly required CODEX.md. This was deliberate generator behavior, not merely migration drift.

### Source-data committed an exact template match

Source-data foundation commit `1669968` contains the exact generated CODEX stub, including its heading, generator attribution, and AGENT-PRACTICE-DOCS.md delegation sentence. That establishes template identity, not which executable or agent wrote it.

The separately handled cleanup is committed as `ec4edd3`. On November 7, CODEX.md was absent, AGENTS.md was a regular file, and CLAUDE.md was a relative symlink to AGENTS.md. This session made no changes there.

### Repo-setup defines the approved shared convention

The installed repo-setup `agents-md` skill defines AGENTS.md as canonical. Agent-specific sections belong there; CLAUDE.md points to it through a relative symlink. Its `ensure_pointer` implementation accepts `AGENTS.md` and `./AGENTS.md`. It preserves foreign symlinks and proposes merging richer files rather than overwriting them.

This convention belongs to repo-setup. Agent Practice Docs management alone does not prove that every repository adopted it. Legacy delegation files remain valid retrieval fallbacks; diagnosing them must not erase their content.

### Seven other roots contain exact generated CODEX stubs

The snapshot found exact matches in these repositories under `/mnt/work/projects`:

- `basement-git-server`
- `book-processor`
- `book-workbench`
- `disc-to-jellyfin`
- `gmail-cli`
- `gpu-task-coordinator`
- `prose-metrics`

These are owner-review candidates. An exact match proves the file contains only the known bootstrap text. It does not prove that removal preserves every local dependency or that AGENTS.md already carries the delegation sentence.

Other CODEX files differ from the template. Review their content before any consolidation. The snapshot also records missing AGENTS files and separate CLAUDE files. A separate CLAUDE file alone does not establish a convention violation. the Agent Practice Docs project’s own checkout lacks both root AGENTS.md and CLAUDE.md; this fix reports that condition without authoring repository guidance.

Nine audited roots lacked AGENTS.md. They need an owner decision about canonical guidance, rather than an automatic rewrite. Under `/mnt/work/projects`, these are `.jellyfin-red-primary-20261018`, `agentic-docs-mcp`, `host-python-tools`, `immich-config`, `jellyfin-config`, `outlook-cli`, `standardebooks-corpus`, `standardebooks-corpus-docs-20261018`, and `yazi-config`. Some are worktrees or copies; the count describes audited roots, not nine independent projects.

## Conclusions

The root cause is a mismatch between agent-practice-docs's still-current scaffolding and repo-setup's canonical agent-file convention. The fix must change generation and add advisory diagnostics. It must preserve existing files and distinguish exact legacy stubs from custom guidance.

The focused change makes new CLI and MCP bootstraps create AGENTS.md, AGENT-PRACTICE-DOCS.md, agent-practice-docs.toml, and a relative CLAUDE.md symlink. It preserves existing files and symlinks, including broken symlinks. It no longer creates CODEX.md.

The new `agent_structure` check examines managed roots even when agent files are excluded from the document index. Missing or unusable AGENTS.md produces an advisory. CLAUDE.md structure checks require evidence of the canonical convention or an exact legacy template. Custom CODEX guidance under that convention receives manual-review wording. None of these advisories authorizes deletion or blocks strict checks.

Run the focused diagnostic with:

```sh
agent-practice-docs check --repo /path/to/repo --types agent_structure --json
```

### When should bootstrap repair an existing path?

Use two inputs that look missing to different callers. In an empty repository,
bootstrap can create the relative guidance link. In the second repository,
`CLAUDE.md` already points to `missing-agent-guidance.md`. A check that follows
the link sees no destination. Replacing it would restore navigation but discard
the repository's chosen target. Preserve the directory entry and leave the
repair decision to its owner. The CLI test checks both exit code zero and the
exact surviving link target. [Scaffold tests](../../tests/workflows/documents/test_scaffold.py)

Use a second pair of inputs to decide what the diagnostic should say. In a
repository with the canonical link and custom Codex instructions, the checker
reports `custom-codex-guidance` for manual review. With custom AGENTS and CLAUDE
files and no evidence of that convention, it reports no structure issue. This
costs some coverage of possible mistakes but avoids flagging a deliberate
layout on filenames alone. [Structure checks](../../tests/workflows/documents/checks/test_checks.py)

## Next steps

Review the focused source and tests on branch `fix/agent-structure`. Review the seven exact-stub candidates individually before authorizing changes. No release, installation, runtime restart, or other-repository rewrite is part of this work.

## What this does NOT establish

- The exact binary, installed version, or agent that created source-data's stub.
- That a custom per-agent file is invalid or safe to remove.
- That every separate CLAUDE.md violates an adopted repository convention.
- Complete coverage of project worktrees, deeper directories, or other machines.
- Deployment of the source fix to the running agent-practice-docs service.
