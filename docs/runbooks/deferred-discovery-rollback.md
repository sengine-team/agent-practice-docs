---
Status: active
Owner: agent-practice-docs
Created: 2026-12-28
Last verified: 2026-12-28
Kind: runbook
Level: I1
---

# Roll back the deferred-discovery release

## Agent Index

- **Kind:** runbook
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-28
- **Audience:** how-to
- **Read when:** deciding whether to revert the release that added protocol 4 and the search envelope, or cleaning up after a rollback.
- **Search terms:** rollback, release revert, PROTOCOL_VERSION 4, PROTOCOL_VERSION 3, embed socket digest, resident daemon VRAM, search envelope, flat list, mcp_startup_smoke, release-pin
- **Relates to:** [the implementation plan, Task 9](../plans/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md); [the semantic architecture](../architecture/retrieval-semantic.md)
- **Evidence:** `src/agent_practice_docs/semantic/daemon_files.py`, `scripts/mcp_startup_smoke.py`, `release-pin.txt`, `justfile`

## This repository cannot produce a protocol-3 build

A rollback to protocol 3 needs a build from outside this repository. The deferred-discovery work
shipped in 0.10.0. This repository's history starts later, at `444e239` ("Initial public
release"), and that commit already sets `PROTOCOL_VERSION = "4"` and returns the search envelope.
`git log -S'PROTOCOL_VERSION = "3"' --all -- src` finds no commit. Without `-- src` it finds
`444e239`, where the string appears in the implementation plan, and `7bd0fad`, which added this
runbook. No commit, branch or tag here has protocol 3 in source.

Every ref you can install from this repository is therefore protocol 4 with the envelope:

- `release-pin.txt` pins installs to `444e2393280d1203bbc26854b47646eb7147713f`.
- `master` is at 0.15.1 in `pyproject.toml`.

So "revert the release" here means one of two things:

- **Return to the release pin.** Install `444e239`. This undoes later changes but keeps protocol 4
  and the envelope. Nothing in the rest of this runbook applies.
- **Return to protocol 3.** Install a pre-0.10.0 build, such as a saved wheel or the private
  history. Follow the steps below.

## Why both protocols can run at once

The socket name is a digest that includes the protocol version. `socket_path` in `daemon_files.py`
hashes the uid, device component, model id, revision, dimensions, `protocol_version` and socket
partition, and names the socket `embed-<digest>.sock`. A protocol-3 client and a protocol-4 client
on the same machine compute different sockets. A rolled-back client connects to a protocol-3
daemon and never reaches a protocol-4 one, so both versions can run in the fleet during a staged
rollback.

The metadata check backs this up. `_parse_metadata_payload` rejects a metadata file whose
`protocol` field is not the client's own version.

An explicit `endpoint` setting overrides the digest and names one socket exactly. Two versions
configured with the same endpoint would share a socket. Give each version its own endpoint, or
unset it, before running both.

## The cost: a resident protocol-4 daemon keeps its VRAM

A protocol-4 daemon left running holds the model in VRAM, and no rolled-back client will ever use
it. It exits on its own only after its idle timeout, and a machine settings file can keep the
process up longer. The rollback therefore includes stopping it, using a protocol-4 client, before
or after you install the old build.

## Consumers of the search envelope

Search results changed shape in 0.10.0. Both the MCP tool and the CLI return an envelope with a
`results` list and a `retrieval` object that carries `backend` and `degraded`. Earlier releases
returned a flat list of hits.

- A consumer pinned to the flat list broke on upgrade and works again after a revert to protocol 3.
- A consumer that reads the envelope breaks after that revert.

`scripts/mcp_startup_smoke.py` is the in-repo canary. Its `assert_find_hits` requires the envelope,
so it fails against a protocol-3 build. That failure is expected after a rollback.

## Trigger

Run this runbook when the owner decides to take a machine or the fleet back to a pre-0.10.0 build.
A rollback is a release action. Do not start it without that decision.

## Preconditions

- The owner has approved the rollback.
- You have a pre-0.10.0 build to install. This repository has none.
- A protocol-4 `agent-practice-docs` is still installed, so you can stop its daemon.

## Steps

1. List the daemons with the protocol-4 client. The command is read-only and starts nothing.

   ```bash
   agent-practice-docs config show
   agent-practice-docs embed-daemon status
   ```

2. Stop the protocol-4 daemon. For a socket that `config show` lists under other daemons, pass it
   with `--socket`.

   ```bash
   agent-practice-docs embed-daemon stop
   agent-practice-docs embed-daemon stop --socket <path>
   ```

   If it does not exit, `embed-daemon kill` signals the recorded process after checking its
   private metadata.
3. Install the pre-0.10.0 build in place of the protocol-4 one.
4. Leave the `endpoint` setting unset, or give it a value no protocol-4 install uses.
5. Update or pin every consumer that reads the search envelope.

## Verification

- `agent-practice-docs embed-daemon status` from the protocol-4 client reports no running daemon.
  If you no longer have that client, check the socket directory for its `embed-<digest>.sock`.
  The directory is `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`, else `$XDG_RUNTIME_DIR/agent-practice-docs`,
  else `/tmp/agent-practice-docs-<uid>`.
- `nvidia-smi` shows no protocol-4 daemon process holding memory.
- A search from the old build returns a flat list.

## Rollback

To undo this rollback, install the protocol-4 build again from `release-pin.txt` or `master`.
The old protocol-3 daemon then sits idle on its own socket. Stop it with the old client, or let its
idle timeout end it, for the same VRAM reason as above.
