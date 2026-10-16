---
Status: active
Owner: docgraph
Created: 2026-08-27
Last verified: 2026-10-16
Kind: architecture
Level: C1
---

# Writing Standard & Freeze Contract

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-10-16
- **Read when:** you need how docgraph ships the writing standard as package
  data, what makes a region of a document frozen, or what a consumer in another
  repo can and cannot rely on.
- **Search terms:** writing standard, communication standard, avoided words,
  doc-editing addendum, standard_version, frozen regions, FrozenRegion, freeze
  contract, compute_frozen_regions, writing verify, docgraph writing, vendored
  pin, pin_sha256.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map.

## docgraph is the source of the standard, and it ships inside the package

Three Markdown files live under `src/docgraph/writing/data/` and travel in the
wheel. `communication-standard.md` is the readability standard,
`avoided-words.md` is the word-level blocklist, and `doc-editing-addendum.md`
adds the two rules that apply when editing an existing document rather than
writing new prose. They are read only through `importlib.resources`, so an
editable checkout and an installed wheel resolve them identically.

Every loader strips YAML frontmatter before returning, so a caller receives prose
and never the metadata.

## One version stamp, not three

All three files carry `standard_version: 1` in their own frontmatter, but
`standard_version()` reads **only** `communication-standard.md`. That one integer
is the version of the whole set. A consumer vendoring `avoided-words.md` cannot
obtain a version specific to it.

The version reader uses an anchored regex. It does not use a YAML parser. The
first line must become `---` after stripping whitespace. It returns the first
`standard_version: <digits>` row before the closing fence, or before end of file
if the fence is unclosed. Quoted values, trailing comments and non-integers do
not match. Without a matching row, it raises `ValueError`. The content loader
separately requires a closing fence before stripping frontmatter.

Only `writing standard`, on either surface, reports the version. The three MCP
resources, the prompt, and `docgraph_writing_frozen_regions` all return content
with no version attached. A client that loads a resource as standing context
has no way to tell from that call whether its copy is stale.

## What makes a region frozen

`compute_frozen_regions(text, cfg, *, inbound_slugs=None)` returns a list of
`FrozenRegion`, each carrying `kind`, `line_start`, `line_end` (1-based,
inclusive), `slug`, and `reason`. Four kinds exist:

| Kind | What it covers | Gate |
|---|---|---|
| `frontmatter` | The opening `---` through the closing `---` | Always on, when the fence closes |
| `agent_index` | The `## Agent Index` heading through its last bullet | `convention == "agent-index"` |
| `required_heading` | The heading line only | `workflow.enabled` and non-empty `required_sections` |
| `linked_heading` | The heading line only | Caller passes a non-empty `inbound_slugs` |

The principle is that machine-owned structure is frozen and prose is not. An
Agent Index is metadata a retrieval tool parses; a required heading is a name the
`missing_section` check reads verbatim. Rewriting either breaks a machine
contract, so the freeze marks them off-limits while leaving the prose beneath
them free to be improved.

An unclosed frontmatter fence yields no `frontmatter` region. Other eligible
regions can still be frozen; an unclosed fence does not disable the whole
contract.

A required title with no matching heading is silently skipped, because
reporting the absence is `missing_section`'s job, not the freeze's.

With no `docgraph.toml`, the active set is exactly `frontmatter` and
`agent_index`, since `workflow.enabled` defaults to false while `convention`
defaults to `agent-index`.

**`linked_heading` is defined but unreachable from every shipped surface.**
Nothing in `src/` passes `inbound_slugs`. The CLI and the MCP tool both leave it
unset deliberately, and say so in their docstrings. `compute_frozen_regions` is
graph-free by design, and resolving inbound links would make it depend on the
index. Both JSON surfaces include `linked_heading: false`. CLI text lists only
active kinds. Only a direct library call can produce a linked-heading region.

## Two scopes: the standard alone, or the standard plus the freeze contract

`communication` returns the standard body and nothing else. It is hermetic: no
repo, no git, no config, no index. That is what makes it usable from any
directory, which is the whole basis for a consumer treating docgraph as runtime
authority when it happens to be installed.

`doc` adds the doc-editing addendum and, when a repo resolves, a summary of which
region kinds are active there. Off-repo it degrades to a note rather than
raising.

Both JSON surfaces use one shared payload builder. At `doc` scope, `body`
contains the communication core and `addendum` contains the doc-editing rules.
A resolved repo adds `repo` and dictionary-valued `active_region_kinds`. Its four
keys are `frontmatter`, `agent_index`, `required_heading` and `linked_heading`,
with explicit boolean values. Linked-heading derivation remains deferred, so
that key is false.

Off-repo requests return the same body, addendum and note on both surfaces.
Communication scope stays hermetic. CLI text output still concatenates the core
and addendum; only its JSON contract changes. The no-file frozen-region JSON
also uses the same four-key dictionary. Text output lists only active kinds.

Registered MCP and CLI regression tests compare off-repo, nested working
directory, environment-selected repo and changed-configuration behavior.
File-payload tests compare normalized identities for valid repo files. The
CLI's wider filesystem access remains deliberate, as described below.

These source changes require a separately versioned rollout. The installed
0.10.1 runtime retains its earlier CLI payload until that rollout completes.

## The CLI and MCP surfaces

The CLI group is `docgraph writing`, with three subcommands.

