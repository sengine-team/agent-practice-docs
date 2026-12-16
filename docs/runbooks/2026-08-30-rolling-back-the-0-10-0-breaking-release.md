---
Status: active
Owner: NW
Created: 2026-08-30
Last verified: 2026-12-15
Kind: runbook
Level: I1
---

# Rolling back the 0.10.0 release

This procedure applies to the 0.10.0-to-0.9.6 rollback. Release identifiers and environment prefixes below are those versions’ own. For the 0.15.1 daemon rollback receipt see [current state](../context/current-state.md).

## Agent Index

- **Kind:** runbook
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** how-to
- **Read when:** 0.10.0 is misbehaving in the fleet and you need to go back to 0.9.6, or you are deciding whether rolling back is safe with a mixed-version fleet
- **Search terms:** rollback, revert release, PROTOCOL_VERSION 4, socket cutover, search envelope, mixed fleet, agent-practice-docs-pins.sh, resident VRAM
- **Relates to:** [rolling a release into the fleet](2026-08-30-rolling-an-agent-practice-docs-release-into-the-fleet.md); [the release spec](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md); [retrieval & semantic stack](../architecture/retrieval-semantic.md); [MCP / CLI parity](../architecture/mcp-cli-parity.md)

## Trigger

This procedure targets a historical rollback from 0.10.0 to 0.9.6. Its protocol, probe and
response-shape expectations below belong to those versions. The October 16 audit did not
execute this rollback, and it is not the new-release rollback required by the current
[roadmap](../plans/2026-10-16-roadmap-completion.md). Do not apply it automatically to the
verified 0.10.1 native host and CPU owner. This procedure covers historical wheel and
source-checkout clients; native installations require a separate tested rollback.

Use it when 0.10.0 is installed somewhere in the fleet and either breaking change causes trouble:

- A consumer of `agent_practice_docs_search` or `agent-practice-docs search --json` breaks because the result is now
  `{"retrieval": ..., "results": [...]}` rather than a flat list of rows.
- The embedding daemon misbehaves in a way traced to the busy reply, the scaled request budgets, or
  `PROTOCOL_VERSION = "4"`.

Do not run this for a semantic search that returns `backend: "lexical"` with a `degraded_reason`.
That is the release working: it is reporting a degradation that 0.9.6 hid.

## Preconditions

- You can restore a compatible ref, full commit and wheel SHA in
  `shared-devtools/shell/agentic-docs/agentic-docs-pins.sh`, and can access the preserved wheel.
  Inventory wheel and source-checkout installations separately; pins do not move
  every install method. Native installations are outside this procedure.
- You can reach the host that owns the shared embedding daemon, to stop a stranded one.
- You have installed and loaded-process evidence for each affected consumer. An old pin
  alone does not prove that a source checkout or running MCP process never used 0.10.0.

## Steps

1. Confirm the version each affected container is running. A container reports its own build, not
   the repository's working tree.

   ```
   agentic-docs status
   ```

2. Restore the compatible `AGENTIC_DOCS_REF`, `AGENTIC_DOCS_COMMIT` and `AGENTIC_DOCS_WHEEL_SHA256`
   together for the preserved 0.9.6 artifact, then reinstall affected wheel clients. Move
   source-checkout clients to the older ref separately. A pin change alone does not move
   those checkouts or replace already-loaded processes. Do not use this step for native
   host rollback. The native installer restores a failed activation, but it exposes no
   general rollback command. Test a separate native rollback before a native release.

3. Before stopping a protocol-4 owner, use the [rollout last-client check](2026-08-30-rolling-an-agent-practice-docs-release-into-the-fleet.md#when-the-release-changes-protocol_version)
   to prove no remaining consumer needs it. Keep the owner available during a mixed-version
   rollout while any client still uses it.

   ```
   agentic-docs embed-daemon status
   agentic-docs embed-daemon stop
   ```

   Once the last client has moved, stop that owner using its matching socket configuration.
   A GPU owner retains VRAM; a CPU owner retains RAM. A rolled-back protocol-3 client will
   not use a protocol-4 daemon. Control is owner-only: a connect-only client refuses rather
   than signal another container's process. The commands above must run in the owner.

4. Verify a rolled-back client gets a working daemon of its own version, using the checks below.

## Verification

Verify both historical contracts on each rolled-back consumer. The expected results below
are acceptance criteria, not results executed by the October 16 audit.

`PROTOCOL_VERSION` is part of the socket path key, so `"3"` and `"4"` clients rendezvous on
different sockets and never meet. A rolled-back client connects to a `"3"` daemon, or starts one.
Both versions can therefore run in the fleet at once, which means you can roll back one container
without touching the rest.

```
agentic-docs embed-daemon up
```

Expect `state: "ready"`. On 0.9.6 there is no `probe` field; its absence is the signal that the
rollback took effect.

The search envelope reverses by code revert alone. A consumer pinned to the flat list breaks on
upgrade and should work again with the compatible historical implementation. The current
`assert_find_hits` in `scripts/mcp_startup_smoke.py` checks only the new MCP
`structuredContent.result` envelope. It does not validate the old flat-list shape. Run
the canary from the historical checkout or use an explicitly version-aware check for
old-version acceptance.

```
agentic-docs search "anything" --json
```

Expect a bare JSON list on 0.9.6, and an object with `retrieval` and `results` on 0.10.0.

## Rollback

A container running agent-practice-docs from a checkout uses its checked-out ref and files. Moving
the pin does not move that checkout or reload a process. Observed 2026-08-30, before
any pin bump: the shared container had already followed
`master` onto the `"4"` socket with a resident model, while every wheel-installed client stayed on
`"3"`. Reverting the pin reproduces that split in reverse. To move a checkout-based container too,
check out a `v0.9.6` ref there as well.

To roll forward again, restore the matching 0.10.0 ref, full commit and wheel hash. Then
reinstall or move each consumer through its actual install method. Stop a protocol-3
owner only after its last client has moved, using the same ownership and memory checks
as step 3.

Do not attempt a partial rollback of one half. The busy reply and the `_request_once` return
contract ship together: reverting the protocol bump while keeping the client changes would let a
`"3"` daemon receive requests from a client expecting busy replies it will never send.
