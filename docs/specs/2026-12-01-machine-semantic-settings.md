---
Status: active
Owner: NW
Created: 2026-12-01
Last verified: 2026-12-01
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: docs/architecture/retrieval-semantic.md
Disposition: One machine settings file decides how semantic search runs, and every client on the machine shares one model.
---

# Machine Semantic Settings

## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-01
- **Audience:** reference
- **Read when:** changing how clients find or start the embedding daemon, adding a
  settings file, or planning remote or GPU embedding owners
- **Search terms:** machine settings, config.toml, semantic mode, shared daemon,
  rendezvous, socket name, install identity, model copies, fallback, lexical only,
  inproc, endpoint, remote embedding, Legion GPU, https, token
- **Relates to:** [retrieval and semantic stack](../architecture/retrieval-semantic.md)
- **Evidence:** `src/agent_practice_docs/semantic/embedding/embed.py`, `src/agent_practice_docs/semantic/daemon.py`,
  `src/agent_practice_docs/core/config.py`

## Problem

Agent Practice Docs will be shared with other developers. Semantic search loads
BAAI/bge-m3, which takes more than 2 GB of memory. Every developer should be able to
run all their tools and repos against one loaded copy of that model, or turn
semantic search off, without learning the daemon's internals.

Today that is hard for three reasons.

**Clients rarely find the same daemon.** A client names its daemon socket from a hash
of the user, device, model, protocol version and an install identity. The install
identity is the client's source path and Python interpreter. The native host
wrapper, each `uvx` plugin environment and a repo's `.venv` therefore look for
different sockets. Each one that can start a daemon starts its own and loads its own
model. On 2026-12-01 the omarchy-main desktop had one model loaded, in the CPU
owner container. Six plugin MCP servers were set to start a second daemon under
`$XDG_RUNTIME_DIR/agent-practice-docs/` on their first semantic search. Clients
share a daemon only when every one of them sets the same
`AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` and socket directory.

**Settings live in environment variables, one client at a time.** About 18
`AGENT_PRACTICE_DOCS_*` variables control semantic behavior. The per-repo
`agent-practice-docs.toml` has no semantic settings, and there is no user or machine
file. Each client sets its own variables: the native wrapper hard-codes daemon
mode with connect-only, and the plugins set nothing. Switching a machine to lexical
search means editing every launcher.

**Some installs cannot start a daemon.** The native host runtime is built without
Torch, so it can only connect to an owner that something else started. When no
owner is running, its search waits on the daemon and then falls back. Nothing tells
the user how to fix it.

The owner also wants to move the model later to the Legion laptop's GPU, which
keeps the desktop GPU free. Today's Unix socket cannot cross machines.

## Goals

- **G1. One model copy per machine.** Every client on a machine that uses the
  shared mode reaches the same daemon for a given model and device. This holds
  whatever its install path, interpreter or repo.
- **G2. One settings file per machine chooses the behavior.** The file selects
  shared daemon, in-process model, or lexical only, and the device.
- **G3. Falling back is a one-line edit.** Changing `mode` in the file changes
  every client on its next start. No launcher or environment edits are needed.
- **G4. A fresh install without a file behaves sensibly.** Shared mode with
  automatic start where the install can run the model, and lexical search with a
  clear reason where it cannot.
- **G5. The file can later point at a remote endpoint without a format change.**
  The remote option is described here but not built.
- **G6. Users can see the effective settings.** A command shows each setting's
  value and where it came from.

## Non-goals

- Implementing the remote endpoint, its HTTP server or its authentication. This
  spec fixes only the settings shape and the rules a later spec must follow.
- Building a GPU owner image. `compose.gpu.yaml` in shared-devtools stays as it is.
- Replacing the daemon with Ollama, TEI or another embedding server.
- Semantic settings per repo. Repos keep `agent-practice-docs.toml` for indexing
  rules only.
- Rolling the change out to devcontainers or the fleet pins.

## Anti-goals

- **A client silently loads a second model copy.** A failure in shared mode must
  never quietly switch that client to in-process loading. It falls back to
  lexical and says so.
- **The file silently loses to a stale variable.** When an environment variable
  overrides the file, the settings command and `status` say so.

## Approaches

Three approaches were considered on 2026-12-01.

- **A. A machine settings file over today's daemon, with an endpoint field for
  later.** (chosen) It fixes the duplicate copies with the least change, needs no
  extra installs for the default, and leaves a path to standard embedding servers
  through the later HTTP endpoint.
- **B. Replace the daemon with a standard embedding server such as Ollama or
  TEI.** It would delete much custom daemon code and handle GPU and remote use.
  Rejected for now: every user would have to install and run a server before
  semantic search works, and its vectors differ slightly, forcing index rebuilds.
  Approach A's HTTP endpoint keeps this option open.
