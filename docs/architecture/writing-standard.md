---
Status: active
Owner: agent-practice-docs
Created: 2026-08-27
Last verified: 2026-12-11
Kind: architecture
Level: C1
---

# Writing Standard & Freeze Contract

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-11
- **Read when:** you need how agent-practice-docs ships the writing standard as package
  data, what makes a region of a document frozen, how the writing checker
  engine (`check`, `prepare`, `verify-edit`, `link-commits`) works, or what a
  consumer in another repo can and cannot rely on.
- **Search terms:** writing standard, communication standard, avoided words,
  doc-editing addendum, standard_version, frozen regions, FrozenRegion, freeze
  contract, compute_frozen_regions, writing verify, agent-practice-docs writing, vendored
  pin, pin_sha256, writing check, prepare, verify-edit, link-commits, editing
  session, linked heading, inbound links, OFFER_LINKS_TO_UNTRACKED, engine
  field, agent_practice_docs.writing.check/1.

Part of the [agent-practice-docs engine architecture](agent-practice-docs-engine.md); see the overview
for the subsystem map.

## agent-practice-docs is the source of the standard, and it ships inside the package

Three Markdown files live under `src/agent_practice_docs/writing/data/` and travel in the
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
resources, the prompt, and `agent_practice_docs_writing_frozen_regions` all return content
with no version attached. A client that loads a resource as standing context
has no way to tell from that call whether its copy is stale.

## What makes a region frozen

`compute_frozen_regions(text, cfg, *, linked_headings=())` returns a list of
`FrozenRegion`, each carrying `kind`, `line_start`, `line_end` (1-based,
inclusive), `slug`, and `reason`. Four kinds exist:

| Kind | What it covers | Gate |
|---|---|---|
| `frontmatter` | The opening `---` through the closing `---` | Always on, when the fence closes |
| `agent_index` | The `## Agent Index` heading through its last bullet | `convention == "agent-index"` |
| `required_heading` | The heading line only | `workflow.enabled` and non-empty `required_sections` |
| `linked_heading` | The heading line only | Always on; a heading is frozen when a link in the working tree names it |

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

With no `agent-practice-docs.toml`, the active set is exactly `frontmatter` and
`agent_index`, since `workflow.enabled` defaults to false while `convention`
defaults to `agent-index`.

