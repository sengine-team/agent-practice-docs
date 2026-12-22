---
Status: retired
Owner: agent-practice-docs
Created: 2026-11-24
Last verified: 2026-12-18
Kind: issue
Level: I1
---

# The parser skips HTML links and does not decode percent-encoded fragments

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-12-18
- **Resolution:** Resolved
- **Severity:** Medium — broken HTML links go unreported, and valid encoded links fail
- **Affected version:** agent-practice-docs 0.11.x on branch `writing-engine` (commit `cb95864`)
- **Read when:** a link written as `<a href>` is never checked, a link with `%`-escapes in its
  fragment is reported as `dangling`, or a reference source gives an "unresolved backlink
  fragment" issue for a fragment that has `%` in the link.
- **Search terms:** dangling, html link, a href, percent-encoding, percent-encoded fragment,
  unresolved backlink fragment, references regex, _BARE_MD_RE, parse_markdown
- **Relates to:** [writing standard and freeze contract](../architecture/writing-standard.md)

## Summary

Two gaps sit in the same place. `parse_markdown` reads only Markdown links, so an
`<a href="a.md#x">` link produces no edge and is never checked. It also keeps a fragment as
written, so `#%C3%BCber-uns` is compared with the slug `über-uns` and does not match. A third,
narrower gap affects reference sources: the reference extractor cuts a fragment at the first
`%`.

## Impact

- A broken HTML link is never reported.
- A valid link with an encoded fragment fails `agent-practice-docs check --strict`.
- For reference sources, the false failure appears in the writing engine, as a coverage issue
  on `agent-practice-docs writing check`. The heading is still frozen. Only the `coverage` field drops to
  `partial` and an issue is listed.

## Environment / versions

```
agentic-docs 0.11.x, dev build (uv run agentic-docs), branch writing-engine at cb95864
Scratch git repos, each with documents under docs/ that have frontmatter and an Agent Index
```

## Evidence

### 1. An HTML link to a missing heading is not reported

`docs/a.md` has the headings `Plain` and `Über uns`, and no heading `no-such`. This is
the complete `docs/b.md`:

```text
---
Status: active
Last verified: 2026-11-24
---

# B

## Agent Index

- **Status:** active
- **Last verified:** 2026-11-24

[a](a.md)

<a href="a.md#no-such">html link to a missing heading</a>
```

```text
$ uv run agentic-docs check
ADVISORY orphan docs/b.md no inbound links
```

The HTML link on line 15 is not reported. `parse_markdown` lists no link for it. The
`[a](a.md)` link is there only so that `docs/a.md` is not an orphan.

### 2. A valid encoded fragment is reported as dangling

In a separate repo with the same `docs/a.md`, this is the complete `docs/b.md`:

```text
---
Status: active
Last verified: 2026-11-24
---

# B

## Agent Index

- **Status:** active
- **Last verified:** 2026-11-24

[a](a.md)

[encoded](a.md#%C3%BCber-uns)
```

```text
$ uv run agentic-docs check
ERROR dangling docs/b.md -> a.md
ADVISORY orphan docs/b.md no inbound links
```

The error is for line 15.
The link is valid on GitHub, which decodes the fragment before matching. agent-practice-docs compares
the fragment as written.

### 3. A reference source is cut at `%`

`docs/a.md` has the heading `## Café`. `src/x.py` holds `# see [x](docs/a.md#caf%C3%A9)`.
`agent-practice-docs.toml` sets `reference_include = ["src/**"]`. The commands run from the repo root.

```text
$ uv run python -c "
from pathlib import Path
from agentic_docs.references import scan_reference_source
for m in scan_reference_source(Path('.'), 'src/x.py'): print(m.raw_target, m.anchor)"
docs/a.md#caf%C3%A9 caf%C3%A9      # from the Markdown-link pattern
docs/a.md#caf caf                  # from the bare-path pattern
$ uv run agentic-docs writing check docs/a.md --format json
coverage: partial
coverage_issues: ['src/x.py: unresolved backlink fragment #caf.']
```

The bare-path pattern `[\w./\-]+\.md(?:#[\w./\-]+)?` in `src/agent_practice_docs/references.py` stops at
`%`, so it yields the fragment `caf`. The writing engine decodes the correct mention and also
receives the cut one, and the cut one names no heading.

## Root-cause hypotheses

1. **(Most likely) Links are read only from Markdown link tokens.** `parse_markdown` handles
   `link_open` and `image` children and ignores `html_block` and `html_inline` tokens.
2. **Fragments are never passed through `unquote`.** The edge keeps `anchor` as written.
3. **The bare-path pattern has no `%` in its fragment class.** It runs on every line next to
   the Markdown-link pattern, so one link gives two mentions.

## Defects to fix

1. **Read `<a href>` links** from HTML tokens, and give them edges. (Primary)
2. **Decode the fragment** before matching it with a heading slug.
3. **Allow `%` in the bare-path fragment**, or drop a bare mention that sits inside a Markdown
   link on the same line.

## Next steps

1. Add parser tests for an HTML link and for a percent-encoded fragment.
2. Fix the reference regex and add the `Café` example above as a test.
3. Run `agent-practice-docs check --strict` on this repo and review any new `dangling` findings, since
   HTML links that are broken today will start to report.

## What is NOT broken (to scope the fix)

- The writing engine reads HTML links and decodes fragments in Markdown files. Only its
  reference-source reader inherits the regex limit.
- Links with plain ASCII fragments resolve as before.

## Resolution

Resolved in `cb88f9c` and `4fbd10a` (released by v0.13.0 and v0.12.0). The parser returns HTML `<a href>` links, and the indexer unquotes link targets and fragments. Verified on 2026-12-18 against source at `4b118f8` and the installed 0.15.1 runtime in a scratch Git repo. A broken `<a href="missing.md">` reports `ERROR dangling docs/a.md -> missing.md`, and `[enc](b.md#caf%C3%A9)` resolves to the `Café` heading. The engine's separate reference extractor limit is described in the [writing standard](../architecture/writing-standard.md#known-limit-encoded-fragments-in-reference-sources).
