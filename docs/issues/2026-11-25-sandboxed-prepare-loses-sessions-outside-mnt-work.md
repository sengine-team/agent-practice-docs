---
Status: active
Owner: agent-practice-docs
Created: 2026-11-25
Last verified: 2026-12-18
Kind: issue
Level: I1
---

# The installed agent-practice-docs reports success for writing sessions the caller never sees

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-18
- **Resolution:** Open
- **Severity:** High — `writing prepare` loses the session folder silently and exits 0
- **Affected version:** agent-practice-docs 0.12.0 (`bd6475a`) run through the native host launcher
  `agent-practice-docs-host` from shared-devtools `e209f6e`, on local-desktop
- **Read when:** `agent-practice-docs writing prepare` succeeds but its session folder is missing,
  `verify-edit` cannot read a session that `prepare` reported, or a file outside `/mnt/work`
  gives "file not found" although it exists.
- **Search terms:** sandbox, bwrap, bubblewrap, agent-practice-docs-host, session folder missing,
  writing prepare, verify-edit, file not found, /mnt/work, /mnt/scratch, /tmp, lost writes
- **Relates to:** [writing standard and freeze contract](../architecture/writing-standard.md);
  [local-desktop agent-practice-docs setup](2026-10-12-local-desktop-agent-practice-docs-setup.md)

## Summary

The installed agent-practice-docs runs inside a sandbox that shows it only the project mounts,
`/mnt/work` and `/mnt/workspace`. When `agent-practice-docs writing prepare` is given a session folder
anywhere else, it writes the folder inside the sandbox, reports success and exits 0. The
folder vanishes when agent-practice-docs exits, so the caller never sees it, and a later `verify-edit`
fails. Agent Practice Docs should refuse such a path with a plain error instead.

The agent session that switched the writing-docs scripts to the new engine on 2026-11-24
found this. It is reproduced below with 0.12.0.

## Impact

- **Silent loss.** The caller gets a success reply that names a session folder, a candidate
  and a brief. None of them exist on the host.
- **Common paths are affected.** Agents often put scratch work in `/tmp`, the home folder or
  `/mnt/scratch`. All three are lost.
- **The failure shows up later and elsewhere.** The next step, `verify-edit`, fails with
  "The session folder or the source file could not be read." That message doesn't point
  back to the cause.
- **Workarounds exist but must be known.** The writing-docs scripts now check that a
  reported session exists on the host, and they keep sessions in
  `<git common dir>/writing-sessions/<name>`, which is inside `/mnt/work`. A file outside
  any repo has no such folder, so its session still goes to scratch, and its result is
  marked unverified.

## Environment / versions

```
agentic-docs-mcp 0.12.0, commit bd6475aa8d3c411b0ad641027ee4e760d79a2dd5
runtime  /home/local-user/.local/share/agentic-docs-host/0.12.0-9db7784cc2d7
launcher /home/local-user/.local/bin/agentic-docs -> agentic-docs-host (shared-devtools e209f6e,
         services/agentic-docs-cpu/bin/agentic-docs-host)
host     local-desktop, Arch Linux, bwrap
repo     /mnt/work/projects/agentic-docs
```

## Evidence

### 1. `prepare` exits 0 and the session folder does not exist

```
$ cd /mnt/work/projects/agentic-docs
$ S=/mnt/scratch/morning-2026-11-24/release-agentic-docs/repro-session-1593656
$ agentic-docs writing prepare docs/architecture/writing-standard.md --repo . --session $S --json
# exit 0; the reply has schema agentic_docs.writing.session/1 and names
#   "session":   "/mnt/scratch/.../repro-session-1593656"
#   "candidate": "/mnt/scratch/.../repro-session-1593656/candidate.md"
#   "brief":     "/mnt/scratch/.../repro-session-1593656/brief.md"
$ ls $S
ls: cannot access '/mnt/scratch/.../repro-session-1593656': No such file or directory
$ agentic-docs writing verify-edit $S --session-sha256 <session_sha256 from the reply> --json
Error: The session folder or the source file could not be read.
# exit 2
```

This proves that `prepare` reports a session it did not deliver.

### 2. The same happens in `/tmp` and the home folder

This is Evidence 1 with only `--session` changed.

```
/tmp/agentic-docs-repro-1596829       prepare exit=0  exists on host: no
/home/local-user/agentic-docs-repro-1596829  prepare exit=0  exists on host: no
```

### 3. Inside `/mnt/work`, and without the sandbox, the session is delivered

- A session under `<git common dir>/writing-sessions/` through the same installed launcher
  exits 0 and holds `brief.md`, `candidate.md`, `contract.json`, `manifest.json`, `scan.json`
  and `source.snapshot`.
- The same `prepare` from the source checkout, with `uv run agent-practice-docs`, writes all six files
  to a session folder in `/mnt/scratch`.

So the fault is in the sandboxed install, not in the writing engine.

### 4. A source file outside `/mnt/work` fails loudly, with a misleading message

```
$ agentic-docs writing check /mnt/scratch/morning-2026-11-24/release-agentic-docs/outside.md --format json
error: file not found: /mnt/scratch/morning-2026-11-24/release-agentic-docs/outside.md
# exit 2, although the file exists on the host
```

## Root-cause hypotheses