**`linked_heading` is live on every surface.** Since the writing checker engine
landed (see [the engine](#the-writing-checker-engine)), the CLI and the MCP tool
both find the headings that links elsewhere in the working tree name by
fragment, and freeze them. The 2026-08-27 version of this doc said the kind was
unreachable and graph-free by design. That is no longer true. The engine does
not use the index. It reads the working tree on each call, so a stale index
cannot leave a linked heading unfrozen. `compute_frozen_regions` itself stays
pure: its caller passes `linked_headings`, a sequence of entries from
`agent_practice_docs.writing.check.inbound`. Each region carries `linked_from`, the files whose
links name the heading. A heading that is both required and linked gets one
`required_heading` region that carries `linked_from`. A linked heading inside the
frontmatter or the Agent Index gets no region of its own, since regions may not
overlap. Both JSON surfaces report `linked_heading: true`, and CLI text lists it
as an active kind.

## Two scopes: the standard alone, or the standard plus the freeze contract

`communication` returns the standard body and nothing else. It is hermetic: no
repo, no git, no config, no index. That is what makes it usable from any
directory, which is the whole basis for a consumer treating agent-practice-docs as runtime
authority when it happens to be installed.

`doc` adds the doc-editing addendum and, when a repo resolves, a summary of which
region kinds are active there. Off-repo it degrades to a note rather than
raising.

Both JSON surfaces use one shared payload builder. At `doc` scope, `body`
contains the communication core and `addendum` contains the doc-editing rules.
A resolved repo adds `repo` and dictionary-valued `active_region_kinds`. Its four
keys are `frontmatter`, `agent_index`, `required_heading` and `linked_heading`,
with explicit boolean values. The `linked_heading` key is true.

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

The CLI group is `agent-practice-docs writing`. It has three older subcommands, covered
here, and the engine commands described [below](#the-writing-checker-engine).

`standard` takes `--scope` and `--format` and never fails on valid input.

`frozen-regions` takes an optional file plus `--repo`, `--json` and a repeatable
`--link-source PATH`, and exits **2** when the path is missing or is a
directory. It reads a file that is not valid UTF-8 or opens with a `---` fence
that never closes, as it did before linked headings: the text decodes with
`surrogateescape`, and an unclosed fence is not frontmatter. The MCP tool reads
such a file the same way. `check`, `prepare` and `verify-edit` still refuse it.

`verify` compares frozen regions against a git base and exits **1** on a
violation. It also reports a `warnings` list; see
[below](#verify-warns-when-a-linked-heading-is-renamed).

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

Over MCP there are three tools, `agent_practice_docs_writing_standard`,
`agent_practice_docs_writing_frozen_regions` and `agent_practice_docs_writing_check`; three resources
(`agent-practice-docs://writing/communication-standard`, `.../avoided-words`,
`.../frozen-regions`); and one prompt.

The `avoided-words` resource is the only surface anywhere that exposes that
file; there is no CLI equivalent.

`agent_practice_docs_writing_frozen_regions` validates its `file` argument twice, first
repo-relative and then against symlink components, and raises rather than leaking
an absolute path.

The CLI requires the argument to name a file. It does not confine the path to
the repo. `agent-practice-docs writing frozen-regions <file>` tries the path directly, then
under the repo root, and reads whichever is a file. An absolute path or one
containing `..` is readable at the caller's privilege.

That asymmetry is deliberate. It matches the position this repo already takes
for the CLI handoff group. An MCP tool accepts arguments from a model and must
not be talked into reading outside the repo. A CLI already runs at the caller's
own shell privilege, and guarding it would only stop them doing something they
could do with `cat`. Do not read the MCP guard as a promise the CLI also makes.

## The writing checker engine

The deterministic part of the writing checker lives in agent-practice-docs under
`src/agent_practice_docs/writing/`. It was ported from the checker scripts in the
agent-plugins `writing-docs` plugin. Paths now resolve through agent-practice-docs's repo
discovery and config, and inbound links also come from the reference sources
agent-practice-docs scans. The design is in the
[engine spec](../specs/2026-11-24-writing-checker-engine.md). The owner approved
it on 2026-11-24. The engine shipped in v0.12.0.

The engine reads the working tree fresh on every call and never reads the stored
index. A document outside any repo is read alone: only links inside it freeze
headings, and no repo paths resolve. `check` reads a file outside the repo named
by `--repo` the same way, and its coverage issue says the file is outside the
repository. `prepare` refuses such a file.

### Four commands

| Command | What it does |
|---|---|
| `agent-practice-docs writing check <file>` | Scans a file for readability flags, resolves written paths and references, and lists protected headings. `--format` is `text`, `json` or `markdown`. Flags are advice and never fail the command. |
| `agent-practice-docs writing prepare <file> --session DIR` | Writes an editing session: a candidate copy, a brief and a freeze contract. `DIR` must be new or empty. `--editable-lines START:END` and `--protect-lines START:END:KEY` narrow the contract. |
| `agent-practice-docs writing verify-edit <session> --session-sha256 HEX` | Compares an edited candidate with its source. With `--apply` it copies a passing candidate over the source. |
| `agent-practice-docs writing link-commits <file> --git-repo PATH --commit-url-template URL [--compare-url-template URL] [--repo PATH]` | Prints the file with verified Git links added. It never changes the file. |

`check` and `prepare` also take `--repo`, `--profile`, `--definition-source`,
`--git-repo`, `--commit-url-template` and `--compare-url-template`. `check`,
`prepare`, `link-commits` and `frozen-regions FILE` take a repeatable
`--link-source PATH`. The session command is `verify-edit` because `verify`
already exists for the Git-base gate.

Exit codes: `check` and `link-commits` exit 0, or 2 when the file cannot be read
or options are wrong. `prepare` exits 0 or 2, and writes nothing on 2.
`verify-edit` exits 0 on `pass` or `ineligible` (with `applied: false` on
`ineligible`), 1 on `mismatch`, `indeterminate` or `source-changed`, and 2 when
the session is missing, damaged, from an older format, or its repo files cannot
be read. Only `verify-edit` refuses, and only for faults in protected text.

### Readability-editor eligibility

Fast deterministic `writing check` lints always run on every Markdown file.
The LLM `readability-editor` rewrite loop is reserved for long-form human prose
(manuals, guides, architecture docs, specs and reports). `writing check` reports
`readability_editor` with `eligible: false` and `status: "skip"` when any
deterministic rule triggers:

- Declared `kind` (Agent Index winning over frontmatter, skipping code fences) is
  `feature`, `runbook` or `checklist`.
- File path sits under `docs/features/`, `runbooks/` or `checklists/`, filename
  contains `runbook` or `checklist`, or filename is `TEMPLATE.md`.
- Checklist structure: at least 3 Markdown checkbox lines (`- [ ]` / `- [x]`)
  making up at least 35% of non-empty non-heading body lines.
- High code/table ratio: at least 50% of non-frontmatter body bytes in fenced or
  indented code blocks and Markdown tables, or at least 60% including inline code.
- Short structured document: fewer than 250 prose words with at least 3
  structured lines (list items, code blocks or tables) making up at least 50% of
  non-frontmatter body bytes.

When `verify-edit` runs on an ineligible document whose source has not drifted
and whose protected regions have no `mismatch`, it returns `status: "ineligible"`
with `applied: false` and exits `0` instead of returning `indeterminate`. Real
protected-region mutations still report `mismatch` (exit 1).

Owner-facing text names each flag in plain words, for example "long sentence" or
"unexplained reference". JSON keeps the rule key in `rule` and adds `rule_name`.

### JSON schemas

- `agent_practice_docs.writing.check/1` is the `check --format json` object. The MCP tool
  `agent_practice_docs_writing_check` returns the same object. It holds `file`, `repo`,
  `source_sha256`, `standard_version`, `coverage` (`complete` or `partial`),
  `coverage_issues`, `metrics`, `readability_editor` (`eligible`, `status`,
  `reasons`, `doc_kind`, `code_table_ratio` and `checklist_ratio`), `findings`,
  `references` and `protected` (`regions` plus `issues`), and `git_references`
  when a Git repo was given.
- `agent_practice_docs.writing.session/1` is the `prepare --json` object. It holds
  `session`, `source`, `source_sha256`, `mode`, `candidate`, `brief` and
  `session_sha256`.
- `agent_practice_docs.writing.verify-edit/1` is the `verify-edit --json` object. It holds
  `status`, `issues`, `integrity`, `candidate_sha256`, `advisories`, `applied`
  and `accepted_links`.

The session folder holds `manifest.json`, `contract.json`, `scan.json`,
`source.snapshot`, `brief.md` and the candidate file. `verify-edit` adds
`final-scan.json`, `verification.json`, `candidate-contract.json` and, when it
accepts links, `candidate.unwrapped`. The manifest schema is 2. Its
`link_sources` list holds the absolute paths of the `--link-source` files.
A schema-1 session, written by the old scripts, is refused: `verify-edit` exits 2
and says to run `prepare` again with agent-practice-docs. `writing standard --format json`
now carries an `engine` field,
`{"schema": 1, "commands": ["check", "prepare", "verify-edit", "link-commits"]}`,
at both scopes, so a consumer can detect the engine and fall back when it is
absent. `prepare` and `verify-edit` are not offered over MCP.

### Where inbound links come from

A heading is linked when any source names it by fragment. The sources are:

- Every Markdown file, `.md` or `.markdown`, that Git lists. That is tracked and
  untracked-but-unignored files. A gitignored file is a source only when the
  caller declares it with `--link-source`.
- The document itself, so a self-link freezes its target heading.
- Reference sources that `reference_include` selects, read with agent-practice-docs's own
  reference extractor.

In filesystem mode there is no Git, so the engine walks the tree instead.

In both modes every file that `prepare` and `verify-edit` write in a session
folder is skipped. The candidate and the brief repeat the document's own links,
and the JSON records quote its references, which the default
`reference_include` pattern `**/*.json` would otherwise read. Only a folder
whose manifest and files match what `prepare` writes counts as a session. Other
documents in or under that folder are still sources.

`--link-source PATH` declares one more Markdown source, which Git may ignore.
`PATH` is relative to the repo and must name an existing `.md` or `.markdown`
file inside it; any other value exits 2. It restores what the checker's
`--reference-source` did. `prepare` records the declared files in the manifest,
and `verify-edit` reads exactly those again. A declared file that is gone by
then is a coverage issue, so `verify-edit` reports `source-changed`. The MCP
tools do not take link sources.

Markdown sources are read with the engine's own link reader. It sees HTML
`<a href>` links, self-links and percent-encoded fragments. The slug rule is the
checker's rule: it slugs the heading's rendered text, not its raw source. A
fragment that matches no heading is listed as an "unresolved backlink fragment"
coverage issue and is not frozen. If Git cannot list the repo's files, `check`
still scans and reports `partial` coverage, while `prepare` and `verify-edit`
exit 2, since a linked heading could otherwise go unfrozen.

### Untracked files resolve but get no offered link

`check` resolves a written path to a tracked file, to a heading in a tracked
Markdown file, or to a file that Git lists as untracked but not ignored. It
offers a link only to a tracked target, because an untracked file may never be
committed and the link could break. The rule lives in one setting,
`OFFER_LINKS_TO_UNTRACKED` in `src/agent_practice_docs/writing/check/resolve.py`. It is `False`.
Set it to `True` to offer links to untracked files too. In filesystem mode every
file counts as tracked.

### `verify` warns when a linked heading is renamed

`agent-practice-docs writing verify` keeps its existing output and exit codes. It gains a
`warnings` list. For each document touched since the base, a heading that a link
in the working tree names, and that the base had, is reported as `modified` or
`removed` when the head renamed or dropped it. Each entry has `path`, `kind`
(`linked_heading`), `slug` and `status`. A warning never changes `ok` or the exit
code. The owner chose that on 2026-11-24, and a later release may make it a
failure. Text output prints `warning:` lines. The links come from the working
tree only, never from the base. Each run reads every link source once and
looks each touched document up in the result.

Two conditions skip the check, and neither changes `ok`, `failures` or the exit
code:

- **One document fails.** Any error while checking that document's linked
  headings skips its warnings and sets `warnings_note` to
  `linked headings could not be checked in every document (TypeName)`, where
  `TypeName` is the exception's type name. Other documents are still checked.
- **The repo's files cannot be listed or a link source cannot be read.** No
  document gets warnings. `warnings_note` becomes
  `linked headings could not be checked: the repository could not be listed`.

Text output prints the note as a `warning:` line.

### Where the code differs from the spec and the earlier doc

- `compute_frozen_regions` takes `linked_headings`, a sequence of
  `LinkedHeading`. This doc used to describe an `inbound_slugs` parameter.
- `agent_practice_docs_writing_check` takes only `file`, `repo`, `profile` and `git_repo`.
  Definition sources and URL templates stay CLI-only. The spec names no MCP
  options beyond a repo-relative `file`.

### Known limit: encoded fragments in reference sources

The reference extractor in `agent_practice_docs.core.references` has a bare-path pattern that
stops at `%`. A reference-source link such as `docs/a.md#caf%C3%A9` yields the
correct fragment and also a cut fragment, `caf`. The cut one names no heading,
so `check` reports a false "unresolved backlink fragment" and sets coverage to
`partial`. The heading is still frozen. The fix belongs in the extractor. See the
[encoded-fragment issue](../issues/2026-11-24-parser-skips-html-links-and-encoded-fragments.md).

### Link-handling gaps in agent-practice-docs itself

The design found three gaps in agent-practice-docs's own `dangling` check, each with an
issue report. All three were fixed in `cb88f9c` and `4fbd10a`, and the reports were retired on
2026-12-18.

- [The parser slugs raw heading source](../issues/2026-11-24-parser-slugs-raw-heading-source.md).
- [The parser skips HTML links and encoded fragments](../issues/2026-11-24-parser-skips-html-links-and-encoded-fragments.md).
- [Self-links produce no edge](../issues/2026-11-24-self-links-produce-no-edge.md).

## What a consumer in another repo can rely on

agent-practice-docs guarantees a stable import surface (`agent_practice_docs.writing.standard`), one
integer version readable from one place, frontmatter-free bodies from every
loader, and zero-config hermetic reads at `communication` scope that need no repo
and no git.

Agent Practice Docs does not enforce a downstream writing-content pin. Its writing
loaders and payloads supply no content hash, and this repository has no
continuous gate that fails when a downstream vendored copy falls behind. A
consumer that wants a `pin_sha256` must hash the body and enforce the match on
its own side.

The earlier design called for runtime authority with a pinned offline fallback. A
consumer queries agent-practice-docs when it is present, and falls back to a vendored copy
stamped with the version and a hash it verifies itself. The pin snapshot below
is verified. Runtime fallback behavior needs separate evidence for each
consumer.

On 2026-10-16 the writing-docs consumer lived under
`agent-plugins/marketplace/plugins/writing-docs`. Its vendored
communication body matched this repository byte for byte. Both SHA-256 values
were `3ef32b886ed7d0647fb2655831c52c1401db25dd5d4c6d769aaaeda7c8c7e2c7`, and
all four vendored-pin tests passed for that snapshot.

Agent Practice Docs now owns the standalone writing-docs package in `marketplace/plugins/writing-docs`.
When the engine is available, the package reads the live standard from the CLI. Its offline
fallback uses the bundled readability rule and checker. Agent-plugins owns distribution and
personal defaults.
See the [writing-docs install instructions](../user-manual.md#install-writing-docs).

## Evidence

- Code: `src/agent_practice_docs/writing/standard.py`, `src/agent_practice_docs/writing/data/*.md`,
  the engine subpackages `writing/scan/` (scope and rules), `writing/check/`
  (`report.py`, `inbound.py`, `resolve.py` and `payload.py`) and `writing/edit/`
  (`session.py`),
  `src/agent_practice_docs/core/parse.py` (`agent_index_span`, `metadata_span`),
  `src/agent_practice_docs/interfaces/cli/` (the `writing` group), `src/agent_practice_docs/interfaces/mcp/` (the
  `agent_practice_docs_writing_*` tools, resources, and prompt).
- Tests: `tests/writing/test_writing_content.py`, `tests/writing/test_frozen_regions.py`,
  `tests/interfaces/cli/writing/test_cli_writing.py`, `tests/interfaces/mcp/writing/test_server_writing.py`,
  `tests/writing/*/test_writing_engine_*.py`, and the canonical tool-set assertion in
  `tests/interfaces/mcp/test_server_startup.py`.
- Verified: 2026-08-27 by reading the source rather than the design spec. The
  spec that produced this subsystem overstated three things, each corrected
  above: that every exposure surfaces `standard_version`, that inbound-linked
  headings are frozen best-effort, and that the cross-repo pin is verified. The
  spec's `compute_frozen_regions` signature also predates the `inbound_slugs`
  parameter.

### Writing payload verification on 2026-10-16

Shared payload code lives in `src/agent_practice_docs/writing/check/payload.py`. Regression
coverage in `tests/interfaces/cli/writing/test_cli_writing.py` and `tests/interfaces/mcp/writing/test_server_writing.py`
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

### Engine documentation on 2026-11-24

The engine sections above were written from the shipped code at commit
`cb95864`, not from the spec. The reproduced failing inputs for the three link
gaps are in their issue reports.
