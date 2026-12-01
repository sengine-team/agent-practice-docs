---
Status: active
Owner: agent-practice-docs
Created: 2026-11-24
Last verified: 2026-11-24
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: docs/architecture/writing-standard.md
Disposition: Approved 2026-11-24 design for moving the writing checker's deterministic engine into agent-practice-docs; build on branch writing-engine.
---

# Writing Checker Engine

## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-11-24
- **Audience:** reference
- **Read when:** building or reviewing `agent-practice-docs writing check`, `prepare` or
  `verify-edit`; changing how writing-docs calls agent-practice-docs; or deciding which
  headings an edit must not rename.
- **Search terms:** writing check, prose scan, prepare, verify, editing session,
  byte contract, linked heading, offered link, readability checker, writing-docs
- **Relates to:** [writing standard & freeze contract](../architecture/writing-standard.md)
- **Evidence:** `src/agent_practice_docs/writing/standard.py`, `src/agent_practice_docs/writing/check/payload.py`,
  `src/agent_practice_docs/index/indexer.py`; the write-readably scripts folder on agent-plugins
  branch `writing-checker`

## Problem

The writing checker lives in the writing-docs plugin, but much of what it needs
is already in agent-practice-docs. The owner decided on 2026-11-24 to move its
deterministic half into agent-practice-docs (agent-practice-building decision 46). writing-docs
keeps the agent workflow.

Three gaps follow from the split as it stands:

- **The checker does not know the repo's documents.** On throwaway copies of
  four pdomain repos it flagged 343 file paths that exist. A fix that reads
  `git ls-files` brought that to 12. It still cannot offer a link to a path it
  resolved. agent-practice-docs already knows the repo's documents, their headings and
  its config.
- **agent-practice-docs's own freeze contract is incomplete.** `agent-practice-docs writing
  frozen-regions` never emits `linked_heading` regions. Its code says that kind
  needs the full graph, so nothing passes it the linked headings (see
  `compute_frozen_regions` in
  [standard.py](../../src/agent_practice_docs/writing/standard.py)). The checker fills that
  gap itself, by reading every Markdown file in the repo.
- **The standard exists twice.** writing-docs keeps a vendored copy,
  `communication-standard.vendored.md`, pinned by hash. It can drift from
  agent-practice-docs's package data.

The code to move is on agent-plugins branch `writing-checker`, in the scripts
folder of the write-readably skill, checked out at
`/mnt/work/projects/agent-plugins/.worktrees/writing-checker`. It is about
3,700 lines of Python in 16 modules, with about 3,000 lines of checker tests.
That branch merges into agent-plugins unchanged. This work is the follow-up.

## Goals

1. agent-practice-docs serves three new writing commands on the CLI: `check` scans a
   document, `prepare` opens an editing session, and `verify-edit` checks the
   edited copy and applies it. A fourth, `link-commits`, previews Git links.
   The existing `standard`, `frozen-regions` and `verify` commands keep their
   behavior.
2. A reference that names a real file or heading in the repo is not flagged,
   and the result says which link to offer.
3. Linked headings are frozen in every surface that reports frozen regions:
   `frozen-regions` on the CLI and MCP, `check`, `prepare`, and the
   `active_region_kinds` summary.
4. Every injected fault the checker refuses today is still refused:
   - an edited frozen region;
   - a renamed linked heading;
   - the source changed after `prepare`;
   - an added code fence;
   - a copied protected sentence;
   - links the brief did not offer.
5. No heading the checker freezes today goes unfrozen after the port.
6. The checker stays advisory. Readability flags never block. `verify-edit`
   refuses only an edit that broke protected text, and it changes the live
   file only with `--apply` and a pass.
7. CLI and MCP return the same JSON for the same request, built by one payload
   function.
8. Text and Markdown output name rules in plain words, never by rule key.
9. writing-docs can tell from one call whether the installed agent-practice-docs has the
   engine, and it falls back cleanly when it does not.

## Non-goals

- The skills `edit-for-readability` and `write-readably`, the
  `readability-editor` agent and its brief wording, the hooks and the output
  styles stay in writing-docs. This spec only says what they must change to
  call agent-practice-docs.
- No new readability rules. The rules, thresholds and exemptions port as they
  are on the `writing-checker` branch.
- `prepare` and `verify-edit` are not offered over MCP in this version. See
  [MCP surface](#mcp-surface) for why.
- agent-practice-docs's own link parser and `dangling` check do not change. The gaps this
  design found in them are listed under [Follow-up defects](#follow-up-defects).
- No push, release or install. The owner rolls agent-practice-docs out, as with 0.11.4.
  The version bump to 0.12.0 happens at release time.
- The writing-checker branch in agent-plugins does not change.
- The parked items from the build report stay parked. Examples: the session
  check deletes its old output files before checking the digest, and an extra
  copy of an existing link placed before the original passes in editable
  prose.

## Design

agent-practice-docs gains a writing engine under `src/agent_practice_docs/writing/`. It is a port of
the checker's scripts. Two parts change: path resolution now uses agent-practice-docs's
discovery and config, and inbound links also come from the reference sources
agent-practice-docs scans. Everything else ports with its tests.

The engine reads the working tree fresh on every call. It does not read the
stored index database. That keeps CLI and MCP answers current, and a stale
index can never leave a linked heading unfrozen.

### Commands

The four commands accept any Markdown file. What they can see depends on
where the file is:

- **In a repo with `agent-practice-docs.toml`:** they use its config.
- **In a Git repo without `agent-practice-docs.toml`:** they use agent-practice-docs's default
  config.
- **Outside any repo:** they read the document alone. No other file can link
  to it, so only links within the document freeze headings. No repo paths
  resolve. This is how the checker treats pasted text and drafts today.

```text
agent-practice-docs writing check <file> [--repo PATH] [--format text|json|markdown]
    [--profile FILE] [--definition-source FILE]... [--link-source PATH]...
    [--git-repo PATH] [--commit-url-template URL] [--compare-url-template URL]

