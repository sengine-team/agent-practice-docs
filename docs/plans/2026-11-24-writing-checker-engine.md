---
Status: implemented
Owner: agent-practice-docs
Created: 2026-11-24
Last verified: 2026-12-25
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/writing-standard.md
Disposition: Build plan for the writing checker engine; executing on branch writing-engine.
---

# Writing Checker Engine Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** I1
- **Last verified:** 2026-12-25
- **Audience:** how-to
- **Read when:** implementing or reviewing a task of the writing checker engine
  build on branch `writing-engine`.
- **Search terms:** writing check, prepare, verify-edit, link-commits, inbound
  links, linked heading, offered link, writing engine port
- **Relates to:** [writing checker engine design](../specs/2026-11-24-writing-checker-engine.md)
- **Evidence:** `src/agent_practice_docs/writing/`, `src/agent_practice_docs/interfaces/cli/__init__.py`, `src/agent_practice_docs/interfaces/mcp/__init__.py`;
  the earlier checker scripts at commit `a83097f`

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Spec:** [writing checker engine design](../specs/2026-11-24-writing-checker-engine.md).
Read it before any task. Where this plan and the spec differ, the spec's Resolution section
wins, then this plan.

## Goal

Port the writing-docs prose checker into agent-practice-docs as `agent-practice-docs writing check`, `prepare`,
`verify-edit` and `link-commits`. Linked headings are frozen on every surface. Paths that
resolve get offered links. The existing `writing verify` gate warns on a renamed linked
heading.

## Architecture

The build runs in two phases.

Tasks 1 and 2 port the checker faithfully into `src/agent_practice_docs/writing/` and port its
module-level tests. No behavior changes in that phase. The checker's own test suite is the
proof that the port is faithful.

Tasks 3 to 7 then make the changes the spec describes, one area per task:

- inbound links;
- path resolution;
- the public `check` payload;
- the session CLI;
- the freeze surfaces.

Task 8 updates the docs.

The engine reads the working tree fresh on every call and never reads the stored index
database. The session folder's internal `scan.json` keeps the checker's current internal shape,
so the brief and link code port unchanged. The public `check` payload, schema
`agent_practice_docs.writing.check/1`, is built from it by one function in `payload.py`. The CLI and MCP
both call that function.

## Tech Stack

- **Language / runtime:** Python 3.13
- **Key libraries:** markdown-it-py (already a dependency), Typer, the `mcp` package
- **Test harness:** pytest, Typer `CliRunner`
- **Other tooling:** ruff, basedpyright in strict mode, `make lint-check format-check typecheck test`

## Global Constraints

- Source of the port: the scripts folder of the earlier write-readably skill
  at commit `a83097f`, and the tests in `../../tests/` beside it. Read them. Do not change
  them.
- No push, release, install or version bump. Commit on branch `writing-engine` only.
- No new runtime dependencies.
- No `# type: ignore`, `# pyright: ignore` or `noqa` added to pass the gate.
- Readability flags never block. Only `verify-edit` refuses, and only for protected-text faults.
- Owner-facing text and Markdown output name rules in plain words: "long sentence",
  "generic heading", "bare tracking code", "unexplained reference", "house phrase". Never
  print a rule key such as `long-sentence` there. JSON keeps the key in `rule` and adds
  `rule_name`.
- Untracked files: they resolve and get no offered link. The rule lives in exactly one
  setting, `OFFER_LINKS_TO_UNTRACKED: Final = False` in `src/agent_practice_docs/writing/resolve.py`.
- `writing verify` reports a renamed linked heading as a warning. Its exit code and `ok` stay
  as they are today.
- The existing `writing verify` and `standard` commands keep their current output fields. New
  fields may be added.
- Each task's gate: `uv run ruff check`, `uv run ruff format --check` and
  `uv run basedpyright` on touched files, plus `uv run pytest -q` on the task's tests and on
  `tests/test_cli_writing.py tests/test_server_writing.py tests/test_writing_content.py`.

## Review Focus

- **Windows line endings and a final line without a newline.** The byte mapping in `prepare`
  and `verify-edit` must keep them, and a CRLF document must round-trip unchanged on a
  pass. Task 6 adds `test_cli_crlf_document_round_trips`.
