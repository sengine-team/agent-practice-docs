---
Status: implemented
Owner: CT
Created: 2026-06-24
Last verified: 2026-06-25
Kind: spec
Level: I2
---

# Repo-Wide Doc Discovery Design

## Summary

Docgraph should index canonical markdown docs beyond `docs/`, especially
top-level markdown files such as `README.md`, while keeping code/product
artifacts out of the doc index. Non-markdown files should be scanned only for
references to indexed markdown docs so `doc_neighbors` can report reverse
referrals from code without turning source files into searchable doc nodes.

## Goals

- Index top-level markdown files by default unless they are excluded.
- Continue indexing markdown under `docs/`.
- Let repositories exclude code-like content areas, including repos that build
  agents, skills, or prompts as product artifacts.
- Let individual markdown files opt out near the top of the file.
- Preserve a clean `find_docs` surface focused on documentation.
- Add reverse referrals from non-md files to md docs.
- Keep the implementation reusable for a future broader code-search tool.

## Non-Goals

- Do not make non-md files searchable via `find_docs` in this change.
- Do not index local agent memory or hidden tool state by default.
- Do not require language-specific parsing of code comments.

## Defaults

`context-init` should scaffold repo-wide discovery with explicit include and
exclude patterns:

```toml
schema_version = 1
roots = ["."]
mode = "git"
include = ["*.md", "docs/**/*.md"]
exclude = [
  "docs/_archive/**",
  "agent/**",
  "agents/**",
  "skills/**",
  "prompts/**",
  ".claude/**",
  ".codex/**",
  ".cursor/**",
  ".docgraph/**",
]

reference_include = [
  "**/*.py",
  "**/*.ts",
  "**/*.tsx",
  "**/*.js",
  "**/*.jsx",
  "**/*.go",
  "**/*.rs",
  "**/*.toml",
  "**/*.yaml",
  "**/*.yml",
  "**/*.json",
]
reference_exclude = [
  "agent/**",
  "agents/**",
  "skills/**",
  "prompts/**",
  ".claude/**",
  ".codex/**",
  ".cursor/**",
  ".docgraph/**",
  ".venv/**",
  "node_modules/**",
]
```

Rationale:

- `*.md` catches root docs like `README.md`, `AGENTS.md`, `CLAUDE.md`,
  `CONVENTIONS.md`, `ROADMAP.md`, and any other top-level markdown file.
- `docs/**/*.md` keeps the current docs-tree behavior.
- Top-level `skills/**`, `agent/**`, `agents/**`, and `prompts/**` are excluded
  because in agent-building repos those directories often contain source
  artifacts, not repo documentation. The default patterns intentionally do not
  exclude `docs/skills/**`, `docs/agent/**`, `docs/agents/**`, or
  `docs/prompts/**`; under `docs/`, those paths are treated as documentation
  unless the repo excludes them explicitly.
- `.claude/**`, `.codex/**`, and similar hidden tool dirs are local state or
  tool configuration. They are not indexed as truth by default.
- A repo can opt in to any excluded area by editing `include`/`exclude`.

## Per-File Opt-Out

Any markdown file can remove itself from the docgraph node set with a marker at
the top of the file:

```markdown
<!-- docgraph: ignore -->
```

This marker must appear before the first heading, within the first ten
non-blank lines. It is intentionally an HTML comment so it works in ordinary
markdown without requiring YAML frontmatter parsing or changing rendered docs.

An ignored markdown file should behave like a configured exclusion:

- it is not indexed,
- it does not appear in `find_docs`,
- `get_doc` does not return its body,
- links or non-md references to it are skipped instead of reported as dangling.

## Discovery Semantics

`include` and `exclude` should use path-glob semantics against repo-relative
POSIX paths. Existing default hard exclusions remain in force for heavy or
generated directories such as `.git`, `.venv`, `node_modules`, and `.worktrees`.

Markdown discovery should:

1. Collect tracked files in git mode, or filesystem files in filesystem mode.
2. Keep files whose repo-relative path matches at least one `include` pattern.
3. Drop files matching any `exclude` pattern or default hard exclusion.
4. Keep only `.md` files as candidate doc nodes.
5. Read candidates cheaply enough to detect `<!-- docgraph: ignore -->`.
6. Drop ignored files before parsing, indexing, and graph construction.