1. **(Most likely) Writes outside the bound folders land in the sandbox's own temporary
   root.** The launcher starts agent-practice-docs with `bwrap --unshare-all`. It binds only
   `/mnt/work`, `/mnt/workspace`, the runtime, the Python install and a read-only socket
   folder. It also gives agent-practice-docs a fresh `--tmpfs /tmp` and sets `HOME` to
   `/tmp/agent-practice-docs-home`. Bubblewrap builds the new root on a temporary filesystem.
   So `mkdir -p /mnt/scratch/...` or `/home/local-user/...` succeeds there, and `/tmp/...` succeeds
   on the private `/tmp`. The sandbox discards all of it when it exits. Every
   observation above fits, and the launcher's argument list confirms the binds.
2. **agent-practice-docs has no way to tell.** Nothing tells agent-practice-docs which paths the caller can see.
   `prepare` creates the folder with `mkdir(parents=True, exist_ok=True)` in
   `src/agent_practice_docs/writing/session.py`, and the creation succeeds, so agent-practice-docs has no error
   to report.

## Defects to fix

1. **`prepare` reports success for a session the caller cannot see** (Primary). It should
   refuse, exit 2 and write nothing.
2. **"file not found" for a file outside the sandbox's view** is misleading. The message
   should say that agent-practice-docs cannot see that folder and name the folders it can see.
   `check`, `prepare`, `link-commits` and `frozen-regions` all print it, at `cli.py` lines
   1611, 1687, 1777 and 1837.
3. **The launcher doesn't tell agent-practice-docs what the caller can see, and lets stray writes
   succeed.** This half belongs to shared-devtools, which owns `agent-practice-docs-host`.

## Proposed fix: fail loudly when a path is outside the sandbox's view

1. **The launcher tells agent-practice-docs what the caller can see.** `agent-practice-docs-host` sets a new
   variable, `AGENT_PRACTICE_DOCS_VISIBLE_ROOTS`, to the folders it binds read-write and shares with
   the host. It builds the value at run time: the `$workspace_root` it chose, `/mnt/work`
   or `/mnt/workspace`, plus the `/mnt/workspace` alias it also binds. It is not a fixed
   string. The launcher lives in shared-devtools, so this half is a shared-devtools change.
2. **agent-practice-docs refuses paths outside those folders.** When `AGENT_PRACTICE_DOCS_VISIBLE_ROOTS` is set,
   one shared helper checks every path the writing commands read or write for the caller:
   - the source file argument of `check`, `prepare`, `link-commits` and `frozen-regions`;
   - their path options, `--repo`, `--profile`, `--definition-source` and `--link-source`;
   - the `--session` folder of `prepare`;
   - the session folder of `verify-edit`, and the source file that `--apply` writes.

   The helper resolves each path first, including relative paths, `..` and symlinks, and
   then tests it against the visible folders. It runs before the existing `is_file()`
   tests and before the repo is looked up, so a file that exists on the host but outside
   the view gets the new message, not "file not found". A refused path exits 2 and
   nothing is written, like the other refusals. A suggested message:

   ```
   error: the session folder /mnt/scratch/x is outside what this agentic-docs can see
   (/mnt/work, /mnt/workspace). Anything written there is lost when agentic-docs exits.
   Use a folder under one of those, such as <git common dir>/writing-sessions/<name>.
   ```

   When the variable is unset, as in a source checkout, a container or a test, nothing
   changes.
3. **As a second guard, the launcher makes the sandbox's root read-only.** Adding
   `--remount-ro /` after the binds should make a stray write outside the bound folders
   fail with a read-only error instead of succeeding. This alone is not enough, because
   the private `/tmp` stays writable. It is untested.

Two other options were considered and set aside:

- **Binding more folders, such as `/mnt/scratch`, home or `/tmp`.** This widens what the
  sandbox can reach, and `/tmp` cannot be shared without giving up the private one.
- **Guessing from inside agent-practice-docs whether a folder is on the sandbox's temporary root.**
  It depends on filesystem details and would break in containers.

## Next steps

1. Add the shared `AGENT_PRACTICE_DOCS_VISIBLE_ROOTS` helper and call it from every writing command
   listed above. Test a path inside, a path outside, the variable unset, a relative path,
   a `..` path and a symlink that leads out. Also test a file that exists on the host but
   is outside the view, and expect the new message instead of "file not found".
2. Export `AGENT_PRACTICE_DOCS_VISIBLE_ROOTS` from shared-devtools' `agent-practice-docs-host`, then rerun the
   reproduction in Evidence 1 and 2 and expect exit 2 with nothing written.
3. Try `--remount-ro /` in the launcher and check that the MCP server, search and the
   socket mount still work.

## What is NOT broken (to scope the fix)

- **The writing engine itself.** Sessions inside `/mnt/work`, and every session from an
  unsandboxed source checkout, are complete.
- **Reading files outside `/mnt/work`.** It already fails loudly, with exit 2. Only its
  message needs fixing.
- **MCP.** The MCP server offers no session tool, so it cannot create a lost session.
  `agent_practice_docs_writing_check` writes nothing.

## Resolution

_Open._ The repository half is fixed; the launcher half is not verified.

`cf8207f` (2026-11-29) added `_writing_path` to
`src/agent_practice_docs/interfaces/cli/writing_commands.py`. When the launcher sets
`AGENT_PRACTICE_DOCS_VISIBLE_ROOTS`, a writing path outside those roots now exits 2 with a
message naming the visible roots, instead of exiting 0. A relative path is resolved against
`AGENT_PRACTICE_DOCS_HOST_CWD`. `tests/interfaces/cli/writing/test_writing_visible_paths.py`
covers this behavior.

The refusal only works when the launcher exports the variable. The launcher lives in
shared-devtools, and no installed launcher has been checked to set it. Close this issue after
an installed launcher run shows `writing prepare` refusing a session folder outside the
visible roots.