- **C. Keep the Unix socket and reach other machines through SSH forwarding.**
  It needs no network code. Rejected: the tunnel must stay up, and when it drops,
  search falls back to lexical without an obvious cause.

For the later remote endpoint the owner accepted HTTP over a custom TCP protocol.
Standard embedding servers speak it, standard tools can put HTTPS in front of it,
and `curl` can check it. The owner noted this is acceptable for now.

## Design

### The settings file

The file is TOML. Clients read the first of these that exists:

1. The path in `AGENT_PRACTICE_DOCS_CONFIG`.
2. `${XDG_CONFIG_HOME:-~/.config}/agent-practice-docs/config.toml`.
3. `/etc/agent-practice-docs/config.toml`.

Only one file is read. Values are not merged across files. A missing file means
built-in defaults.

- A relative `AGENT_PRACTICE_DOCS_CONFIG` is resolved against the working directory
  when the settings are looked up, so every report and cache uses an absolute path.
  Set it to an absolute path when several MCP servers in different repos must agree.
- Only a missing entry counts as absent. A file whose directory cannot be searched
  is an error that names the path, not a silent skip to the next file.
- When no home directory can be found, because `HOME` is unset and the user ID has
  no passwd entry, the user file is skipped. Messages then name "the user settings
  file (home directory unknown)".

```toml
[semantic]
mode = "shared"       # shared | inproc | lexical
device = "auto"       # auto | cpu | cuda
endpoint = "auto"     # auto | unix:///absolute/path.sock
start = "auto"        # auto | never
unload_after = "15m"  # how long an idle daemon keeps the model loaded; "never" keeps it
```

- `mode = "shared"` uses one daemon for the machine. Unlike today's forced daemon
  mode, a failure degrades to lexical with a reason. It never loads in-process.
- `mode = "inproc"` loads the model inside the client process. It is for a user
  with one tool and no wish to run a daemon. Each client that runs it loads its own
  copy, and the settings command says so.
- `mode = "lexical"` never imports Torch or contacts a daemon. It maps to today's
  `disabled`.
- `device` keeps today's `auto | cpu | cuda` policy.
- `endpoint = "auto"` uses the machine socket described below. An explicit `unix://`
  path makes every client connect to exactly that socket, with no name computed.
  This is how a container or sandbox shares a daemon whose socket lives elsewhere.
- `start = "auto"` lets a client that has the model dependencies start the daemon
  when none is running. `start = "never"` connects only, which is today's
  connect-only role.
- `unload_after` maps to today's model idle timeout. The daemon process itself
  stays up, as `AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC=-1` does today, so the socket
  remains a stable meeting point.

Unknown keys and invalid values are errors that name the file and the key. A
typo must not quietly select a default.

### Precedence of environment variables, the file and defaults

An environment variable that is set overrides the file value it maps to. Then the
file applies, then the built-in default. Containers, tests and one-off runs keep
working through variables. A variable counts as set only when it has a non-empty
value that today's code acts on. For example, `CONNECT_ONLY=0` does not override
`start`.

| File key | Variables that override it, in order | Notes |
|----------|--------------------------------------|-------|
| `mode` | `AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1`, then `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` | `SEMANTIC_MODE=daemon` keeps today's meaning: failures raise `SemanticDaemonError`. File `shared` degrades instead. `SEMANTIC_MODE=auto` maps to `shared`. |
| `device` | `AGENT_PRACTICE_DOCS_EMBED_DEVICE` | |
| `endpoint` | `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`, `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` | Either variable means the client computes its socket name as today, ignoring an explicit file endpoint. |
| `start` | `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1` | Maps to `never`. |
| `unload_after` | `AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC` | |

`AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC`, the request deadlines and the batch
size keep working as variables. They get no file keys in this spec. Under file
settings the daemon process defaults to staying up, as `IDLE_TTL_SEC=-1` does
today. An explicitly set `IDLE_TTL_SEC` still lets it exit.

`AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK=inproc` is honored only when set as a
variable. The built-in default is `shared`, so with no file and no variables a
client never falls back to loading the model in-process. Today's `auto` default
could. This is a deliberate behavior change for G1.

### One socket per machine

When the effective endpoint is `auto`, the socket name no longer includes the
install identity. It is a hash of the user ID, device component, model ID, model
revision, dimensions and protocol version. Any two installs of a compatible
version on the machine therefore compute the same socket. `PROTOCOL_VERSION`
already keys the socket, so incompatible clients still never meet.

The socket directory keeps today's order: `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`,
then `$XDG_RUNTIME_DIR/agent-practice-docs`, then `/tmp/agent-practice-docs-<uid>`.

`AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` still adds its token when set. Existing
deployments that pin it keep their socket names.

### Starting the daemon

An explicit `unix://` endpoint is always connect-only, whatever `start` says. That
socket usually belongs to another container or sandbox, so the client never
spawns there, never removes stale files there, never changes the socket's mode,
and `embed-daemon stop` and `kill` refuse it, as they refuse connect-only targets
today.

`start = "never"` never spawns, from the file or from
`AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1`. That includes the explicit
`embed-daemon up`, `warm` and `start` commands.

Under `endpoint = "auto"` and `start = "auto"`, a client whose install has the
model dependencies starts the daemon as today, under the existing lock. An install
without them cannot start one. It treats `auto` as connect-only.

When nothing is running and the client may not start a daemon, it reports one of
three messages, chosen by the cause. Search continues lexically with that reason.
A connect-only failure is not prefixed with "embedding daemon could not be
started", because the client never tried to start one.

- **No semantic extra** (`start = "auto"`, `endpoint = "auto"`):
  `no shared embedding daemon at <socket>; start one with agent-practice-docs
  embed-daemon up from an install with the semantic extra, or set mode = "lexical"
  in <file>`
- **`start = "never"` from the file:** `no shared embedding daemon at <socket>;
  this client only connects (start = "never"). Start the daemon's owner, or set
  start = "auto" or mode = "lexical" in <file>`. When the cause is the variable,
  the message names it instead: `no shared embedding daemon at <socket>; this
  client only connects (AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1). Start the
  daemon's owner, or unset AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY, or set
  mode = "lexical" in <file>`
- **Explicit endpoint:** `no shared embedding daemon at <socket>; this endpoint is
  set in <file>, so only its owner can start it. Start that daemon, or set
  mode = "lexical" in <file>`

`<file>` is the file in effect. With no file in effect it is the user path from the
lookup order, or "the user settings file (home directory unknown)".

### Stopping the daemon

One daemon serves every install on the machine, so any install may stop or kill
it, including a Torch-free one. `embed-daemon stop` and `kill` bind to the socket
path, the nonce and the daemon's own command line, not to the install that started
it. On Linux the recorded PID's `/proc/<pid>/cmdline` must contain
`agent_practice_docs.embed_daemon`, `serve` and `--socket <this socket>`, so a
reused PID is refused. `kill` also still requires the exact recorded command line.
Where `/proc` is unavailable, the metadata checks apply without the old
source-path comparison.

Only the settings make a client refuse: `start = "never"` or an explicit endpoint.
Both commands take `--socket PATH` to target another daemon that `config show`
lists, under the same checks.

### Settings inside the daemon

A spawned daemon reads the same settings file when it starts, with the same
precedence, so its `unload_after` comes from the file, not only from whichever
client spawned it. An owner that does not read the host's file, such as the
omarchy-main container, keeps its own settings. The daemon reports its effective
`unload_after` in its status reply. `config show` prints that value next to the
file's value and flags a difference, as device mismatches are warned today.

### Seeing the effective settings

A new command, `agent-practice-docs config show`, prints each semantic setting, its
effective value and its source: environment, the file path, or default. It also
prints the socket path the client would use and whether a daemon answers there.
It starts nothing. It prints `unload_after` as a duration, such as `15m`, `90s` or
`never`. It warns when shared mode cannot work on this platform because daemon IPC
is unsupported, and suggests `mode = "inproc"`. `status` gains a
`semantic_settings_source` field naming the file in effect, and lists any setting
an environment variable overrides under `semantic_overrides`.

### Rollout on this machine (omarchy-main)

The omarchy-main rollout is a separate plan, done after the release that ships
this feature. 0.14.1 has no settings file support, so the rollout cannot start
earlier. The wrapper and container definitions live in shared-devtools, so the
native-wrapper check belongs to that rollout, not to this repo's test suite.

The MVP on omarchy-main:

- `~/.config/agent-practice-docs/config.toml` sets `mode = "shared"`,
  `device = "cpu"`, `start = "never"`, and an explicit `unix://` endpoint for the
  owner's socket.
- The CPU owner container is rebuilt from the 0.14.1 or later wheel. It is the
  only daemon. Docker Compose starts it at boot and keeps it up, which is why
  clients here use `start = "never"`.
- The native wrapper bind-mounts the settings file read-only into its sandbox and
  sets `AGENT_PRACTICE_DOCS_CONFIG`. Its hard-coded semantic variables are removed
  so the file decides.
- The Claude and Codex plugins read the file from the user's home with no change.
- The owner container's entrypoint in shared-devtools must import `ensure_daemon`
  from `agent_practice_docs.embed_daemon_control`. The old `embed_daemon` module no
  longer defines it.

### The later remote endpoint

