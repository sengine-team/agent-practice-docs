<!-- agent-practice-docs: ignore -->

# Run the prose checker during authoring

Use the checker on the written draft, the candidate for the final editor, and the final document.
The standard's self-check and the fact-preservation ledger still require reader judgment. Flags
about length, wording, headings, IDs, and unexplained references are advisory.

Every call goes through one wrapper, `writing_engine.py`, in the `write-readably` skill's
`scripts/` folder. From `edit-for-readability` that is `../write-readably/scripts/writing_engine.py`.
Set `pilot_python` to a Python 3.13 or later interpreter and `wrapper` to that script.
Install `markdown-it-py` 4.x in that interpreter to enable the fallback scan.

## Pick the mode first

```sh
"$pilot_python" "$wrapper" mode --json
```

This prints `{"mode": "engine" | "fallback", "reason": "..."}` and exits 0. Say which mode you are in.

- **Engine mode.** agent-practice-docs 0.12.0 or later is installed. The wrapper passes your arguments to
  `agent-practice-docs writing check`, `prepare` and `verify-edit`, and returns agent-practice-docs's output and exit
  code unchanged. Only this mode can verify an edit.
- **Fallback mode.** agent-practice-docs is missing, too old, slow or failing. `reason` says which. The
  wrapper runs a frozen, read-only scan of the text. It never verifies and never writes the live
  file, so every result is unverified. If Markdown-it-py is also missing, the scan reports
  `checker unavailable`. Then apply the standard's self-check and the existing read-only
  protection and fidelity checks.

Set `WRITING_DOCS_AGENT_PRACTICE_DOCS` to use an agent-practice-docs that is not on `PATH`.

## Scan a document

```sh
"$pilot_python" "$wrapper" check "$document" --format json
```

Options are agent-practice-docs's: `--repo`, `--format text|json|markdown`, `--profile`,
`--definition-source` (repeatable), `--link-source` (repeatable), `--git-repo`,
`--commit-url-template` and `--compare-url-template`. Without `--repo`, agent-practice-docs uses the Git
repository that holds the file, or reads a standalone document alone. A standalone document still
checks same-file links. Use `--link-source` for a Markdown file in the repository that Git
ignores but whose links still count.

The fallback scan understands `--format`, `--repo`, `--profile`, `--definition-source`,
`--git-repo` and the two URL templates, and ignores the rest. It prints
`fallback scan: unverified (<reason>)` on stderr.

Exit codes: 0 when the scan finished, with or without flags. 2 when the file cannot be read or
the options are wrong. In engine mode, the JSON report carries `schema`, `coverage`, `metrics`,
`readability_editor` (`eligible`, `status`: `eligible` or `skip`, `reasons`, `doc_kind`,
`code_table_ratio` and `checklist_ratio`), `findings` (each with `rule`, `line`, `column`,
`evidence` and `message`), `references` (each with a `status` of `file`, `heading`, `defined`,
`conflicting` or `unresolved`, and an `offer_link`) and `protected` regions. Fallback mode emits
the same `readability_editor` object. Report `partial` coverage and explain significant gaps. A
report is current only while its `source_sha256` matches the bytes you are handing on.

### Eligibility for the LLM readability-editor loop

Fast deterministic `writing check` lints always run, including on skipped docs. The LLM
`readability-editor` rewrite loop is reserved for long-form human prose (manuals, guides,
architecture docs, specs and reports). A document reports `readability_editor.status: "skip"` by
default when any of these deterministic rules match:

- Declared `kind` (Agent Index or frontmatter) is `feature`, `runbook` or `checklist`.
- Path is under `docs/features/`, `runbooks/` or `checklists/`, filename contains `runbook` or
  `checklist`, or filename is `TEMPLATE.md`.
- Checklist structure: at least 3 Markdown checkbox items (`- [ ]` / `- [x]`) making up at least
  35% of non-empty non-heading body lines.
- High code/table ratio: at least 50% of non-frontmatter body bytes in fenced/indented code blocks
  and Markdown tables, or at least 60% including inline code spans.
- Short structured document: fewer than 250 prose words with at least 3 structured lines (list
  items, code blocks or tables) making up at least 50% of non-frontmatter body bytes.

Give the reviewer or editor current flags with source locations, coverage, and any reason to keep
flagged wording. Include the source facts and frozen contract as required by the skill. A bare ID
or hash is more useful when the prose names what it identifies. Keep technical terms that fit the
reader and explain them where needed.