- **A document path with spaces or non-ASCII characters.** All four commands must work on it,
  and the offered link must be percent-encoded the way the checker encodes Git links. Task 4
  adds `test_offer_link_for_path_with_space`.
- **A heading linked twice under GitHub's duplicate rule.** For two `## Setup` headings, a link
  to `#setup-1` freezes only the second. Task 3 adds `test_duplicate_heading_suffix_freezes_second`.
- **A repo where the document is a symlink, or the session folder is inside the repo.**
  `verify-edit --apply` writes through the symlink as today. A session folder inside the repo
  must not be counted as an inbound-link source. Task 6 adds
  `test_session_folder_inside_repo_is_not_a_link_source`.
- **A large repo.** `check` on one file in this repo must finish in under 10 seconds on a warm
  run. Task 5 records the time in the commit message. This is a smoke check, not a test.

## Complexity budget

| Item | Budget | Planned | Over by | Reason |
|---|---|---|---|---|
| New modules or packages | 16 | 16 | 0 | Ported existing writing-checker modules under `src/agent_practice_docs/writing/` |
| New external services or daemons | 0 | 0 | 0 | |
| New protocols or wire formats | 0 | 0 | 0 | |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | |
| New lines, estimated | 3700 | 3700 | 0 | Historical port of ~3,700 lines from `write-readably` scripts |

Owner approved over-budget items: 2026-11-24: "approved porting the writing checker engine into agent-practice-docs"

## Library search

not needed: ports existing `write-readably` checker scripts with no new runtime dependencies.

---

## Task 1 — Port the scan engine without changing behavior

**Files:**
- created: `src/agent_practice_docs/writing/scope.py` from `prose_scope.py`
- created: `src/agent_practice_docs/writing/rules.py` from `prose_rules.py`
- created: `src/agent_practice_docs/writing/known_names.py` from `prose_known.py`
- created: `src/agent_practice_docs/writing/git_refs.py` from `prose_git_refs.py`
- created: `src/agent_practice_docs/writing/git_links.py` from `prose_git.py`
- created: `src/agent_practice_docs/writing/definitions.py` from `prose_definitions.py`
- created: `src/agent_practice_docs/writing/anchors.py` from `prose_anchors.py`. This is temporary; Task 3
  replaces it with `inbound.py`.
- created: `src/agent_practice_docs/writing/paths.py` from `prose_paths.py`. This is temporary; Task 4
  replaces it with `resolve.py`.
- created: `src/agent_practice_docs/writing/check.py` from `prose_report.py`
- modified: `src/agent_practice_docs/type_defs.py`, to add `is_list`, `is_integer` and `records` if missing
- created: `tests/writing_engine_support.py`, the shared test helpers
- created: `tests/test_writing_engine_scope.py`, `test_writing_engine_scan.py`,
  `test_writing_engine_references.py`, `test_writing_engine_definitions.py`,
  `test_writing_engine_git.py` and `test_writing_engine_anchors.py`

**Interfaces:**
- in: nothing from other tasks.
- out:
  - `agent_practice_docs.writing.check.scan_document(file: Path, source: bytes, contract: Path | None, options: CheckOptions) -> ScanResult`
  - `CheckOptions`, a frozen dataclass with these fields:
    - `repo: Path | None = None`
    - `reference_sources: tuple[Path, ...] = ()`
    - `git_repo: Path | None = None`
    - `links: GitLinks = GitLinks()`
    - `profile: Path | None = None`
    - `definition_sources: tuple[Path, ...] = ()`
  - `ScanResult`, with the fields `evidence`, `groups`, `git_references`, `contract` and
    `data`, as on the branch.
  - `rules.scan(scope, profile, *, paths: PathResolver | None)`, where `PathResolver` is a
    `typing.Protocol` with `def resolves(self, value: str) -> bool`.
  - `tests/writing_engine_support.py` exposes `scan_report(file: Path, *args: str) -> dict[str, object]`.
    It parses the checker's old `scan` CLI flags (`--repo`, `--contract`, `--git-repo`,
    `--commit-url-template`, `--compare-url-template`, `--profile`, `--definition-source`,
    `--reference-source`) into `CheckOptions`, calls `scan_document` and returns `.data`.
    Ported tests call it where they called `report("scan", ...)`.

