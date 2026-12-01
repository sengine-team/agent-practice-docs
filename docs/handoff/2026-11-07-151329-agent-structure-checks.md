---
kind: handoff
status: "active"
created: "2026-11-07"
created_at: "2026-11-07T15:13:40Z"
owner: "agent:codex"
branch: "fix/agent-structure"
scope: "agent-structure"
worktree: "/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure"
base_commit: "9472d9a"
supersedes: ""
handoff_reason: "user_requested"
host: "codex"
---

# Finish agent-structure diagnostics and validation

## Goal

Determine why a separate CODEX.md appeared in pdomain-source-data and fix agent-practice-docs generation and diagnostics. The owner requested a handoff to restart in cx-yolo because sandbox approval prompts interrupted this session. Resume directly in the isolated worktree below.

## Done

- Main checkout started clean. Created branch `fix/agent-structure` in `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure`. Main checkout remains unchanged.
- Read AGENT-PRACTICE-DOCS.md and shared project-note index. No matching shared project note exists for agentic-docs-mcp.
- Traced history: `613b16d` introduced scaffolding with AGENTS and CLAUDE on June 24, 2026. `a12a497` introduced AGENT_PRACTICE_DOCS and CODEX delegation stubs on June 25 while package version was 0.2.3. Released tag v0.2.3 predates that addition; v0.3.0 is the first containing release. It persists through v0.11.1 and starting HEAD `9472d9a`.
- Source-data foundation commit `1669968` contains an exact CODEX template match. This proves template identity, not the creating executable or agent. The owner handled its cleanup separately in `ec4edd3`; this session did not edit that repository.
- Verified repo-setup's convention: canonical AGENTS and relative CLAUDE symlink. Its ensure_pointer accepts AGENTS.md and ./AGENTS.md. A valid AGENTS symlink to shared guidance can also work; do not invent a blanket prohibition.
- Implemented CLI/MCP context-init: creates AGENTS, AGENT_PRACTICE_DOCS, config, and CLAUDE -> AGENTS; no new CODEX. Preserves existing files and broken symlinks. MCP dry-run describes the symlink target.
- Implemented advisory-only `agent_structure` checks in shared list_issues. Managed-root gate is AGENT-PRACTICE-DOCS.md or agent-practice-docs.toml. Detect missing, empty, unreadable, non-file, broken or inverted canonical AGENTS; exact legacy stubs; incorrect CLAUDE structures when convention evidence exists; custom CODEX manual review under that convention. Valid shared AGENTS symlinks and custom AGENTS/CLAUDE coexistence without convention evidence are allowed.
- Convention evidence: exact known templates, canonical CLAUDE symlink, repo-setup legacy pointer text, or known keys in current/legacy repo-setup state. No automatic deletion or other-repository rewrite.
- Added focused tests in test_scaffold, test_checks and test_server. Worker recorded failing tests first, then 17 focused tests passing with selection `context_init or agent_structure` across those three files.
- Parent ran real source-data through build_index with semantic=False and a temporary database under /tmp, then list_issues(types=['agent_structure']): 12 documents, zero agent-structure findings. Original index was not written.
- Shallow known-project audit saved 63 configured roots. Seven exact CODEX stubs remain elsewhere; nine roots lack AGENTS. Names and limits are in the research report and raw JSON snapshot. Some roots are copies/worktrees. No mass edits.
- Research report and added current-state paragraph passed substantive review and independent readability review, including final additions. Reviewer corrected the snapshot count from 62 to 63; seven exact stubs were unchanged.
- Parent authoritative Makefile gate passed after fixing one introduced test typing issue: ruff check, import sorting, formatting of 141 files, and basedpyright with zero errors/warnings/notes. Last process session 38510 completed and was polled successfully.
- Final controller agent-practice-docs check rebuilt the index and passed strict checking at handoff landing: nine findings, comprising eight existing stale warnings and one expected missing-AGENTS advisory. No blocking errors or dangling links.

## Not yet done

- Run unrestricted scoped/integration tests. The prior full-suite run was inside the restrictive sandbox and is not a clean regression result.
- Run the mandatory independent Python source review after the deterministic gate. No source reviewer has run yet. Documentation reviews are complete; do not claim source review passed.
- Rerun agent-practice-docs check/reindex after any further indexed Markdown edits. The handoff-landing check passed; its only addition to the initial baseline is the expected missing-AGENTS advisory in agent-practice-docs itself.
- Stage the remaining focused changes after final review. They are intentionally uncommitted. Some docs are already staged and the report has further unstaged additions; use git diff HEAD for the complete patch.
- Do not release, deploy, restart a runtime, or merge unless separately requested.

## Failed approaches