Some shapes look like plan IDs but name something readers can look up. The scan does not flag
issue and pull request numbers such as `#208` or `gh-212`, release tags such as `v0.9.1` or `v2`,
lint rule codes such as `RUF002` or `PLR0913`, or hash names such as `SHA-256`. Lint codes are
told apart by shape alone: one to four capitals and three or four digits. A plan ID of that shape,
such as `T100`, is therefore not flagged, so keep house plan IDs to one or two digits. Upper-case
`GH-12` is still flagged, because only lower-case `gh-` marks an issue.

In a code span, an upper-case name such as the environment variable `XDG_CONFIG_HOME` is not
flagged. It is flagged when one of its parts is a number or a short ID, as in `PHASE_2` or `D5_2`.

Module names with a digit, such as `cv2` and `h5py`, are not plan IDs. With a repository, neither are
the packages that the repository's root `pyproject.toml` or `package.json` declares. A manifest
that is missing, unreadable or does not parse adds no names.

Plan IDs put capitals or lower case before the number, as in `D5`, `F12`, `REQ-12` or `job_42`.
A capitalised word before the number marks a product or class name, such as `Context7` or
`HyphenV1`, so the scan does not flag it. A plan label such as `Phase2`, `Task3` or `Wave2` is
still flagged.

## Link readers to an explicit definition

The scan groups repeated reference flags by what they name. Use `--format markdown` for links to
each occurrence. Pass `--definition-source FILE` for an authoritative Markdown source from the
authoring brief, and repeat it for more sources. The target file is checked automatically.

If named sources conflict, confirm the intended meaning with the author. If no name is found,
record what explanation is missing. A literal or another bare ID cannot supply that explanation.

In the draft, use descriptive link text. For example, use `[Verify backups](#verify-backups)`
when that heading exists. Keep the literal ID next to its name if readers need it for lookup. For
a hash, give its role, such as the review base or the revision that contains a fix, and link to
supporting evidence when the target is verified.

## Link Git commits

`agent-practice-docs writing link-commits` previews links for commit-shaped references. It is engine only.
The wrapper has no subcommand for it, so run agent-practice-docs directly and only when `mode` says engine.
Without the engine, name the commit's role in prose and leave the literal unlinked.

```sh
agent-practice-docs writing link-commits "$document" --git-repo "$commit_repo" \
  --commit-url-template 'https://forge.example/team/project/commit/{commit}' \
  --compare-url-template 'https://forge.example/team/project/compare/{base}{operator}{head}'
```

The author supplies the URL formats and checks that they lead to the intended forge. Review the
preview, incorporate the approved links, then scan again before the substantive review.

## Clean up an existing document

Use one session for the whole cleanup of a document that already exists. `prepare` builds the
session and `verify` checks the result. Neither one edits the candidate, and neither one calls
an editor. The editor is the only writer, and it writes only the session's `candidate`.

For a file in a Git repository, put the session folder `$session` under the repository's
shared Git folder, in `writing-sessions`:

```sh
session="$(git -C "$(dirname "$document")" rev-parse --path-format=absolute --git-common-dir)/writing-sessions/$name"
```

`$name` is a new name for this cleanup, such as the document's file name. This folder is never
untracked and never committed. agent-practice-docs's walk skips it, so a session's `candidate.md` never
counts as a file that links to the document. A worktree shares it with its main checkout. The
engine can verify only when both the file and the session folder are where agent-practice-docs can see them.
On a sandboxed host that means inside agent-practice-docs's workspace root, and the repository's Git folder
is inside it whenever the repository is. Otherwise the wrapper falls back, and the result is
unverified.

Outside a Git repository, agent-practice-docs cannot verify the file anyway. Use a new scratch folder, and
treat the run as unverified.

`prepare` creates the `writing-sessions` folder when it is missing. The session folder itself
must not exist, or must be empty. `prepare` refuses any other folder, and the fallback refuses a
symlink too. Delete the session folder when the cleanup ends.

```sh
"$pilot_python" "$wrapper" prepare "$document" --session "$session" --json \
  --protect-lines START:END:KEY --editable-lines START:END --repo "$repo"
```

- In engine mode, agent-practice-docs computes the freeze contract itself. That includes headings that other
  files link to. Do not pass frozen regions.