**Steps:**
- [x] Copy each script to its module. Replace `from prose_x import` with
  `from agent_practice_docs.writing.x import`. Replace `prose_types` helpers with `agent_practice_docs.type_defs`.
  Change nothing else in behavior.
- [x] Replace `scan_document`'s keyword arguments with `CheckOptions`. Type `paths` with
  `PathResolver`.
- [x] Port these test files: `test_prose_scope.py`, `test_prose_checker.py`,
  `test_prose_references.py`, `test_prose_definitions.py`, `test_prose_git.py` and
  `test_prose_anchors.py`. Turn CLI calls into `scan_report` calls, and keep every assertion.
  Leave out the tests of `link-commits` and of CLI exit codes; Tasks 5 and 6 port them through
  the new CLI. List every test you left out in the commit message, with the task that ports it.
- [x] Run the new tests. Expected: all pass.
- [x] Run the task gate. Expected: clean.
- [x] Commit: `feat(writing): port the prose scan engine from writing-docs`.

## Task 2 — Port the session engine without changing behavior

**Files:**
- created: `src/agent_practice_docs/writing/session.py` from `prose_session.py`, without the brief code
- created: `src/agent_practice_docs/writing/brief.py` from `prose_brief.py`
- created: `src/agent_practice_docs/writing/links.py` from `prose_links.py`
- created: `src/agent_practice_docs/writing/integrity.py` from `prose_integrity.py`
- created: `src/agent_practice_docs/writing/transfer.py` from `prose_transfer.py`
- created: `tests/test_writing_engine_session.py`, `test_writing_engine_integrity.py` and
  `test_writing_engine_workflow.py`

**Interfaces:**
- in: `scan_document` and `CheckOptions` from Task 1.
- out:
  - `session.prepare(source: Path, directory: Path, options: PrepareOptions) -> Session`
  - `PrepareOptions`, a frozen dataclass with these fields:
    - `check: CheckOptions`
    - `frozen_regions: Path | None`. Task 3 removes it.
    - `protect_lines: tuple[FrozenLines, ...]`
    - `editable_lines: tuple[int, int] | None`
  - `session.verify(directory: Path, *, apply: bool, session_sha256: str) -> Verification`
  - `session.SESSION_FILES`, the tuple of sealed file names
  - `tests/writing_engine_support.py` gains `prepare_session(file: Path, session: Path, *args: str) -> Session`
    and `verify_session(session: Path, digest: str, *, apply: bool = False) -> Verification`.
    They parse the old `prepare` flags the same way `scan_report` parses `scan` flags.

**Steps:**
- [x] Copy the modules, as in Task 1. Move every brief-rendering function out of `session.py`
  into `brief.py`; `session.py` must come in under 800 lines.
- [x] Port `test_prose_session.py`, `test_prose_integrity.py` and `test_prose_workflow.py`
  through the helpers. Keep every assertion. Leave out CLI-only tests, such as
  `test_cli_prepare_then_verify_pass` and `test_cli_rejects_unsupported_session_options`, and
  list them in the commit message for Task 6.
- [x] Confirm that these six fault tests pass:
  - `test_edited_frozen_region_is_mismatch`
  - `test_renamed_linked_heading_is_mismatch`
  - `test_source_changed_after_prepare_blocks_apply`
  - `test_added_code_fence_is_mismatch`
  - `test_copied_frozen_bytes_are_indeterminate`
  - `test_link_to_unoffered_file_is_mismatch`
- [x] Run the task gate. Expected: clean.
- [x] Commit: `feat(writing): port the editing session engine from writing-docs`.

## Task 3 — Inbound links and linked headings

**Files:**
- created: `src/agent_practice_docs/writing/inbound.py`, which replaces `anchors.py`; delete `anchors.py`
- modified: `src/agent_practice_docs/writing/standard.py`, at `compute_frozen_regions`
- modified: `src/agent_practice_docs/writing/check.py` and `session.py`, to drop `reference_sources` and
  `frozen_regions` and use `inbound.py` and `compute_frozen_regions` directly
- modified: the ported tests that passed `--frozen-regions` or `--reference-source`
- created: `tests/test_writing_engine_inbound.py`
- created: `scripts/writing_slug_parity.py`, which prints the slug differences

