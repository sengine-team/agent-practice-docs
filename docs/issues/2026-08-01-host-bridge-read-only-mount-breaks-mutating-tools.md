---
Status: active
Owner: agent-practice-docs
Created: 2026-08-01
Last verified: 2026-12-15
Kind: issue
Level: I1
---

# The legacy 0.9.1 host bridge blocks repository writes with a raw errno

This report documents the legacy bridge. Current [install modes](../user-manual.md#choose-an-install-mode) distinguish the native runtime from a user-supplied bridge. The current source review did not test writes through that legacy bridge.

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Resolution:** Open
- **Severity:** High — a whole class of tools is unusable, and the error points at a path the caller can write
- **Affected version:** `agentic-docs-mcp 0.9.1`, host bridge `agent-practice-docs-host-bridge`
- **Read when:** an agent-practice-docs command fails with `OSError: [Errno 30] Read-only file system`, or a handoff retire, prune, cleanup, or doc-retirer apply appears to do nothing
- **Search terms:** Errno 30, EROFS, read-only file system, host bridge, handoff retire, handoff prune, doc_retirer_apply, cleanup, readonly mount, agent-practice-docs-host-bridge
- **Relates to:** [agent-practice-docs engine architecture](../architecture/agent-practice-docs-engine.md) § Session-continuity handoffs

## Summary

The recorded 0.9.1 `agent-practice-docs-host-bridge` setup ran the CLI and MCP server in a container with the
repository bind-mounted **read-only**. Every agent-practice-docs operation that writes
inside the repository therefore fails, including `handoff retire`, `handoff
prune`, `cleanup`, and `doc-retirer apply`.

The failure is a raw `OSError: [Errno 30]` naming a path the caller can write
perfectly well from their own shell, which makes it read like a filesystem fault
rather than a sandbox boundary. Nothing in the tool output, the skill, or the
provisioning notes says the mount is read-only.

Found while running the `create-handoff` skill, whose step 5 is a retire. The
skill cannot complete as written.

The Environment and Evidence sections preserve the August 1 observations. They do not
describe the current native host. The October 16 [host setup audit](2026-10-12-local-desktop-agent-practice-docs-setup.md)
verified the installed native path for context initialization, handoff retirement and
archive pruning on invented fixture data. This bypass does not establish that every
legacy consumer migrated or that bridge-specific errors and documentation were repaired.

## Impact

The following impact describes the recorded legacy bridge setup.

- **A documented workflow cannot be completed by its own tooling.** The
  `create-handoff` skill instructs `agent_practice_docs_handoff_retire`; it always fails.
- **Silent-looking, not silent-but-close.** The MCP tool returns an error the
  agent must interpret; the CLI prints a rich traceback. Neither says "the repo
  is mounted read-only". A caller who verifies by hand finds the path writable,
  which actively misleads.
- The workaround is to bypass agent-practice-docs entirely and move files with `git mv`,
  which skips whatever invariants the tool maintains.

## Environment / versions

```
agentic-docs-mcp 0.9.1  (/mnt/workspace/workspaces/agentic-docs-mcp/pyproject.toml)
agentic-docs            -> exec agentic-docs-host-bridge cli "$@"   (~/.local/bin/agentic-docs)
host                Linux Mint 22.3, docker rootless
repo under test     /mnt/workspace/workspaces/finances (git worktree, branch master)
```

## Evidence

### 1. The bridge mounts the repository read-only

`agent-practice-docs-host-bridge`, line 91:

```
--mount "type=bind,src=${repo},dst=${repo},readonly"
```

Line 93 mounts `${repo}/.agent-practice-docs` as a writable volume. So the index is
writable and **everything else in the repository is not**. That is the whole
cause; the rest of this issue is confirmation and consequence.

### 2. The MCP tool fails, twice, on different paths

```
agent_practice_docs_handoff_retire(predecessor=..., successor=..., confirm=true)
-> Error: [Errno 30] Read-only file system: '/mnt/workspace/workspaces/finances/docs/_archive'
```

Creating `docs/_archive/handoff/` by hand from the shell succeeded, and the tool
then failed one level deeper:

```
-> Error: [Errno 30] Read-only file system:
   '/mnt/workspace/workspaces/finances/docs/_archive/handoff/2026-07-26-151453-....md'
```

Proving the directory was never the problem.

### 3. The CLI fails identically, so it is not an MCP-server problem

```
$ agentic-docs handoff retire docs/handoff/zz-probe-handoff.md zz-successor.md
OSError: [Errno 30] Read-only file system: 'docs/_archive/handoff/zz-probe-handoff.md'
$ echo $?
1
```

The probe file was still in `docs/handoff/` afterwards — nothing moved.

### 4. The caller can write the exact path the tool says is read-only

```
$ touch docs/_archive/handoff/zz-shell-write.md && echo OK
OK
```

Same relative path, same working directory, same user, one second apart. This is
what makes the message misleading: every check a caller would run says the path
is fine.

### 5. Read-only tools are unaffected

`agent-practice-docs check --repo . --strict`, `agent_practice_docs_handoff_scan`,
`agent_practice_docs_handoff_list` and `agent_practice_docs_handoff_name` all work normally. The split
is exactly reads-succeed / writes-fail.

## Root-cause hypotheses

1. **(Confirmed, not a hypothesis) The read-only bind at line 91.** Evidence 1
   states it; 2, 3, 4 and 5 are all consistent with it and with nothing else.
   Evidence 4 in particular rules out a genuine filesystem fault.

The open question is not the cause but the intent: whether the read-only mount is
a deliberate safety boundary that the mutating tools were never meant to cross,
or an oversight that predates them. That decides which fix below is right.

## Defects to fix

1. **Mutating tools are shipped behind a read-only mount.** (Primary) Pick one:
   - mount the repository read-write and rely on git for safety;
   - keep it read-only and run mutating operations on the host, outside the
     bridge;
   - keep it read-only and have mutating tools emit the exact host command the
     caller should run instead.
2. **The failure is a raw errno.** A mutating operation should check writability
   before it starts and fail with a message naming the bridge and the read-only
   mount, not an `OSError` on a path the caller can write.
3. **The limitation is undocumented.** `docker/agent-practice-docs-provisioning.md`
   describes read-only *tokens* at length and never mentions that the repository
   itself is mounted read-only, nor what that costs.
4. **The `create-handoff` skill cannot complete.** Its step 5 calls a tool that
   always fails here. Until defect 1 is settled the skill needs a documented
   fallback; its current fallback is the CLI, which fails the same way.

## Next steps

The current [roadmap](../plans/2026-10-16-roadmap-completion.md) keeps legacy consumer
inventory and repair or replacement open. `shared-devtools/shell/agent-practice-docs/host-update-agent-practice-docs.sh`
still builds bridge mode and requires the absent `agent-practice-docs-host-bridge` executable.
The native fixture proof now covers `cleanup` and `doc-retirer apply` as
recorded below. Legacy updater integration and fleet migration remain open.

1. Decide the intent behind the read-only mount — that single answer picks the
   fix in defect 1.
2. Add the writability preflight from defect 2 regardless of that decision. It is
   cheap, and it converts the most confusing possible failure into an actionable
   one.
3. Enumerate every mutating entry point and confirm which are affected. At least
   `handoff retire`, `handoff prune`, `cleanup`, `doc-retirer apply` and
   `context init` write outside `.agent-practice-docs`.

## What is NOT broken (to scope the fix)

- **The index.** `.agent-practice-docs` is a writable volume, so `reindex` and the semantic
  daemon are unaffected.
- **Every read path.** `check`, `search`, `graph`, `neighbors`, `show`, `status`,
  `list-issues`, and the handoff `list`/`active`/`name`/`scan` tools all work.
- **The host filesystem.** Evidence 4 is decisive: the workspace is read-write for
  the user.
- **Path resolution.** The tool computes the right paths; it simply cannot write
  them.

## Resolution

_Open._ Worked around on 2026-08-01 in the `finances` repo by retiring a handoff
manually — editing the frontmatter to `superseded` and moving the file with
`git mv` — which reproduces the tool's effect but not any invariant it enforces.


October 16 disposition: remains open. The native replacement path has bounded write
acceptance, but legacy consumer migration, actionable bridge errors, provisioning guidance
and complete mutator coverage remain unverified. The historical transcripts and four
defects above remain unchanged requirements.

### Installed native mutation verification on 2026-10-16

The installed native 0.10.1 client passed fresh MCP cleanup and retirement calls on invented data in an isolated worktree. Cleanup moved one document from a historical layout. It preserved its bytes and repaired its inbound link.

Retirement wrote both status declarations and a tombstone. It then appended a decision without changing the existing decision text. Its keep-file inbound link stayed unchanged.

The final strict check passed with one orphan advisory and no blocking findings. The [acceptance receipt](../research/data/2026-10-16-installed-native-mutations-and-consumers.json) records the launcher hashes, fixture inputs, operations and limits.

The local process inventory found 41 Agent Practice Docs MCP clients using installed native runtime paths. No client was classified as a legacy bridge. All 14 fleet profile directories exist.

This local snapshot does not establish migration on other machines or acceptance for inactive profiles. The maintained primary updater still selects bridge mode. Its reviewed native replacement remains isolated. The report stays open for updater integration and migration verification.

This fixture did not test delete actions, injected rollback failures or CLI-only mutation paths. Historical bridge errors and provisioning requirements remain unverified.