- Pass one `--protect-lines START:END:KEY` for each Superpowers or project region that must stay
  byte for byte. The key names the authority, such as `superpowers-task-header`. This is the only
  freeze input the caller supplies.
- Pass `--editable-lines START:END` only for a limited edit. Everything outside that range
  is frozen. Omit it when the whole document may change.
- Omit `--repo` for pasted text and conversation drafts. Add `--link-source`, `--git-repo`,
  `--commit-url-template`, `--compare-url-template`, `--profile` and `--definition-source` when
  the authoring brief supplies them.

`prepare` prints JSON with `schema`, `session`, `source`, `source_sha256`, `mode`, `candidate`,
`brief` and `session_sha256`. `mode` is `whole`, or `limited` with `--editable-lines`. The session
folder also holds `source.snapshot`, `contract.json`, `scan.json` and `manifest.json`.
`session_sha256` is a digest of the session's own files, so `verify` refuses a folder whose
record changed. The controller keeps it outside the session folder, for example in its own notes,
and passes it to `verify`.

In fallback mode, `prepare` writes only `candidate.md`, `source.snapshot`, `scan.json` and
`manifest.json`, with schema `writing-docs.fallback-session/1` and `mode: "fallback"`. It has no
brief or contract, so the editor works on the candidate under the frozen regions the controller
already collected. It exits 2 for a folder that is not new and empty.

Give the editor the `candidate` path to rewrite, the `brief` to read, and the combined frozen
contract. The `brief` has five sections:

- `## Protected` lists what must not change.
- `## Suggestions` lists advisory flags with their locations.
- `## Verified links and definitions` lists resolved references the prose can use.
- `## Questions for the author` lists what the checker could not settle.
- `## Leave unchanged` lists regions the editor must not touch.

Relay the questions to the author. Do not guess answers to them.

```sh
"$pilot_python" "$wrapper" verify "$session" \
  --session-sha256 "$session_sha256" --json
```

Add `--apply` only for a confirmed file target. It copies the candidate onto the live file, and
only after a `pass`. Pasted text and conversation drafts never take `--apply`. In fallback mode
`verify` always prints `status: "unverified"` with `applied: false` and exits 1, so the live file
stays untouched. A session that fallback `prepare` wrote stays unverified even if agent-practice-docs
appears later.

| Exit | Status | What to do |
|---|---|---|
| 0 | `pass` | Deliver the result. With `--apply`, the live file now holds the candidate. |
| 0 | `ineligible` | Short structured operational or code/table-heavy doc; skip the LLM readability-editor rewrite loop (`applied: false`, live file untouched) and keep deterministic `writing check` lints active. |
| 1 | `mismatch` | A protected region changed. Keep the candidate, report the cleanup incomplete. With `applied: true`, the live file was changed but not confirmed. Check it against the candidate and report it. The session's `source.snapshot` holds the original bytes to restore it. |
| 1 | `indeterminate` | Verify the affected regions with independent authority, else report incomplete. |
| 1 | `source-changed` | The live file changed since `prepare`, or the copy could not be written. The live file is untouched. Keep the candidate and report it. |
| 1 | `unverified` | Fallback mode, or the engine is absent. The wrapper also gives this for a missing manifest, a manifest agent-practice-docs did not write, or a tampered fallback manifest, such as one that does not match `session_sha256`. The live file is untouched. Present the candidate as unverified. |
| 2 | session error | agent-practice-docs found an engine session damaged, from an older format or not matching `session_sha256`, or it cannot read the repository files. Present the candidate as unverified. Do not run the editor again. |

With `--json`, `verify` prints `schema`, `status`, `issues`, `integrity`, `candidate_sha256`,
`advisories`, `applied` and `accepted_links`. `issues` holds plain sentences. Advisories never
change the exit code. Final flags never start a second editing pass. Report them with the result.

The editor may add a link that the brief offered under `## Verified links and definitions`. The
engine accepts those links and lists them as `accepted_links`. Each accepted link must sit in
editable prose: outside every protected region, inside the editable range of a limited edit, and
not in a linked heading or a table. Any other added link is a `mismatch`, and a removed link is a
`mismatch`. The engine reads the link's target again at verify time, so a target deleted or a
heading renamed after `prepare` also gives `mismatch`.

When several writers share the document or its backlink sources, keep `verify --apply` inside a
single-writer scope or under a coordinated lock that covers them. If that cannot be arranged,
retain the candidate and report the transfer incomplete.