- The discovered agent-practice-docs MCP search did not return and was terminated. CLI fallback was explicitly used because of that MCP failure. Do not repeat a long discovery investigation unnecessarily.
- Sandbox denied .git worktree metadata and the existing uv cache lock. Permission prompts were required then. The owner has now switched the session to unrestricted filesystem/network access with approval policy never. Do not pass sandbox_permissions under that policy.
- Worker used an incomplete typechecking environment and initially claimed baseline type debt. Parent disproved this: the correct shared environment produced one introduced JsonValue set-hashability error in test_server, fixed by json_string narrowing, then zero errors. Do not carry forward the baseline-debt claim.
- Worker unnecessarily ran the full serial suite in the restricted sandbox: 1362 passed, 107 failed, 52 errors, 21 skipped. Reported failures name denied Unix sockets and private test directories under read-only /home/local-user, with downstream daemon/packaging failures. These are consistent with sandbox restrictions but have not been reproduced unrestricted or against an unchanged baseline. Do not claim all failures are proven unrelated.

## Key decisions

- Advisory findings are not proof a file is safe to remove. Exact stub identity still requires checking local dependencies and preserving its AGENT_PRACTICE_DOCS delegation before removal.
- Custom per-agent guidance is not automatically invalid. CLAUDE conformance checks need positive evidence; merely having a custom AGENTS file is insufficient.
- Allow a valid AGENTS link to shared guidance. Flag direct AGENTS -> CLAUDE inversion and broken links.
- Keep legacy template constants solely for exact diagnostic recognition. Keep legacy CODEX retrieval fallbacks in using-agent-practice-docs; they remain useful for existing repositories.
- Scope is source, focused tests, report, and context link. No pdomain-source-data writes, cross-repository cleanup, new hardening framework, or runtime changes.

## Current state

Worktree: `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure` on `fix/agent-structure`, based at `9472d9a`. The handoff-only landing commit will follow that base. Source/tests/report remain reviewable through git diff HEAD. Git identity matched existing history: author and committer agentic-docs-maintainer <maintainer@example.invalid>.

Use the main checkout's existing Python environment without synchronizing it. Set the environment variable names `UV_PROJECT_ENVIRONMENT`, `UV_NO_SYNC`, `UV_OFFLINE`, and `PYTHONPATH` appropriately. The environment path is `/mnt/work/projects/agent-practice-docs/.venv`; Python imports must resolve the isolated worktree's src directory. The authoritative commands are `make lint-check format-check typecheck` and scoped pytest through that environment. Do not install or upgrade dependencies just to resume.

The implementation agent is finished and has no planned edits. All subagent work is already on this shared filesystem. No source review was dispatched. Documentation reviewer and readability editor returned clean results.

## Pointers

- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/src/agent_practice_docs/checks.py`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/src/agent_practice_docs/scaffold.py`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/src/agent_practice_docs/cli.py`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/src/agent_practice_docs/server.py`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/tests/test_checks.py`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/tests/test_scaffold.py`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/tests/test_server.py`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/docs/research/2026-11-07-agent-structure-generation.md`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/docs/research/data/2026-11-07-agent-structure-audit.json`
- `/mnt/work/projects/agent-practice-docs/.worktrees/agent-structure/docs/context/current-state.md`
- `/tmp/agent-practice-docs-agent-baseline.json`
- `/mnt/work/projects/pdomain/pdomain-source-data`

## Resume steps

1. Read this handoff and inspect git status and git diff HEAD in the isolated worktree. Preserve all changes. Do not recreate the worktree.
2. Confirm the source import path and rerun the three affected test files, or the focused selection first. Run the full suite serially outside the old sandbox if needed to resolve its failures. Reproduce any remaining failures against unchanged main before calling them preexisting.
3. Run the project lint/format/type gate if source changes. It last passed with zero type errors using the correct environment. Apply the writing-python gate and review policy.
4. Dispatch one independent source reviewer with behavioral correctness, failure paths, compatibility, and data integrity lenses. Supply changed Python paths, relevant tests, repo-setup convention references and gate evidence. Fix material findings and rerun exact checks.
5. Validate fresh CLI/MCP bootstrap fixtures, legacy-stub findings, custom guidance preservation, and cleaned source-data read-only with its database under /tmp. The existing source-data proof passed before handoff.
6. Run agent-practice-docs check/reindex from the controller. Apply context-curator narrowly; keep the eight unrelated stale warnings and missing-canonical advisory separate from regressions. Do not retire unrelated docs.
7. Leave the focused patch and findings reviewable. Report generator history, checks, actual tests and remaining owner-action candidates. No release or runtime restart.

## Setup & warnings

The owner asked to stop for this handoff. Continue only in the restarted session. Permission prompts were imposed by the previous sandbox; current permission policy has changed. Do not ask again for actions already authorized in this task.

Use scoped searches under known project paths only. Do not crawl mounts or cloud drives. Do not message other panes. Do not edit pdomain-source-data. File links shown to the owner must display absolute paths.