agent-practice-docs writing prepare <file> --session DIR [--repo PATH] [--json]
    [--editable-lines START:END] [--protect-lines START:END:KEY]...
    [--profile FILE] [--definition-source FILE]... [--link-source PATH]...
    [--git-repo PATH] [--commit-url-template URL] [--compare-url-template URL]

agent-practice-docs writing verify-edit <session-dir> --session-sha256 HEX [--apply] [--json]

agent-practice-docs writing link-commits <file> --git-repo PATH
    --commit-url-template URL [--compare-url-template URL] [--repo PATH]
    [--link-source PATH]...
```

The session check is named `verify-edit` because `agent-practice-docs writing verify`
already exists. That command compares each frozen region in the Markdown files
touched since a Git ref, and other tools call it as a gate. It stays as it is.

`check` takes `--format`, because it has three outputs. `prepare` and
`verify-edit` take `--json`, like `frozen-regions` and `verify`.

The commands change the current script interface in four places:

- **`--frozen-regions` is gone from `prepare`.** agent-practice-docs computes the frozen
  regions itself, including linked headings. `--protect-lines` stays for
  structure that only the caller knows, such as Superpowers plan headings and
  checkbox lines.
- **`--reference-source` is renamed `--link-source`.** Inbound links come from
  every Markdown file in the repo, plus the reference sources agent-practice-docs scans.
  `--link-source PATH` adds a declared Markdown file inside the repo that Git
  may ignore. See [Inbound links](#inbound-links-and-linked-headings).
- **`scan` becomes `check`, and the script's `verify` becomes `verify-edit`.**
- **`compare` is not ported as a command.** No skill calls it. `verify-edit`
  runs the same comparison, and the function stays in the engine with its
  tests.

The exit codes match the scripts' exit codes today:

| Command | 0 | 1 | 2 |
|---|---|---|---|
| `check` | Scan finished, with or without flags | Not used | Could not read the file, or bad options |
| `prepare` | Session written | Not used | Session not written: bad options, unreadable file, overlapping regions, non-empty folder, repo files unreadable, or source changed while preparing |
| `verify-edit` | `pass` | `mismatch`, `indeterminate` or `source-changed` | Session missing, damaged, from an older format, digest mismatch, or repo files unreadable |
| `link-commits` | Preview printed | Not used | Could not run |

### Reference resolution and offered links

`check` resolves each path-shaped reference before deciding whether to flag
it. Today the checker answers only "is this a path Git tracks?" and then stays
silent. agent-practice-docs also says which file or heading the reference names, and
offers a link to it.

A written reference resolves when it names one of these:

1. **A file or folder Git tracks.** It is read relative to the document's
   folder first, then the repo root, as the checker does today.
2. **A heading in a tracked Markdown file**, written as `path#slug`. The slug
   must match a heading in that file under the slug rule in
   [Inbound links](#inbound-links-and-linked-headings).
3. **A file Git lists as untracked but not ignored.** This matches agent-practice-docs's
   Git discovery mode, which indexes such files by default. The checker today
   flags these, so a path to a new, uncommitted document stops being flagged.

A path that leaves the repo never resolves. Neither does a URL. A trailing
`:LINE` or `:LINE-LINE` suffix still points at the same file, as today.

Only the first two kinds get an offered link. A path to an untracked file
resolves but gets no offer, because the file may never be committed and the
link would then break. This is a choice for the owner to confirm. The
alternative is to offer those links too and rely on `agent-practice-docs check` to
report them once they break.

An offered link is the relative path from the document to the target, with
`#slug` for a heading. It is offered only for a reference written as bare
text, not one already inside a link.

`prepare` records these offers in the session manifest, next to the
definition-file and Git URL offers it records today. `verify-edit` accepts an
offered path link under today's placement rules. The link must sit in editable
prose. It must not wrap protected text, sit outside a limited edit range, or
sit in a linked heading or a table.

`verify-edit` also reads the live target again, as the checker does today for
definition files. A target deleted after `prepare`, or a heading renamed after
it, gives `mismatch`.

Explicit names and revision labels from `--definition-source` files and from
the document itself port unchanged, from `prose_definitions.py`. So does the
list of dependency names read from `pyproject.toml` and `package.json`, from
`prose_known.py`.

### Inbound links and linked headings

A heading is linked when a file in the repo links to it by fragment, including
the document itself. Renaming a linked heading breaks those links, so the
heading line is frozen.

The checker finds these links with its own reader, in `prose_anchors.py`. The
reader sees more than agent-practice-docs's parser does:

- It reads `<a href>` links in HTML blocks and inline HTML.
- It counts self-links such as `[x](#slug)`.
- It decodes percent-encoded fragments.
- It reads `.markdown` files as well as `.md` files.

agent-practice-docs's parser misses all four. Its index also leaves out files matched by
`exclude` or marked `<!-- agent-practice-docs: ignore -->`. So the engine does not build
the inbound-link set from index edges. It ports the checker's reader and runs
it over three sources:

1. **The document itself.**
2. **Every `.md` and `.markdown` file in the repo**, whether agent-practice-docs indexes
   it or not. In Git mode that is every file Git lists, tracked or untracked
   but not ignored, as the checker reads today. In filesystem mode it is a walk
   of the repo root that skips `.git`.
3. **The non-Markdown reference sources the repo's config names** in
   `reference_include`. These are not read with the Markdown reader, which
   would misparse code. The engine uses agent-practice-docs's own extractor:
   `discover_reference_sources` lists the files, and `scan_reference_source`
   returns each repo-relative `.md` mention with its fragment and line. A
   mention whose path is this document and whose fragment names a heading
   freezes it. The source is labeled by its repo-relative path in
   `linked_from`. This does not depend on whether the index builds reference
   edges, and it is new: the checker never read these sources.
   `reference_include` has default patterns, so most repos have some sources.

A fragment that names no heading in the target is reported as a coverage issue,
not frozen. That matches today's behavior.

**The slug rule is the checker's.** Fragments are matched to headings the way
the checker does it today: the slug comes from the heading's rendered text,
with link and emphasis markup removed. That is the text GitHub slugs, so it is
the fragment people write. agent-practice-docs's parser slugs the raw heading source.
For `## See [the guide](guide.md)` that gives a different slug than GitHub
does. Using agent-practice-docs's rule would freeze the wrong line for such headings and
leave the linked one unfrozen.

The port includes a parity test. It runs both slug rules over the checker's
fixtures and every Markdown file in this repo, and lists each heading where
they differ. The list goes in the build report for the owner. A difference is
evidence of the follow-up defect in agent-practice-docs's slugs, not a change to the
freeze.

`compute_frozen_regions` keeps its pure, graph-free design. Its unused
`inbound_slugs` parameter becomes `linked_headings`, a list of heading lines
and slugs that the new `writing/inbound.py` module computes. No caller passes
`inbound_slugs` today. Every surface that reports frozen regions passes the
list in:

- `writing frozen-regions <file>`;
- `agent_practice_docs_writing_frozen_regions` over MCP;
- `check` and `prepare`.

The `active_region_kinds` summary says which kinds the contract can contain.
After this change `linked_heading` is always `true` there, because the engine
can always compute linked headings for a file. Off-repo the set may be only
the document's own links, but the kind is still active. The summary appears in
three places that have no file: `writing standard --scope doc`, the no-file
form of `frozen-regions`, and the `agent-practice-docs://writing/frozen-regions` MCP
resource, including its off-repo fallback. The `communication` scope carries
no summary and does not change.

The existing `writing verify` gate also receives the linked headings, for the
head version of each file.

`verify-edit` computes the inbound-link set again. If it differs from the set
recorded at `prepare`, the status is `source-changed`, with the issue "inbound
links changed since prepare". The checker does the same today.

### JSON shapes

Every payload carries a `schema` string. A consumer rejects a schema it does
not know.

`check --format json`:

```json
{
  "schema": "agent_practice_docs.writing.check/1",
  "file": "docs/guide.md",
  "repo": "/abs/repo",
  "source_sha256": "…",
  "standard_version": 1,
  "coverage": "complete",
  "coverage_issues": [],
  "metrics": {"paragraphs": 12, "sentences": 40, "words": 610,
              "words_per_sentence_mean": 15.3},
  "findings": [
    {"rule": "long-sentence", "rule_name": "Long sentence",
     "line": 57, "column": 44, "end_line": 60, "end_column": 36,
     "context": "prose", "evidence": "…",
     "message": "Review this 31-word sentence for clarity."}
  ],
  "references": [
    {"text": "docs/runbooks/release.md", "status": "file",
     "occurrences": [{"line": 14, "column": 9}],
     "target": {"path": "docs/runbooks/release.md", "heading": null,
                "tracked": true},
     "offer_link": "../runbooks/release.md", "definitions": []},
    {"text": "--summary", "status": "unresolved",
     "occurrences": [{"line": 57, "column": 33}],
     "target": null, "offer_link": null, "definitions": []}
  ],
  "protected": {
    "regions": [{"kind": "linked_heading", "line_start": 22, "line_end": 22,
                 "slug": "steps", "reason": "heading is referenced by an inbound #slug link",
                 "linked_from": ["docs/runbooks/deploy.md"]}],
    "issues": []
  },
  "git_references": []
}
```

The field meanings:

- `repo` is `null` outside a repo.
- `coverage` is `complete` or `partial`.
- `rule` is a stable key for code to match on. `rule_name` is the plain name
  for people. The rules are long sentence, generic heading, bare tracking
  code, unexplained reference and house phrase.
- `context` is `prose` or `table-cell`.
- A reference's `status` is one of these:
  - `file` or `heading`: it resolved to a real target.
  - `defined`: a definition source names it.
  - `conflicting`: two definitions disagree.
  - `unresolved`: nothing names it.
- `target.tracked` is `false` for an untracked file, which gets no offer.
- `protected.regions` carries the four `frozen-regions` kinds. A
  `linked_heading` region also lists the files that link to it.
- `git_references` is present only with `--git-repo`. Its shape is the
  checker's `git_references` today.

`prepare --json` prints one object and exits 0:

```json
{
  "schema": "agent_practice_docs.writing.session/1",
  "session": "/abs/session",
  "source": "/abs/repo/docs/guide.md",
  "source_sha256": "…",
  "mode": "whole",
  "candidate": "/abs/session/candidate.md",
  "brief": "/abs/session/brief.md",
  "session_sha256": "…"
}
```

`mode` is `whole`, or `limited` when `--editable-lines` is given. The caller
keeps `session_sha256` outside the session folder and passes it to
`verify-edit`, as today. The folder holds the same files as today, under a
version 2 manifest that records the agent-practice-docs version that wrote it:

- `source.snapshot`
- `candidate.md`
- `contract.json`
- `scan.json`
- `brief.md`
- `manifest.json`

`verify-edit --json`:

```json
{
  "schema": "agent_practice_docs.writing.verify-edit/1",
  "status": "pass",
  "issues": [],
  "integrity": {"status": "pass", "changed": [], "removed": [], "added": []},
  "candidate_sha256": "…",
  "advisories": 4,
  "applied": false,
  "accepted_links": ["../runbooks/release.md"]
}
```

`status` is `pass`, `mismatch`, `indeterminate` or `source-changed`, as today.
`issues` holds plain sentences such as "the source changed since prepare".
`advisories` counts the readability flags left in the edited copy. They never
change the status.

### MCP surface

MCP gains one tool, `agent_practice_docs_writing_check`. It returns the same payload as
`check --format json`, built by the same function in `payload.py`. Its `file`
argument is a repo-relative safe path, as for
`agent_practice_docs_writing_frozen_regions`.

Both MCP tools read the working tree on each call, like the CLI. Neither uses
the server's stored index for linked headings. A caller can therefore use
`agent_practice_docs_writing_frozen_regions` as a freeze contract, as the old
`--frozen-regions` flow did.

`prepare` and `verify-edit` stay CLI-only in this version, for two reasons:

- **They write outside the repo.** The session folder is a caller-chosen
  scratch path, and `verify-edit --apply` replaces a file. The MCP path policy
  accepts only repo-relative paths.
- **The caller is a skill run by the controlling agent, which has a shell.**
  The `readability-editor` agent never calls them.

Adding them to MCP later means deciding where session folders live. That is
recorded as a follow-up, not designed here.

### Discovery by writing-docs

`agent-practice-docs writing standard --format json` gains an `engine` field in both
scopes:

```json
"engine": {"schema": 1, "commands": ["check", "prepare", "verify-edit", "link-commits"]}
```

The field is static package data, so the `communication` scope stays self-contained.
writing-docs makes one call and reads the field. If the command fails or the
field is absent, agent-practice-docs is missing or older than this change, and writing-docs
uses its fallback.

### Module layout

Each script becomes a module under `src/agent_practice_docs/writing/`. Two are replaced,
and one is dropped.

| Checker script on the `writing-checker` branch | agent-practice-docs module | Change |
|---|---|---|
| `check_prose.py` | `cli.py` writing commands and `writing/payload.py` | Typer commands replace argparse. One payload builder serves CLI and MCP. |
| `prose_scope.py` | `writing/scope.py` | Port as is. It already uses markdown-it-py, an agent-practice-docs dependency. |
| `prose_rules.py`, `prose_known.py`, `prose_git_refs.py` | `writing/rules.py`, `writing/known_names.py`, `writing/git_refs.py` | Port as is. Text output uses `rule_name`. |
| `prose_paths.py` | `writing/resolve.py` | Replaced: resolution through agent-practice-docs's discovery and config, plus heading targets and offered links. |
| `prose_anchors.py` | `writing/inbound.py` | Port the link reader and slug rule. Add filesystem mode and non-Markdown reference sources. |
| `prose_definitions.py` | `writing/definitions.py` | Port as is. |
| `prose_git.py` | `writing/git_links.py` | Port as is. |
| `prose_report.py` | `writing/check.py` | Port, with the options collected in one `CheckOptions` object. That clears the parameter-count warnings. |
| `prose_session.py` | `writing/session.py` | Port, with brief rendering moved out. That clears the 800-line warning. |
| `prose_brief.py` | `writing/brief.py` | Port, plus a section for offered path links. |
| `prose_integrity.py`, `prose_links.py`, `prose_transfer.py` | `writing/integrity.py`, `writing/links.py`, `writing/transfer.py` | Port as is. `links.py` also accepts offered path links. |
| `prose_types.py` | none | Dropped. Use agent-practice-docs's JSON narrowing helpers in `type_defs.py`, adding what is missing there. |

All code passes this repo's gate: ruff, basedpyright strict and pytest.

### What writing-docs changes to call it

writing-docs makes these changes in a later branch of its own, after this
lands:

1. **Detect the engine** with `agent-practice-docs writing standard --format json`, as
   above.
2. **With the engine,** `edit-for-readability` and `write-readably` call:
   - `agent-practice-docs writing prepare` in place of `check_prose.py prepare`;
   - `agent-practice-docs writing verify-edit` in place of `check_prose.py verify`;
   - `agent-practice-docs writing check` in place of `check_prose.py scan`;
   - `agent-practice-docs writing link-commits` in place of `check_prose.py link-commits`.

   They stop passing `--frozen-regions` and `--reference-source`.
   `checker-workflow.md` is rewritten around the new options and JSON.
3. **Without the engine,** the fallback runs:
   - The standard comes from `readability-rule.md`, which writing-docs already
     ships.
   - A scan-only copy of the checker gives the editor advisory flags.
   - The editor works on a scratch copy, and the result is marked unverified.
     The skill never writes the live file. This is the build report's ruling
     7, applied to every run without agent-practice-docs.

   The fallback scan keeps `check_prose.py scan` and the modules it needs. Its
   rules are frozen at the version that merges with the writing-checker
   branch. New rules land in agent-practice-docs only.
4. **Remove the session code:** `prose_session.py`, `prose_integrity.py`,
   `prose_transfer.py`, `prose_links.py` and `prose_brief.py`, with their tests.
   agent-practice-docs now owns those tests.
5. **Remove the vendored standard,** `communication-standard.vendored.md` and
   `test_vendored_pin.py`.

### Follow-up defects

The design found three gaps in agent-practice-docs's own link handling. Each affects the
`dangling` check today. They are out of scope here and get issue reports in
`docs/issues/` during the build:

- The parser slugs raw heading source, not rendered text. Links to headings
  that contain links or emphasis can be reported wrongly.
- The parser does not read HTML `<a href>` links or decode percent-encoded
  fragments.
- Self-links such as `[x](#slug)` produce no edge, so a broken self-link is
  never reported.

## Error handling

- **Unreadable file or bad options:** exit 2 with one plain sentence on stderr.
  Nothing is written.
- **Outside any repo:** not an error. `check` reports `partial` coverage with
  the issue "no repo, so paths and inbound links were not checked". `prepare`
  and `verify-edit` use the document's own links, which are the only ones
  that can exist.
- **Inside a repo, but its files cannot be listed or read**, for example Git
  fails or a file read fails:
  - `check` still scans the document. Coverage is `partial`, and the issues
    name what could not be read. The scan is advisory, so a partial answer is
    better than none.
  - `prepare` exits 2 and writes no session. Without the full inbound-link
    set, a linked heading could go unfrozen.
  - `verify-edit` exits 2 and applies nothing, for the same reason.
- **The source changes during `prepare`:** exit 2, and the session folder is
  not created. The staged-scan approach ports unchanged.
- **Session from the old scripts** (manifest version 1): `verify-edit` exits 2
  and says to run `prepare` again with agent-practice-docs.
- **Apply failures** keep today's handling:
  - a refused copy gives `source-changed`, not applied;
  - a failed read-back gives `mismatch`, applied, with a restore instruction;
  - a failed folder flush gives `mismatch`, applied, with a crash warning.

## Testing

The checker's own tests port first and must pass before any behavior changes.
These are `test_prose_checker`, `_references`, `_definitions`, `_git`,
`_integrity`, `_scope`, `_session` and `_anchors`. They are rewritten against
the agent-practice-docs modules and CLI. The skill, agent, manifest and hook tests stay in
writing-docs.

The six injected faults from the handoff each keep a named test that asserts
`verify-edit` refuses and the live file is unchanged:

| Fault | Current test on the `writing-checker` branch |
|---|---|
| An edited frozen region | `test_edited_frozen_region_is_mismatch` |
| A renamed linked heading | `test_renamed_linked_heading_is_mismatch` |
| The source changed after `prepare` | `test_source_changed_after_prepare_blocks_apply` |
| An added code fence | `test_added_code_fence_is_mismatch` |
| A copied protected sentence | `test_copied_frozen_bytes_are_indeterminate` |
| Links the brief did not offer | `test_link_to_unoffered_file_is_mismatch`, `test_added_html_link_to_offered_file_is_mismatch`, `test_link_with_query_is_mismatch` |

New tests cover what changes.

**Inbound links.** Each case below freezes the heading, and renaming it gives
`mismatch`:

- a heading linked only from a file agent-practice-docs excludes or ignore-marks;
- a heading linked only from a `.markdown` file;
- a heading linked only by an HTML `<a href>`;
- a heading linked only by a percent-encoded fragment;
- a heading linked only by a self-link in the document;
- a heading linked only from a non-Markdown reference source, found by
  agent-practice-docs's reference extractor;
- a heading that contains a link, linked by its GitHub fragment.

A link added between `prepare` and `verify-edit` gives `source-changed`.

**Path resolution.**

- Paths to a tracked document, a heading in one, and a tracked non-Markdown
  file are not flagged, and each gets the right `offer_link`.
- A path to an untracked unignored file is not flagged and gets no offer.
- An ignored file, a path outside the repo and a missing heading are still
  flagged.

**Offered path links.**

- An offered path link in editable prose passes.
- The same link inside a table, a linked heading or outside the limited range
  gives `mismatch`.
- An offered link whose target file is deleted, or whose heading is renamed,
  between `prepare` and `verify-edit` gives `mismatch`.

**Other surfaces.**

- **Slug parity:** the comparison described under
  [Inbound links](#inbound-links-and-linked-headings).
- **CLI and MCP parity:** `check` and `frozen-regions` return identical JSON
  from the CLI and over MCP.
- **Existing gate:** `writing verify` keeps its behavior, and it now also
  catches a renamed linked heading.
- **Off-repo behavior:** a file outside any repo scans with partial coverage.
  `prepare` and `verify-edit` still refuse every injected fault there.
- **Unreadable repo:** when Git fails inside a repo, `prepare` and
  `verify-edit` exit 2.
- **Plain words:** text and Markdown output contain no rule keys.
- **Engine field:** `writing standard --format json` carries the `engine`
  field in both scopes.
- **Region kinds:** `active_region_kinds.linked_heading` is `true` in the doc
  scope, the no-file `frozen-regions` form, and the MCP resource, on-repo and
  off-repo.
- **Reference-source extraction:** a `path#slug` mention in a source file
  matched by `reference_include` freezes the heading and is named in
  `linked_from`. A mention of another file, a missing heading, or a file
  outside `reference_include` freezes nothing.

**Measurement before the owner rolls it out.** These runs repeat the build
report's measurements against the agent-practice-docs engine:

- Replay the two OCR cleanup cases: the README, and the CLI orchestration
  guide in limited and whole modes.
- Rerun the four-repo pdomain trial. List every flagged path with the reason it
  does not resolve. The trial note does not say why 12 paths stayed flagged.
  The bound is that no flagged path is a file Git lists in that repo.
- Report how many references now get an offered link.
- Report how many more headings are frozen than the checker freezes on the
  same files, and from which new sources.

## Adversarial Review

- **A freeze looser than today's is the main risk.** Building inbound links
  from index edges would have missed excluded files, HTML links, self-links,
  encoded fragments and `.markdown` files. The design ports the checker's
  reader over every Markdown file instead, and a named test pins each case.
  The freeze can only grow: reference sources are new inputs.
- **The two slug rules disagree on some headings.** agent-practice-docs's rule slugs raw
  source, so it would freeze the wrong line for a heading that contains a link.
  The checker's rule wins for freezing, and the parity test lists every
  difference. The frozen set therefore matches today's on every heading.
- **The freeze could grow and surprise authors.** Reference sources now freeze
  headings that the checker left editable. The measurement reports how many.
  The cost is that an editor may not rename a heading that some source file
  links to, which is the purpose of the freeze.
- **The existing `writing verify` gate gets stricter.** It now also fails when
  a linked heading changes. A branch that renamed a linked heading and fixed
  every link in the same change would now fail it. That rename was already a
  broken link for any copy of the file at the base. The owner should confirm
  this is wanted. The alternative is to leave `writing verify` on its current
  three kinds.
- **Reading the whole tree on every call costs time.** The checker already
  does this on every run, so the port is no slower. MCP calls pay it too.
  Caching by file hash is a later optimization.
- **Accepting untracked files widens what resolves.** A path to an untracked
  scratch file stops being flagged. It gets no offered link, so no edit can
  add a link to a file that may never be committed. Ignored files still do
  not resolve.
- **The fallback scan will drift from agent_practice_docs's.** That is accepted. The
  fallback is advisory, frozen and used only without agent-practice-docs. It never writes
  the live file.
- **A session path is trusted on the CLI.** `verify-edit --apply` writes the
  file that the sealed manifest names. The digest check stops an edited
  manifest, as today. The CLI runs with the caller's own rights, the policy
  `frozen-regions` already documents.
- **Rejected: building inbound links from the index.** See the first item.
- **Rejected: fixing agent-practice-docs's parser in this change.** It would change what
  `dangling` reports across every repo agent-practice-docs serves. That needs its own
  review, so the defects are filed separately.
- **Rejected: renaming the existing `writing verify`.** Other tools call it as
  a gate. A new name for the session check costs nothing.
- **Rejected: a shared library imported by both repos.** writing-docs would
  need agent-practice-docs installed as a Python package in the plugin's environment. The
  CLI boundary is simpler, and the plugin already calls the CLI.
- **Rejected: porting `compare` as a command.** Nothing calls it, and
  `verify-edit` covers it. Keeping the function keeps its tests.
- **Rejected: `prepare` and `verify-edit` over MCP now.** See
  [MCP surface](#mcp-surface).

## Resolution

The owner approved this design on 2026-11-24, through the agent-practice-building
coordinator, and answered its two open choices:

- **The existing `writing verify` gate** reports a renamed linked heading as a
  warning, not a failure. A later release may make it a failure. This
  replaces the stricter behavior proposed under
  [Adversarial Review](#adversarial-review).
- **Untracked files** resolve and get no offered link, as proposed. The choice
  lives in one setting in `writing/resolve.py`, so it is easy to change. The
  owner asked for an explanation and may still choose otherwise.

The build follows the
[implementation plan](../plans/2026-11-24-writing-checker-engine.md) on branch
`writing-engine`. No push, release or install without the owner.

Restored as --link-source after the final review found the removal unfroze headings linked from declared ignored files.