**Interfaces:**
- in: the link reader and the `_headings` slug rule, ported in Task 1 as `anchors.py`.
- out:
  - `inbound.LinkedHeading`, a frozen dataclass with the fields `slug: str`, `line: int` and
    `linked_from: tuple[str, ...]`. Paths in `linked_from` are repo-relative, or the file name
    when there is no repo.
  - `inbound.InboundLinks`, a frozen dataclass with the fields
    `headings: tuple[LinkedHeading, ...]` and `issues: tuple[str, ...]`.
  - `inbound.linked_headings(file: Path, source: bytes, repo: Path | None, cfg: Config) -> InboundLinks`.
    It raises `InboundUnavailableError` when the repo's files cannot be listed or read.
  - `inbound.heading_slugs(source: bytes) -> dict[str, int]`, the checker's slug rule
  - `compute_frozen_regions(text, cfg, *, linked_headings: Sequence[LinkedHeading] = ())`. This
    replaces `inbound_slugs`. A heading is frozen when its line is in `linked_headings`; the
    slug and line come from `inbound.py`, not from `parse_markdown`.
  - `FrozenRegion` gains `linked_from: tuple[str, ...] = ()`.
  - `PrepareOptions` loses `frozen_regions`. `prepare` calls `compute_frozen_regions` with
    `load_config(repo)`, or `Config()` with no repo. It still accepts `protect_lines`.
  - `CheckOptions` loses `reference_sources`.

**Steps:**
- [x] Write the failing tests in `test_writing_engine_inbound.py`. Each one builds a Git repo in
  `tmp_path`, prepares and verifies a session, and asserts that renaming the heading gives
  `mismatch`:
  - `test_heading_linked_from_excluded_file_is_frozen`, with `exclude = ["notes/**"]`;
  - `test_heading_linked_from_ignore_marked_file_is_frozen`;
  - `test_heading_linked_from_dot_markdown_file_is_frozen`;
  - `test_heading_linked_by_html_anchor_is_frozen`, using `<a href="doc.md#steps">`;
  - `test_heading_linked_by_percent_encoded_fragment_is_frozen`, using `#caf%C3%A9`;
  - `test_heading_linked_by_self_link_is_frozen`;
  - `test_heading_linked_from_reference_source_is_frozen`, with `reference_include = ["src/**"]`
    and a `.py` file that holds `docs/doc.md#steps`. `reference_edges` is an index-build
    argument, not a config field, and the engine never builds the index, so it cannot affect
    this;
  - `test_heading_with_link_frozen_by_github_fragment`, for `## See [guide](g.md)` linked as `#see-guide`;
  - `test_duplicate_heading_suffix_freezes_second`.
- [x] Write these tests too:
  - `test_new_inbound_link_after_prepare_is_source_changed`;
  - `test_filesystem_mode_walks_tree`, with `mode = "fs"` and no Git;
  - `test_unlistable_repo_raises`, where Git fails;
  - `test_off_repo_uses_self_links_only`;
  - `test_reference_source_mention_of_other_file_freezes_nothing`;
  - `test_reference_source_missing_heading_freezes_nothing`.
- [x] Run them. Expected: they fail, because `inbound` does not exist yet.
- [x] Implement `inbound.py`. In Git mode, list the files with
  `git ls-files -z --cached --others --exclude-standard`, keeping names ending `.md` or
  `.markdown` in any case. In `fs` mode, walk the repo root and skip `.git`. Read reference
  sources with `agent_practice_docs.references.discover_reference_sources` and
  `scan_reference_source`, using the config's `reference_include` and `reference_exclude`. Note
  that `reference_include` has non-empty defaults in `config.py`.
- [x] Wire `check.py`, `session.py` and `verify` to it. `verify` compares the `InboundLinks` it
  records in `contract.json` against a fresh call, as the branch does today.
- [x] Add `scripts/writing_slug_parity.py`. It runs `inbound.heading_slugs` and
  `parse_markdown(...).headings` over every Markdown file Git lists in a repo, and prints each
  heading where the slugs differ as `path:line<TAB>checker-slug<TAB>agent-practice-docs-slug`. Run it on
  this repo, and save the output in the commit message.
- [x] Run the task tests and the ported tests. Expected: all pass.
- [x] Run the task gate, then commit: `feat(writing): freeze linked headings from every repo link source`.

