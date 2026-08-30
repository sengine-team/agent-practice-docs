---
Status: active
Owner: NW
Created: 2026-08-30
Last verified: 2026-08-30
Kind: runbook
Level: I1
---

# Rolling a docgraph release into the fleet

## Agent Index

- **Kind:** runbook
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-08-30
- **Audience:** how-to
- **Read when:** a docgraph version is tagged and needs to reach the containers, or a container is running a version you did not expect
- **Search terms:** fleet rollout, docgraph-pins.sh, DOCGRAPH_REF, DOCGRAPH_WHEEL_SHA256, setup-plugins.sh, publish wheel, checkout follows master, two sockets, PROTOCOL_VERSION cutover, profiles.toml
- **Relates to:** [rolling back 0.10.0](2026-08-30-rolling-back-the-0-10-0-breaking-release.md); [retrieval & semantic stack](../architecture/retrieval-semantic.md); [work this repository cannot finish](../process/2026-08-26-host-and-shared-devtools-work.md)

## Trigger

A docgraph version is tagged and pushed, and the containers should run it. Also read this when a
container reports a version you did not expect from `docgraph status`, because the answer is usually
the split described under "A checkout does not follow the pin".

## Preconditions

- The tag exists on `origin` and the working tree at that tag passes its own gate.
- You can write `/cache/shared-ai/docgraph-dist` and edit
  `shared-devtools/shell/docgraph/docgraph-pins.sh`.
- You can bring each devcontainer up. The fleet is 14 profiles in
  `shared-devtools/fleet/profiles.toml`.
- You know whether the release changes `PROTOCOL_VERSION` or a tool's response shape. Both change
  what the rollout has to do, and both are covered below.

## Steps

1. Publish the base wheel from a docgraph-mcp checkout at the tag.

   ```
   ./install.sh --publish-wheel
   ```

   It writes `/cache/shared-ai/docgraph-dist/docgraph_mcp-<version>-py3-none-any.whl`. The script
   refuses to rebuild over an existing wheel of the same version. That refusal is deliberate:
   `uv build` is not byte-reproducible, so a rebuild produces the same filename with a different
   hash, and every client pins that hash. Delete the published wheel if you genuinely need a
   rebuild.

2. Bump three values in `shared-devtools/shell/docgraph/docgraph-pins.sh`.

   ```
   DOCGRAPH_REF="v<version>"
   DOCGRAPH_COMMIT="<full sha of the tagged commit>"
   DOCGRAPH_WHEEL_SHA256="<sha256sum of the new wheel>"
   ```

   Leave `DOCGRAPH_VERSION` alone. It derives from `DOCGRAPH_REF`. Leave `DOCGRAPH_WHEEL_DIR` and
   `DOCGRAPH_PYTHON` alone unless the release changes them.

3. Run the plugin bootstrap in every container. `shell/setup-plugins.sh` is the per-container
   bootstrap: it sources the pins and reconciles that container's plugin set and docgraph install.
   It is idempotent, so running it on a container that is already current is cheap and safe.

   A container has to be running for this. `devcontainer up` is the right way to start one, not
   `docker start`, because only the former runs `postStartCommand`.

4. Verify per container, not once.

   ```
   docgraph status
   ```

   It reports the build actually running inside that container. `install-docgraph.sh` installs with
   `uv tool install --force`, so a stale install is not the failure mode to expect. A wrong
   `DOCGRAPH_WHEEL_SHA256` is: that path exits 1 with `docgraph wheel hash mismatch` rather than
   installing something unexpected.

## Verification

Every container reports the new version from `docgraph status`, and a semantic search returns
`"retrieval": {"backend": "hybrid"}`.

A search that returns `"backend": "lexical"` with a `degraded_reason` is not a failed rollout. It is
the release reporting a degradation that older versions served silently. Read the reason.

## A checkout does not follow the pin

This is the part that surprises people, so check it before concluding a rollout failed.

A container that runs docgraph from a source checkout follows that checkout's `git` state, not
`docgraph-pins.sh`. Only containers installing from the published wheel follow the pin. So merging a
release to `master` moves the checkout-based containers immediately, with no pin bump involved,
while every wheel client stays where the pin puts it.

Observed on 2026-08-30, before the 0.10.0 pin bump. A container running from
`/workspaces/docgraph-mcp` had already followed `master` onto the protocol-4 socket, with a model
resident on `cuda:0` at 1,144,161,280 bytes and an embed less than a minute old. Every wheel client
was still on 0.9.6 and still on the protocol-3 socket. Both daemons were up at once.

To move a checkout-based container, check out the ref there. The pin cannot do it.

## When the release changes PROTOCOL_VERSION

`PROTOCOL_VERSION` is part of the embedding daemon's socket digest, so a bump splits clients onto two
sockets and each side runs its own daemon. That is a feature during a rollout: an old client and a
new daemon can never meet, so containers can move one at a time and a rollback is safe.

Two consequences to plan for.

Both daemons can hold a model at once, so budget the VRAM. Verify the split rather than assuming it,
because a pinned `DOCGRAPH_EMBED_SOCKET_ID` changes the digest's identity component:

```
DOCGRAPH_EMBED_SOCKET_ID=shared-gpu python -c "
from docgraph import embed_daemon as d
a = d.socket_path(); d.PROTOCOL_VERSION = '<old>'; print(a.name, d.socket_path().name)"
```

The old daemon must be stopped by hand once nothing uses it. A shared owner runs with
`--idle-ttl-sec inf`, so it never exits on its own. Stop it from its owning container, and only after
the last client has moved:

```
docgraph embed-daemon status
docgraph embed-daemon stop
```

Daemon control is owner-only. A connect-only client refuses rather than signal another container's
process. Do not stop a daemon whose `last_embed_age_sec` is small: something is using it, and a
graceful stop just makes its owner respawn it.

## When the release changes a tool's response shape

Grep for consumers before moving the pin, not after. For the 0.10.0 search envelope this meant
searching `shared-devtools` for `docgraph_search`, `docgraph search` and `find_docs` in `.py`, `.sh`,
`.js` and `.ts`, which found none. Repositories outside the container you are working in have to be
checked from somewhere that can see them.

## Rollback

See [rolling back the 0.10.0 breaking release](2026-08-30-rolling-back-the-0-10-0-breaking-release.md).
The same shape applies to any release: move the pin back, reinstall the wheel clients, and check out
the older ref in any container that runs from a checkout.