The existing `roots` field remains a coarse safety/discovery boundary, but
`include` is the primary way to decide what becomes a doc node.

## MCP Read Boundary

Expanding `roots` to `"."` must not let `get_doc(..., include_body=True)` read
arbitrary repo files. `get_doc` should only return a body when the requested
path is an indexed markdown node. Non-indexed paths should return `node: null`
without reading the file body.

This keeps `find_docs` and `get_doc` as documentation tools while allowing the
indexer to inspect non-md files for backlink extraction.

## Non-Md Reference Convention

The common cross-language convention is a repo-relative markdown path in a
comment, string, or config value. Preferred forms:

```python
# Doc: docs/architecture/indexer.md
# Spec: docs/specs/repo-wide-doc-discovery.md#non-md-reference-convention
```

The scanner should also recognize plain path mentions and markdown-link-shaped
strings:

```text
docs/architecture/indexer.md
README.md
[Indexer design](docs/architecture/indexer.md#data-flow)
```

The implementation should not parse programming languages. It should scan text
line by line and extract tokens that look like repo-relative `.md` paths with
optional anchors.

## Reference Edges

Non-md reference scanning should produce structured discoveries such as:

```python
ReferenceMention(
    src="src/docgraph/indexer.py",
    dst="docs/architecture/indexer.md",
    raw_target="docs/architecture/indexer.md#data-flow",
    anchor="data-flow",
    source_line=42,
)
```

The indexer should convert a mention into a `refers_to` edge only when:

- `dst` is an indexed markdown node.
- The anchor is absent or resolves to a known heading slug in the target doc.

The graph's existing reverse-edge behavior then makes `doc_neighbors` on the md
doc return `referred_by` edges from code/config paths. The non-md source path is
shown as an edge endpoint but is not a graph node and is not searchable via
`find_docs`.

## Future Code Search

The non-md scanner should live behind a small reusable interface, separate from
markdown parsing and backend indexing. A future wider `find_code` or `find`
tool can reuse:

- reference source discovery,
- text reading and exclusion rules,
- per-line location metadata,
- detected doc-reference mentions.

That future tool can add its own code/content index without changing the
current doc-search contract.

## Error Handling

- Unreadable reference-source files are skipped with an index warning.
- Non-md mentions never produce unresolved edges. A mention whose target doc is
  not an indexed node, or whose anchor does not resolve to a known heading in
  the target doc, is dropped — it is never emitted as a dangling edge. This is
  stricter than markdown-link behavior because a non-md source is not a graph
  node, so a dangling edge from it would be unfixable within the doc surface.
- Reference mentions pointing to excluded, ignored, or non-indexed markdown
  files are ignored rather than reported as dangling, because the target is
  outside the docgraph surface by configuration.

## Testing

Tests should cover:

- Top-level markdown files are indexed by default.
- Markdown under `docs/` is still indexed.
- Top-level `skills/**`, `agent/**`, `agents/**`, hidden tool dirs, `.venv`,
  and `node_modules` are excluded.
- `docs/skills/**` and `docs/agents/**` are indexed by default because they are
  under the documentation tree.
- `exclude = ["skills/**"]` works as a glob, not only as a directory-name match.
- `<!-- docgraph: ignore -->` near the top of a markdown file removes that file
  from indexing and search.
- A code file containing `# Doc: docs/a.md` creates a `refers_to` edge and a
  `referred_by` neighbor for `docs/a.md`.
- Non-md files do not appear in `find_docs` hits.
- `get_doc("src/example.py", include_body=True)` does not return a source-file
  body when `src/example.py` is not an indexed markdown node.
- Scaffolded `docgraph.toml` round-trips through `load_config`.

## Adversarial Review

Stage: implementation dogfood.
Source: repo-wide docgraph strict check after enabling workflow gates in this
repo.
Accepted findings: tightened Agent Index parsing so README prose and fenced
examples cannot masquerade as spec metadata; added explicit metadata to this
spec so dogfood exercises declared, verified docs.
Residual risks: non-md reference scanning is now implemented as resolved-only
`refers_to` edges (shape-based evidence resolution and the non-md scanner landed
together); a future `find_code` tool can reuse the scanner without changing the
doc-search contract.