## Task 4 — Path resolution and offered links

**Files:**
- created: `src/agent_practice_docs/writing/resolve.py`, which replaces `paths.py`; delete `paths.py`
- modified: `check.py`, `links.py`, `brief.py` and `session.py`
- created: `tests/test_writing_engine_resolve.py`

**Interfaces:**
- in: `CheckOptions`, `scan_document`, the offered-link manifest in `session.py`, and
  `links._accepts`.
- out:
  - `resolve.OFFER_LINKS_TO_UNTRACKED: Final = False`
  - `resolve.Target`, a frozen dataclass with the fields `path: str` (repo-relative),
    `heading: str | None` and `tracked: bool`
  - `resolve.RepoPaths`, a class built by `resolve.repo_paths(repo: Path, file: Path) -> RepoPaths`,
    with two methods:
    - `resolves(value: str) -> bool`, which satisfies `PathResolver`;
    - `target(value: str) -> Target | None`.
  - `resolve.offer_link(file: Path, repo: Path, target: Target) -> str | None` returns `None`
    when `not target.tracked and not OFFER_LINKS_TO_UNTRACKED`.
  - `ScanResult.data` gains `"resolved_references"`, a list of objects with the keys `text`,
    `occurrences` (`line` and `column`), `target` (the `Target` as a dict) and `offer_link`.
  - `links.offered_links` also returns `{"file": <abs path>}` for each resolved reference with
    an `offer_link`.

**Steps:**
- [x] Write the failing tests:
  - `test_tracked_doc_path_is_not_flagged_and_offered`
  - `test_heading_path_is_not_flagged_and_offered`, with `offer_link` ending `#steps`
  - `test_tracked_non_markdown_path_is_offered`
  - `test_untracked_unignored_path_is_not_flagged_and_not_offered`
  - `test_ignored_path_is_flagged`
  - `test_path_outside_repo_is_flagged`
  - `test_missing_heading_is_flagged`
  - `test_line_suffix_still_resolves`, for `docs/a.md:12-14`
  - `test_offer_link_for_path_with_space`
  - `test_offered_path_link_in_prose_passes`
  - `test_offered_path_link_in_table_is_mismatch`
  - `test_offered_path_link_in_linked_heading_is_mismatch`
  - `test_offered_path_link_outside_limited_range_is_mismatch`
  - `test_offered_link_to_deleted_file_is_mismatch`
  - `test_offered_link_to_renamed_heading_is_mismatch`
  - `test_untracked_policy_flag_enables_offers`, which monkeypatches
    `OFFER_LINKS_TO_UNTRACKED = True` and asserts the untracked path gets an offer
- [x] Run them. Expected: they fail.
- [x] Implement `resolve.py`. The tracked set comes from `git ls-files -z --cached`, and the
  untracked set from `git ls-files -z --others --exclude-standard`; folders are derived as
  `paths.py` does. A `path#slug` target resolves when the slug is in
  `inbound.heading_slugs(target_bytes)`. The relative path and percent-encoding of the offered
  link follow `git_links.py`'s URL encoding.
- [x] In `links._accepts`, refuse a file offer whose target no longer exists. This closes the
  deleted-target case.
- [x] Add a brief section, "Links you may add". It lists each `offer_link` with its places.
- [x] Run the tests. Expected: all pass, including every ported test.
- [x] Run the task gate, then commit: `feat(writing): resolve repo paths and offer links to them`.

## Task 5 — Public `check` payload, CLI and MCP tool

**Files:**
- modified: `src/agent_practice_docs/writing/payload.py`, `src/agent_practice_docs/cli.py` and `src/agent_practice_docs/server.py`
- modified: `src/agent_practice_docs/writing/check.py`, for text and Markdown rendering moved from
  `check_prose.py`
- created: `tests/test_writing_engine_check_cli.py`

