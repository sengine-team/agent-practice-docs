---
Status: active
Owner: NW
Created: 2026-08-30
Last verified: 2026-08-30
Kind: runbook
Level: I1
---

# Rolling back the 0.10.0 release

## Agent Index

- **Kind:** runbook
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-08-30
- **Audience:** how-to
- **Read when:** 0.10.0 is misbehaving in the fleet and you need to go back to 0.9.6, or you are deciding whether rolling back is safe with a mixed-version fleet
- **Search terms:** rollback, revert release, PROTOCOL_VERSION 4, socket cutover, search envelope, mixed fleet, docgraph-pins.sh, resident VRAM
- **Relates to:** [rolling a release into the fleet](2026-08-30-rolling-a-docgraph-release-into-the-fleet.md); [the release spec](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md); [retrieval & semantic stack](../architecture/retrieval-semantic.md); [MCP / CLI parity](../architecture/mcp-cli-parity.md)

## Trigger

Run this when 0.10.0 is installed somewhere in the fleet and either of its two breaking changes is
causing trouble:

- A consumer of `docgraph_search` or `docgraph search --json` breaks because the result is now
  `{"retrieval": ..., "results": [...]}` rather than a flat list of rows.
- The embedding daemon misbehaves in a way traced to the busy reply, the scaled request budgets, or
  `PROTOCOL_VERSION = "4"`.

Do not run this for a semantic search that returns `backend: "lexical"` with a `degraded_reason`.
That is the release working: it is reporting a degradation that 0.9.6 hid.

## Preconditions

- You can edit `DOCGRAPH_COMMIT` or the pin in `shared-devtools/shell/docgraph/docgraph-pins.sh`,
  which is where a container's version actually comes from.
- You can reach the host that owns the shared embedding daemon, to stop a stranded one.
- You know which containers already reinstalled 0.10.0. A container still on the old pin never ran
  it.

## Steps

1. Confirm the version each affected container is running. A container reports its own build, not
   the repository's working tree.

   ```
   docgraph status
   ```

2. Move the pin back to the last 0.9.6 commit and reinstall the affected containers. Reverting the
   pin is the rollback; nothing in the repository working tree needs reverting for a container to
   go back.

3. Stop any embedding daemon left resident from 0.10.0. This is the one step that is easy to miss
   and the only one that costs anything.

   ```
   docgraph embed-daemon status
   docgraph embed-daemon stop
   ```

   A `"4"` daemon holds its model in VRAM, and no rolled-back client will ever connect to it, so it
   sits there occupying GPU memory until something stops it. Daemon control is owner-only: a
   connect-only client refuses rather than signal another container's process, so run this from the
   owner.

4. Verify a rolled-back client gets a working daemon of its own version, using the checks below.

## Verification

Both breaking changes reverse cleanly, and for the same reason in the daemon's case.

`PROTOCOL_VERSION` is part of the socket path key, so `"3"` and `"4"` clients rendezvous on
different sockets and never meet. A rolled-back client connects to a `"3"` daemon, or starts one.
Both versions can therefore run in the fleet at once, which means you can roll back one container
without touching the rest.

```
docgraph embed-daemon up
```

Expect `state: "ready"`. On 0.9.6 there is no `probe` field; its absence is the signal that the
rollback took effect.

The search envelope reverses by code revert alone. A consumer pinned to the flat list breaks on
upgrade and works again on revert. The in-repository canary is `assert_find_hits` in
`scripts/mcp_startup_smoke.py`, which asserts the shape both ways.

```
docgraph search "anything" --json
```

Expect a bare JSON list on 0.9.6, and an object with `retrieval` and `results` on 0.10.0.

## Rollback

A container that runs docgraph from a checkout follows `master`, not the pin, so moving the pin does
not move it. Observed 2026-08-30, before any pin bump: the shared container had already followed
`master` onto the `"4"` socket with a resident model, while every wheel-installed client stayed on
`"3"`. Reverting the pin reproduces that split in reverse. To move a checkout-based container too,
check out a `v0.9.6` ref there as well.

Rolling this rollback forward again is just moving the pin back to 0.10.0 and reinstalling. Stop the
`"3"` daemon on the way, for the same VRAM reason as step 3 in reverse.

Do not attempt a partial rollback of one half. The busy reply and the `_request_once` return
contract ship together: reverting the protocol bump while keeping the client changes would let a
`"3"` daemon receive requests from a client expecting busy replies it will never send.