`standard` takes `--scope` and `--format` and never fails on valid input.

`frozen-regions` takes an optional file plus `--repo` and `--json`, and exits
**2** when the path is missing or is a directory.

`verify` compares frozen regions against a git base and exits **1** on a
violation.

`verify` matches regions by `(kind, slug)` and never by line range, because
prose edits above a region shift its lines without changing it. It then compares
bytes.

The comparison covers touched Markdown files present at both the base and the
working tree. New files have no earlier frozen contract and are skipped.
Deleted files are also skipped; this command does not govern document deletion.

A region whose text differs is `modified` and fails; one present at base and
gone at head is `removed` and fails; one that appears only at head is `added`
and is **reported without failing**, because adding a required section is
progress rather than a violation.

An unresolvable base is a hard failure when you passed `--base` explicitly, and
an advisory when it came from config. That distinction follows one principle: a
stale config setting should not block a gate the caller never asked for.

Two decoding choices exist to stop the gate crashing on real files. Git output
is read with `surrogateescape`. Region text is split on `"\n"` rather than
`splitlines()`, so a U+2028 in prose cannot desync the slice. Both have
regression tests.

Over MCP there are two tools, `docgraph_writing_standard` and
`docgraph_writing_frozen_regions`; three resources
(`docgraph://writing/communication-standard`, `.../avoided-words`,
`.../frozen-regions`); and one prompt.

The `avoided-words` resource is the only surface anywhere that exposes that
file; there is no CLI equivalent.

`docgraph_writing_frozen_regions` validates its `file` argument twice, first
repo-relative and then against symlink components, and raises rather than leaking
an absolute path.

The CLI requires the argument to name a file. It does not confine the path to
the repo. `docgraph writing frozen-regions <file>` tries the path directly, then
under the repo root, and reads whichever is a file. An absolute path or one
containing `..` is readable at the caller's privilege.

That asymmetry is deliberate. It matches the position this repo already takes
for the CLI handoff group. An MCP tool accepts arguments from a model and must
not be talked into reading outside the repo. A CLI already runs at the caller's
own shell privilege, and guarding it would only stop them doing something they
could do with `cat`. Do not read the MCP guard as a promise the CLI also makes.

## What a consumer in another repo can rely on

docgraph guarantees a stable import surface (`docgraph.writing.standard`), one
integer version readable from one place, frontmatter-free bodies from every
loader, and zero-config hermetic reads at `communication` scope that need no repo
and no git.

Docgraph does not enforce a downstream writing-content pin. Its writing
loaders and payloads supply no content hash, and this repository has no
continuous gate that fails when a downstream vendored copy falls behind. A
consumer that wants a `pin_sha256` must hash the body and enforce the match on
its own side.

The intended arrangement is runtime authority with a pinned offline fallback. A
consumer queries docgraph when it is present, and falls back to a vendored copy
stamped with the version and a hash it verifies itself. The pin snapshot below
is verified. Runtime fallback behavior needs separate evidence for each
consumer.

The writing-docs consumer now lives under
`agent-plugins/marketplace/plugins/writing-docs`. On 2026-10-16 its vendored
communication body matched this repository byte for byte. Both SHA-256 values
were `3ef32b886ed7d0647fb2655831c52c1401db25dd5d4c6d769aaaeda7c8c7e2c7`, and
all four vendored-pin tests passed. This verifies the current snapshot; it does
not create a continuous cross-repository pin gate.

## Evidence

- Code: `src/docgraph/writing/standard.py`, `src/docgraph/writing/data/*.md`,
  `src/docgraph/parse.py` (`agent_index_span`, `metadata_span`),
  `src/docgraph/cli.py` (the `writing` group), `src/docgraph/server.py` (the
  `docgraph_writing_*` tools, resources, and prompt).
- Tests: `tests/test_writing_content.py`, `tests/test_frozen_regions.py`,
  `tests/test_cli_writing.py`, `tests/test_server_writing.py`, and the canonical
  tool-set assertion in `tests/test_server.py`.
- Verified: 2026-08-27 by reading the source rather than the design spec. The
  spec that produced this subsystem overstated three things, each corrected
  above: that every exposure surfaces `standard_version`, that inbound-linked
  headings are frozen best-effort, and that the cross-repo pin is verified. The
  spec's `compute_frozen_regions` signature also predates the `inbound_slugs`
  parameter.

### Writing payload verification on 2026-10-16

Shared payload code lives in `src/docgraph/writing/payload.py`. Regression
coverage in `tests/test_cli_writing.py` and `tests/test_server_writing.py`
compares the registered tools with the CLI. It preserves off-repo communication,
the doc addendum and deliberate CLI external-file access while checking
normalized in-repo file identities and explicit region-kind booleans.

### Architecture verification on 2026-10-16

The [source audit](../research/data/2026-10-16-writing-architecture-source-audit.json)
rechecked the loaders, freeze derivation, payload builders, CLI verification,
and MCP tools, resources and prompt. All 181 scoped writing and server tests
passed. Direct probes confirmed whitespace-tolerant opening fences and the
version reader's unclosed-fence behavior. These observations describe the
current implementation; they do not change its parsing rules.

The unpublished 0.11.0 wheel preserved all three writing-data files byte for
byte. Its private native client returned the expected communication and doc
payloads outside a repo, with the same communication body. These checks verify
the candidate, while the production runtime remains 0.10.1.
