---
Status: retired
Owner: docgraph
Created: 2026-07-14
Last verified: 2026-08-26
Kind: issue
Level: I1
---

# Link resolution probes absolute-looking targets outside the repo and treats existing directories as resolved

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-08-26
- **Resolution:** Resolved
- **Severity:** Low — no data loss or gate failure; a narrow misclassification plus a
  bounded out-of-repo existence probe.
- **Affected version:** `docgraph-mcp` since `v0.9.0` (non-md branch); noted during the
  `v0.9.1` adversarial review.
- **Evidence:** `src/docgraph/indexer.py` (`_resolve_doc_link`, `_norm_join`)

## Summary

Two related edge cases in `_resolve_doc_link`'s disk existence check, both found during
the v0.9.1 adversarial review (three corroborated medium findings, none blocking): a
body link with an absolute-looking target makes the indexer probe the filesystem outside
the repo, and a link to an existing directory counts as resolved.

## Impact

Low. The absolute-target probe is an existence check only; the link still ends up
dangling in every realistic case, and no content is read or exposed under the default
include patterns. Directory links resolving may even be desired. Nothing blocks the
completion gate.

## Environment / versions

`docgraph-mcp` v0.9.0 and later (the non-md disk check shipped in v0.9.0; v0.9.1
extended disk checking to out-of-scope markdown targets without changing either edge
case). Any host or container install.

## Evidence

- A body link like `[x](/etc/passwd)` is not external (`_EXTERNAL` in
  `src/docgraph/parse.py` matches scheme-prefixed URLs only), and `_norm_join` turns it
  into `//etc/passwd`. Joining that onto `repo_root` yields an absolute path, so
  `Path.exists()` probes the real filesystem outside the repo. `resolve_evidence_target`
  already handles leading-`/` tokens correctly (strip and clamp under the repo root);
  body links do not.
- The disk existence check accepts any existing filesystem entry: `Path.exists()` is
  true for directories, so a link to a directory resolves with no `is_file()` guard
  anywhere in `_resolve_doc_link`.
- Checked and ruled out during the same review: `..` traversal is clamped by
  `_norm_join` (cannot escape the repo), and a NUL byte in a link target makes
  `Path.exists()` return False on CPython 3.13 rather than raising.

## Root-cause hypotheses

Confirmed mechanism, not hypothesis: body-link normalization (`_norm_join`) predates the
disk existence check and was written for repo-relative targets; absolute targets were
previously harmless because resolution only consulted the in-memory index. v0.9.0 added
the filesystem probe without adding the leading-`/` handling that evidence edges already
have.

## Defects to fix

1. A normalized `dst` starting with `/` reaches `(repo_root / dst).exists()` and escapes
   the repo root (probe only).
2. `_resolve_doc_link` has no position on directory targets: an existing directory
   resolves implicitly rather than by decision.

## Next steps

Treat a normalized `dst` that starts with `/` as unresolvable, or as root-relative to
match `resolve_evidence_target`, before any disk check. Decide explicitly whether
directory targets should resolve, and pin whichever answer with a test.

## Resolution

_Resolved 2026-08-26 in commit `09fa7d8`._ Both defects are fixed.

Defect 1 — the out-of-repo probe. `_norm_join` now treats a leading `/` as
repo-root-relative and joins from `Path(".")`, mirroring `resolve_evidence_target`. A
target like `/etc/passwd` normalizes to `etc/passwd`, so the disk check stays inside the
repo.

Defect 2 — directory targets. `_resolve_doc_link` now uses `.is_file()` instead of
`.exists()`. A directory is not a document, so a link to one no longer resolves.

Two tests in `tests/test_indexer.py` pin both answers:
`test_body_link_absolute_target_does_not_probe_outside_repo` and
`test_body_link_to_existing_directory_is_dangling`.
