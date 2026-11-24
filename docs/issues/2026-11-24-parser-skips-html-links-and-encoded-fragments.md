---
Status: active
Owner: docgraph
Created: 2026-11-24
Last verified: 2026-11-24
Kind: issue
Level: I1
---

# The parser skips HTML links and does not decode percent-encoded fragments

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-24
- **Resolution:** Open
- **Severity:** Medium — broken HTML links go unreported, and valid encoded links fail
- **Affected version:** docgraph 0.11.x on branch `writing-engine` (commit `cb95864`)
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
- A valid link with an encoded fragment fails `docgraph check --strict`.
- For reference sources, the false failure appears in the writing engine, as a coverage issue
  on `docgraph writing check`. The heading is still frozen. Only the `coverage` field drops to
  `partial` and an issue is listed.

## Environment / versions

```
docgraph 0.11.x, dev build (uv run docgraph), branch writing-engine at cb95864
Scratch git repos, each with documents under docs/ that have frontmatter and an Agent Index
```

## Evidence

### 1. An HTML link to a missing heading is not reported

`docs/b.md` holds this line, and `docs/a.md` has no heading `no-such`:

```text
<a href="a.md#no-such">html link to a missing heading</a>
```

```text
$ uv run docgraph check
ERROR dangling docs/b.md -> a.md          # line 15, the encoded link below
ADVISORY orphan docs/b.md no inbound links
```

Line 13, the HTML link, is absent from the output. `parse_markdown` lists no link for it.

### 2. A valid encoded fragment is reported as dangling

`docs/a.md` has the heading `## Über uns`, and `docs/b.md` links to `a.md#%C3%BCber-uns`.

```text
$ uv run docgraph check --json   # the one error
"line": 15
```

The link is valid on GitHub, which decodes the fragment before matching. docgraph compares
the fragment as written.

### 3. A reference source is cut at `%`

`docs/a.md` has the heading `## Café`. `src/x.py` holds `# see [x](docs/a.md#caf%C3%A9)` and
`docgraph.toml` sets `reference_include = ["src/**"]`.

```text
$ uv run python -c "...scan_reference_source(root, 'src/x.py')..."
docs/a.md#caf%C3%A9 caf%C3%A9      # from the Markdown-link pattern
docs/a.md#caf caf                  # from the bare-path pattern
$ uv run docgraph writing check docs/a.md --format json
coverage: partial
coverage_issues: ['src/x.py: unresolved backlink fragment #caf.']
```

The bare-path pattern `[\w./\-]+\.md(?:#[\w./\-]+)?` in `src/docgraph/references.py` stops at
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
3. Run `docgraph check --strict` on this repo and review any new `dangling` findings, since
   HTML links that are broken today will start to report.

## What is NOT broken (to scope the fix)

- The writing engine reads HTML links and decodes fragments in Markdown files. Only its
  reference-source reader inherits the regex limit.
- Links with plain ASCII fragments resolve as before.

## Resolution

_Open._ When fixed: set frontmatter and Agent Index `Status: retired`, add the resolving
commit or spec link here, move the README pointer to "Resolved", and route the retirement
through `doc-retirer`.