**Interfaces:**
- in: `scan_document`, `CheckOptions` and `inbound.InboundUnavailableError`.
- out:
  - `payload.RULE_NAMES: Mapping[str, str]`, which maps each rule key to its plain name
  - `payload.check_payload(file: Path, repo: Path | None, result: ScanResult, coverage_issues: Sequence[str]) -> JsonObject`,
    with exactly the `agent_practice_docs.writing.check/1` shape in the spec
  - `payload.run_check(file: Path, repo: Path | None, options: CheckOptions) -> JsonObject`.
    It reads the file and runs the scan. When the repo is unreadable, it falls back to a
    document-only scan with `coverage: "partial"`.
  - CLI: `agent-practice-docs writing check FILE [--repo] [--format text|json|markdown] [--profile]
    [--definition-source ...] [--git-repo] [--commit-url-template] [--compare-url-template]`.
    It exits 0, or 2 with one sentence on stderr.
  - MCP: `agent_practice_docs_writing_check(file: str, repo: str | None = None, profile: str | None = None, git_repo: str | None = None) -> McpObject`.
    `file` must pass `validate_repo_relative_path` and `validate_source_path`.

**Steps:**
- [x] Write the failing tests:
  - `test_check_json_matches_schema`, which asserts the top-level keys and
    `schema == "agent_practice_docs.writing.check/1"`
  - `test_check_text_has_no_rule_keys`, which asserts that no `RULE_NAMES` key appears in the
    text or Markdown output and that the plain names do
  - `test_check_off_repo_is_partial`
  - `test_check_unreadable_repo_is_partial`, where Git fails
  - `test_check_cli_and_mcp_payloads_match`, which compares the JSON from `CliRunner` with the
    MCP tool's return value, using the server-construction helper in
    `tests/test_server_writing.py`
  - `test_check_exit_2_on_missing_file`
  - the scan tests that Task 1 left out, ported through the CLI
- [x] Run them. Expected: they fail.
- [x] Implement the payload, the CLI command and the MCP tool, so that both call
  `payload.run_check`.
- [x] Run the tests and the task gate. Time
  `uv run agent-practice-docs writing check AGENT-PRACTICE-DOCS.md --format json` on a warm second run in this repo,
  and put the time in the commit message.
- [x] Commit: `feat(writing): add agent-practice-docs writing check on the CLI and MCP`.

## Task 6 — Session CLI: `prepare`, `verify-edit` and `link-commits`

**Files:**
- modified: `src/agent_practice_docs/cli.py` and `src/agent_practice_docs/writing/session.py`
- created: `tests/test_writing_engine_session_cli.py`

**Interfaces:**
- in: `session.prepare`, `session.verify`, `PrepareOptions` and `git_links.preview_links`.
- out:
  - CLI `agent-practice-docs writing prepare FILE --session DIR [--repo] [--json] [--editable-lines START:END]
    [--protect-lines START:END:KEY ...] [--profile] [--definition-source ...] [--git-repo]
    [--commit-url-template] [--compare-url-template]`. With `--json`, it prints the
    `agent_practice_docs.writing.session/1` object; without it, the same fields as `key: value` lines.
  - CLI `agent-practice-docs writing verify-edit SESSION --session-sha256 HEX [--apply] [--json]`. With
    `--json`, it prints `agent_practice_docs.writing.verify-edit/1`.
  - CLI `agent-practice-docs writing link-commits FILE --git-repo PATH --commit-url-template URL
    [--compare-url-template URL] [--repo PATH]`, which writes the preview bytes to stdout.
  - The manifest is `"schema": 2`, with `"agent_practice_docs_version"` set to `agent_practice_docs.__version__`
    or the package metadata version. `verify` refuses `schema: 1` with the message
    "This session was written by the old writing-docs checker. Run agent-practice-docs writing prepare again."
  - The exit codes follow the table in the spec.

**Steps:**
- [x] Write the failing tests:
  - `test_cli_prepare_then_verify_edit_pass`
  - `test_cli_verify_edit_mismatch_exits_1`
  - `test_cli_bad_editable_lines_exits_2`
  - `test_cli_apply_is_opt_in`
  - `test_cli_old_session_schema_exits_2`
  - `test_cli_prepare_unreadable_repo_exits_2`
  - `test_cli_verify_edit_unreadable_repo_exits_2`
  - `test_cli_crlf_document_round_trips`
  - `test_session_folder_inside_repo_is_not_a_link_source`
  - `test_cli_link_commits_preview`
  - `test_cli_six_faults_refused`, parametrized over the six handoff faults through the CLI,
    asserting exit 1 and unchanged live bytes
  - `test_cli_six_faults_refused_off_repo`, the same faults on a file outside any repo
  - the CLI-only tests that Tasks 1 and 2 left out