A later spec adds `endpoint = "https://…"`. These rules apply to it now, so the file
shape does not change:

- The client speaks the OpenAI-style `POST /v1/embeddings` API, so the endpoint
  may be this project's daemon or another server.
- `https://` is the normal form. On the owner's machines, `tailscale serve` provides
  the certificate. Plain `http://` is refused unless the host is loopback or a
  Tailscale address in 100.64.0.0/10.
- Every remote endpoint requires a token, read from `token_file` in `[semantic]`.
- The endpoint must report its model ID, revision and dimensions. A client refuses
  vectors whose identity differs from its index's `vec_meta`.

## Error handling

- **Invalid file.** Every command that reads settings fails with the file path,
  key and reason. `config show` prints the same error and exits nonzero.
- **Shared daemon unreachable.** Search and indexing continue lexically. Results
  carry today's `degraded_reason`, naming the socket and the fix. The fix depends
  on the cause: a missing semantic extra, `start = "never"` or an explicit
  endpoint. The three messages are listed under "Starting the daemon". Under
  `start = "auto"` with the semantic extra, the client first tries to start the
  daemon, as today.
- **No daemon IPC on this platform.** macOS has no `SO_PEERCRED`, so the daemon
  cannot check a peer's user ID. Shared mode then answers lexically with a reason
  naming the platform, and never sends a daemon request. `mode = "inproc"` still
  loads in-process, and `SEMANTIC_MODE=daemon` still raises.
- **Mode `inproc` without the semantic extra.** Lexical, with a reason naming the
  missing extra.
- **Settings change while a daemon runs.** A `device` or model change selects a
  different socket, so a new daemon starts and the old one unloads its model on its
  own timer. `config show` lists daemons it can see on other sockets in the same
  directory, so the user can stop them.

## Testing

- **Parsing and precedence:** file lookup order, one file only, environment
  overrides, unknown keys and bad values rejected with the key named.
- **One socket:** two installs with different source paths and interpreters
  compute the same socket under `endpoint = "auto"`. Setting
  `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` still changes it.
- **One model copy, end to end:** two client processes from different installs
  search against one daemon. The daemon reports exactly one model load.
- **Fallbacks:** `lexical` never imports Torch. `inproc` never touches the socket
  directory. `shared` with no daemon and `start = "never"` returns lexical results
  with the reason text above, and never loads in-process.
- **Base install:** a Torch-free install under `start = "auto"` does not try to
  spawn, and reports the fix.
- **Settings command:** `config show` reports sources correctly and starts nothing.
- **Explicit endpoint:** an explicit `unix://` endpoint with `start = "auto"` and no
  listener never spawns, never removes files there, and is refused by
  `embed-daemon stop`.
- **Variable mapping:** each row of the precedence table, including that
  `SEMANTIC_MODE=daemon` still raises and that no default path reaches the
  in-process fallback.
- **Daemon settings:** a spawned daemon reports the file's `unload_after`, and
  `config show` flags a daemon whose value differs.
- **Native wrapper (in the omarchy-main rollout):** with the file bound in, the
  sandboxed CLI reports the file as its source.

## Adversarial Review

- **Dropping the install identity lets different versions share a daemon.** Two
  versions with the same protocol version now meet. Today the protocol version
  already guards wire compatibility, and pinned socket IDs already allow this
  across containers. A release that changes the vectors or the wire must raise
  `PROTOCOL_VERSION`, as the existing rollout runbook requires.
- **A per-user socket does not cover other users.** The socket is in a 0700
  directory keyed by user ID. Two users on one machine get two copies. That is
  acceptable for the MVP. The `/etc` file lets an administrator point every user at
  one explicit endpoint later, with a permission change this spec does not cover.
- **Sandboxes and containers cannot see `~/.config`.** The native wrapper clears
  its environment and replaces `HOME`, so it must bind the file explicitly. A
  container must mount the file or set variables. `config show` inside the client
  is how to check.
- **Stale variables can override the file.** Existing wrappers and container
  definitions set semantic variables today. The status field and `config show`
  make this visible. The omarchy-main rollout removes them from the native
  wrapper.
- **`inproc` mode breaks the one-copy goal on purpose.** It exists for users who
  want no daemon. The settings command warns that each client loads its own copy.
- **The remote phase adds a network trust boundary.** Document text leaves the
  machine. The rules above require HTTPS or a Tailscale address, plus a token.
  The later spec must also cover token rotation and what the daemon logs.

## Resolution

Accepted on 2026-12-01 by the owner in a Claude Code session in agent-practice-docs, with approach A and the builder's calls recorded above. The omarchy-main rollout is a separate plan after the release that ships this feature.

[Machine Semantic Settings](../plans/2026-12-01-machine-semantic-settings.md)