- [x] Run them. Expected: they fail.
- [x] Implement the three commands and the manifest version. In `inbound.py`, a session folder
  inside the repo is excluded from link sources when its `manifest.json` names `"schema": 2`
  and a `source`.
- [x] Run the tests and the task gate. Commit:
  `feat(writing): add prepare, verify-edit and link-commits commands`.

## Task 7 — Freeze surfaces, the `writing verify` warning, and the engine field

**Files:**
- modified: `src/agent_practice_docs/cli.py`, for `writing frozen-regions`, `writing verify` and
  `writing standard`
- modified: `src/agent_practice_docs/server.py`, for `agent_practice_docs_writing_frozen_regions`, the
  `agent-practice-docs://writing/frozen-regions` resource and `agent_practice_docs_writing_standard`
- modified: `src/agent_practice_docs/writing/payload.py`
- modified: `tests/test_cli_writing.py` and `tests/test_server_writing.py`

**Interfaces:**
- in: `inbound.linked_headings`, `compute_frozen_regions(..., linked_headings=...)` and
  `FrozenRegion.linked_from`.
- out:
  - `active_region_kinds(cfg)["linked_heading"]` is always `True`.
  - `frozen-regions FILE` (CLI and MCP) includes `linked_heading` regions. Their JSON adds
    `"linked_from": [...]`; other kinds add `"linked_from": []`.
  - `writing verify --json` adds `"warnings"`, a list of objects with the keys `path`,
    `kind: "linked_heading"`, `slug` and `status` (`"modified"` or `"removed"`). The inbound
    fragments come from the current working tree and apply to both the base text and the head
    text. `ok` and the exit code ignore warnings. Text output prints
    `warning: linked heading <slug> in <path> was <status>`.
  - `writing standard --format json`, in both scopes and on MCP, adds
    `"engine": {"schema": 1, "commands": ["check", "prepare", "verify-edit", "link-commits"]}`.

**Steps:**
- [x] Write the failing tests:
  - `test_frozen_regions_reports_linked_heading`, on the CLI and MCP, with identical JSON
  - `test_active_region_kinds_linked_heading_true`, for the doc scope, no-file
    `frozen-regions` and the resource, on-repo and off-repo
  - `test_verify_warns_on_renamed_linked_heading`, which asserts exit 0, `ok: true` and one
    warning
  - `test_verify_no_warning_when_links_updated`
  - `test_standard_engine_field_both_scopes`, on the CLI and MCP
- [x] Update any existing test that asserted `linked_heading: False`, and note it in the commit
  message.
- [x] Run them. Expected: the new tests fail.
- [x] Implement the changes, and update the docstrings that say linked headings are deferred.
- [x] Run the tests, the task gate and the full `uv run pytest -q`. Commit:
  `feat(writing): freeze linked headings on every surface and warn in verify`.

## Task 8 — Documentation

**Files:**
- modified: `docs/architecture/writing-standard.md`, which gains the engine, the four commands,
  the JSON schemas, the inbound-link sources, the untracked-file setting and the `verify`
  warning
- created: three issue reports from `docs/issues/TEMPLATE.md`:
  - `docs/issues/2026-11-24-parser-slugs-raw-heading-source.md`
  - `docs/issues/2026-11-24-parser-skips-html-links-and-encoded-fragments.md`
  - `docs/issues/2026-11-24-self-links-produce-no-edge.md`
- modified: `docs/context/intent-map.md`, `docs/context/current-state.md` and `README.md`,
  wherever the writing commands are listed

**Interfaces:**
- in: the shipped behavior of Tasks 1 to 7.
- out: the docs, with `agent-practice-docs check --strict` passing and no new `dangling` issues.

**Steps:**
- [x] Write each document from the shipped code, not from the spec. Each issue report gives a
  failing example input.
- [x] Run `agent-practice-docs reindex` and `agent-practice-docs check --strict`. Expected: no errors.
- [x] Commit: `docs(writing): document the writing checker engine`.

## After the tasks

The controller runs these steps, not a task implementer:

1. A whole-branch review.
2. The measurement in the spec's Testing section, against the dev build with
   `uv run agent-practice-docs`.
3. The build report.
